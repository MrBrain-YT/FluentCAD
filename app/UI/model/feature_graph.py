"""Transactional feature graph for rebuilding supported solid operations.

References identify complete feature results, not faces or edges. This module is
independent from the legacy snapshot timeline until that data can be migrated.
"""
from collections import ChainMap
from dataclasses import dataclass, field, replace
from time import perf_counter_ns
from copy import copy, deepcopy
import json
import keyword
import uuid
import math
import build123d as cad
from OCP.TopAbs import TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer

from UI.model.expressions import evaluate_expression, evaluate_quantity, expression_dependencies
from UI.model.parameter_annotations import ParameterExpressions
from UI.model.model_dimension_links import (ALIASES, BINDINGS, alias_sources, checked_bindings,
                                            dependency_ids as dimension_dependency_ids, dimension_quantity)
from UI.model.text_user_parameters import split_user_parameters
from UI.model.body_material import edit_body_materials, material_for_body, validate_body_materials
from UI.model.delete_face_heal import HealStopped
from UI.model.solid_operations import build_primitive, build_extrusion, build_revolution
from UI.model.move_points import reference_translation
from UI.model.align_faces import align_datum_dependencies, referenced_alignment
from UI.model.referenced_move import REFERENCED_MOVE, move_dependencies, referenced_move_values
from UI.model.transforms import move_copy, move_copy_bodies, scale_model, mirror_model, rectangular_pattern, circular_pattern, body_index_for_face, apply_to_body
from UI.model.body_pattern import build_body_pattern, dependencies as body_pattern_dependencies, uses_instance_slots
from UI.model.timeline_timing import record_feature_timing
from UI.model.component_graph import COMPONENT_MIRROR_KIND, DETACHED_KIND, EXTERNAL_KIND, LINKED_KIND, REMOVE_KIND, REMOVE_KINDS, assign_result, same_component_geometry, validate_component_registry
from UI.model.external_component import build_external_component, external_material, same_component_placement_geometry
from UI.model.derive_solid import DERIVED_KINDS, build_derived_solid, derive_arguments, derived_material, same_derived_geometry
from UI.model.derive_parameter_pin import PARAMETER_PIN_KIND, build_parameter_pin, pin_arguments
from UI.model.derive_sketch import (DERIVE_SKETCH_KIND, build_derive_sketch, derive_sketch_arguments,
                                   same_derived_sketch_geometry)
from UI.model.linked_occurrence import build_linked_instance, guard_linked_assignment, guard_linked_geometry
from UI.model.remove_objects import build_removal, removal_arguments, stops_solid_history
from UI.model.joint_origin import JOINT_ORIGIN_KINDS, JOINT_PLANE_METHOD, build_joint_origin, resolve_origin_frame
from UI.model.component_placement import (COMPONENT_PLACEMENT_KINDS, PLACEMENT_KIND,
                                          build_component_position_set, build_component_translation,
                                          placement_dependencies)
from UI.model.mesh_component_motion import (MESH_COMPONENT_POSE, UnresolvedMeshPose,
                                           evaluate_mesh_occurrence_pose, motion_dependencies)
from UI.model.rigid_joint import (ASSEMBLY_JOINT_KINDS, MOTION_LINK_KIND, build_rigid_joint, dependencies as rigid_dependencies,
                                  validate_history as validate_rigid_history)
from UI.model.geometry_references import GeometryReferenceBatch, resolve_reference
from UI.model.body_visibility import describe_body, resolve_body_targets, resolve_body_reference, resolve_solid_body_reference
from UI.model.operation_geometry import affected_bodies, extrusion_target, revolution_axis, revolution_limit, thin_sketch_chains
from UI.model.sketch_links import freeze_sketch_geometry, rebuild_sketch_link, restore_sketch_geometry, validate_sketch_links
from UI.model.parametric_sketch import ParametricSketch, build_sketch
from UI.model.chamfer_operations import ChamferSpec, chamfer_groups
from UI.model.hole_planar_limit import FINITE_HOLE_END, HOLE_END_CLEARANCE, uses_planar_hole_options
from UI.model.hole_rims import HOLE_RIMS, resolve_hole_rim_edges
from UI.model.hole_position_refs import (CIRCULAR_HOLE_BRANCH, circular_hole_archive_used, hole_reference_offsets,
                                         resolve_hole_reference)
from UI.model.surface_operations import (DEFAULT_HOLE_TIP_ANGLE, fillet_edge_groups, fillet_edges, chamfer_edges,
                                         shell_faces, hole_at_face_center, hole_locations, offset_solid)


class RebuildError(ValueError):
    def __init__(self, message, feature_id=None):
        super().__init__(message)
        self.feature_id = feature_id
        self.proposed = None
        self._replay_ids = ()

    def repair_prefix(self):
        if self.proposed is None or self.feature_id is None:
            return None
        features, parameters = self.proposed
        for index, feature in enumerate(features):
            if feature.id == self.feature_id:
                return FeatureGraph(features[:index], parameters, _replay_ids=self._replay_ids), feature
        return None


@dataclass(frozen=True)
class Feature:
    id: str
    name: str
    kind: str
    parameters: dict = field(default_factory=dict)
    input_id: str | None = None
    suppressed: bool = False

    @staticmethod
    def create(name, kind, parameters, input_id=None):
        return Feature(uuid.uuid4().hex, name, kind, deepcopy(parameters), input_id)


def geometry_references(parameters):
    queue = list(parameters.values())
    while queue:
        value = queue.pop()
        if isinstance(value, dict):
            if value.get('kind') in ('face', 'edge', 'vertex') and isinstance(value.get('feature_id'), str):
                yield value
            else:
                queue.extend(value.values())
        elif isinstance(value, list):
            queue.extend(value)


def sketch_profile_witness(sketch, index, anchor=None):
    from UI.model.geometry_references import _interior_points, _normalised
    faces = [face.moved(sketch.plane.location.inverse()) for face in sketch.profiles]
    point = sketch.plane.to_local_coords(cad.Vector(*anchor)) if anchor is not None else None
    if point is not None:
        point = cad.Vector(point.X, point.Y, 0)
    if point is None or faces[index].distance_to(cad.Vertex(*point)) > 1.e-6:
        point = next(_interior_points(faces[index], 1.e-7), None)
    if point is None:
        return None
    return _normalised(cad.Compound(faces), point).tolist()


def _shared_profile_boundary(old, new):
    try:
        return bool(set(json.loads(old)[0]).intersection(json.loads(new)[0]))
    except (TypeError, ValueError, IndexError, KeyError):
        return False


def sketch_profile_index(sketch, selection):
    key = selection.get('profile_key')
    if key is not None:
        matches = [i for i, candidate in enumerate(sketch.profile_keys) if candidate == key]
        if len(matches) == 1:
            return matches[0]
        if prefixes := getattr(sketch, 'suppressed_pattern_instances', ()):
            from UI.model.sketch_pattern import has_suppressed_pattern_boundary
            if has_suppressed_pattern_boundary(key, prefixes):
                raise ValueError('This profile depends on a suppressed sketch pattern instance.')
        from UI.model.profile_identity import has_text_profile_boundary
        witness = selection.get('profile_witness')
        if witness is not None and not matches and sketch.profiles and not has_text_profile_boundary(key):
            from UI.model.geometry_references import _frame, _vector
            faces = [face.moved(sketch.plane.location.inverse()) for face in sketch.profiles]
            minimum, span = _frame(cad.Compound(faces))
            point = cad.Vertex(*(minimum + _vector(witness, 'profile witness') * span))
            matches = [i for i, face in enumerate(faces) if face.distance_to(point) <= 1.e-7]
            if len(matches) == 1:
                index = matches[0]
                if (selection.get('profile_count') != len(sketch.profiles)
                        or _shared_profile_boundary(key, sketch.profile_keys[index])):
                    return index
        raise ValueError(f'Sketch profile {selection.get("profile_index", 0) + 1} is missing or ambiguous. Reselect it in the scene.')
    if 'profile_count' in selection and selection['profile_count'] != len(sketch.profiles):
        raise ValueError('Sketch profile topology changed; reselect the profile.')
    index = selection.get('profile_index', 0)
    if type(index) is not int or not 0 <= index < len(sketch.profiles):
        raise ValueError('Sketch profile index is not available.')
    return index


def _resolve_parameter_quantities(expressions):
    expressions, text_parameters = split_user_parameters(expressions)
    values, visiting = {}, set()
    def resolve(name):
        if name in values:
            return values[name]
        if name in visiting:
            raise RebuildError(f'Circular parameter dependency: {name}')
        if name in text_parameters:
            raise RebuildError(f'Text parameter {name} cannot be used in numeric arithmetic.')
        if name not in expressions:
            raise RebuildError(f'Unknown parameter: {name}')
        if not name.isidentifier() or name.startswith('_'):
            raise RebuildError(f'Invalid parameter name: {name}')
        visiting.add(name)
        expression = str(expressions[name])
        try:
            dependencies = expression_dependencies(expression)
            variables = {dependency: resolve(dependency) for dependency in dependencies}
            value = evaluate_quantity(expression, variables)
        except (SyntaxError, ValueError) as exc:
            if isinstance(exc, RebuildError):
                raise
            raise RebuildError(f'Invalid parameter {name}: {exc}') from exc
        finally:
            visiting.discard(name)
        values[name] = value
        return value
    for parameter in expressions:
        resolve(parameter)
    return values


def resolve_parameters(expressions, *, quantities=False):
    resolved = _resolve_parameter_quantities(expressions)
    return resolved if quantities else {name: float(quantity.value) for name, quantity in resolved.items()}


def feature_dependencies(feature):
    """Explicit CAD-feature references used by graph edits and preflight checks."""
    args = feature.parameters
    dependencies = {feature.input_id} | dimension_dependency_ids(feature)
    if isinstance(base := args.get('base_id'), str):
        dependencies.add(base)
    if feature.kind in ('datum_plane','datum_axis','datum_point'):
        from UI.model.component_datum_scope import read_datum_scope,COMPONENT_LOCAL_DATUM,FRAME_PARENT_PATH
        if (scope:=read_datum_scope(args)) is not None:
            dependencies.add(scope[0])
        if args.get('method')==COMPONENT_LOCAL_DATUM and isinstance(witness:=args.get('frame_witness'),str):
            dependencies.add(witness)
            if isinstance(path:=args.get(FRAME_PARENT_PATH),list):
                dependencies.update(pair[0] for pair in path if isinstance(pair,list) and len(pair)==2
                                    and isinstance(pair[0],str))
    if feature.kind=='revolve':
        from UI.model.component_revolve_scope import COMPONENT_REVOLVE_SCOPE
        if isinstance(scope:=args.get(COMPONENT_REVOLVE_SCOPE),dict) and isinstance(scope.get('component'),str):
            dependencies.add(scope['component'])
    if feature.kind=='coil':
        from UI.model.component_coil_scope import COMPONENT_COIL_TARGET
        if isinstance(scope:=args.get(COMPONENT_COIL_TARGET),dict) and isinstance(scope.get('component'),str):
            dependencies.add(scope['component'])
    if feature.kind == 'split_body':
        from UI.model.component_split_planes import COMPONENT_SPLIT_PLANES
        from UI.model.component_split_scope import COMPONENT_SPLIT_SCOPE
        from UI.model.split_body_planes import split_plane_dependencies

        for marker in (COMPONENT_SPLIT_SCOPE, COMPONENT_SPLIT_PLANES):
            if isinstance(scope := args.get(marker), dict) and isinstance(scope.get('component'), str):
                dependencies.add(scope['component'])
        if isinstance(plane := args.get('plane'), dict) and isinstance(tool := plane.get('feature_id'), str):
            dependencies.add(tool)
        dependencies.update(split_plane_dependencies(args))
    if feature.kind == 'split_face':
        from UI.model.component_split_face_scope import COMPONENT_SPLIT_FACE
        if isinstance(record := args.get(COMPONENT_SPLIT_FACE), dict) and isinstance(record.get('component'), str):
            dependencies.add(record['component'])
    if feature.kind == 'combine':
        from UI.model.component_combine_multi import COMPONENT_COMBINE_MULTI
        from UI.model.component_combine_scope import COMPONENT_COMBINE_SCOPE
        for marker in (COMPONENT_COMBINE_SCOPE, COMPONENT_COMBINE_MULTI):
            if isinstance(scope := args.get(marker), dict) and isinstance(scope.get('component'), str):
                dependencies.add(scope['component'])
    if feature.kind=='pipe':
        from UI.model.component_pipe_scope import COMPONENT_PIPE_TARGET
        if isinstance(scope:=args.get(COMPONENT_PIPE_TARGET),dict) and isinstance(scope.get('component'),str):
            dependencies.add(scope['component'])
    if feature.kind=='sweep':
        from UI.model.component_sweep_scope import COMPONENT_SWEEP_SCOPE
        if isinstance(scope:=args.get(COMPONENT_SWEEP_SCOPE),dict) and isinstance(scope.get('component'),str):
            dependencies.add(scope['component'])
    if feature.kind=='loft':
        from UI.model.component_loft_scope import COMPONENT_LOFT_TARGET
        from UI.model.polygon_loft_wall_support import polygon_wall_dependencies
        from UI.model.closed_elliptical_polygon_loft import elliptical_polygon_options

        if (ellipse := elliptical_polygon_options(args)) is not None:
            dependencies.add(ellipse['plane'])
        dependencies.update(polygon_wall_dependencies(args))
        if isinstance(scope:=args.get(COMPONENT_LOFT_TARGET),dict) and isinstance(scope.get('component'),str):
            dependencies.add(scope['component'])
    if feature.kind == 'extrude_surface':
        from UI.model.surface_extrude_extent import get_surface_extrude_target

        if (target := get_surface_extrude_target(args)) is not None:
            dependencies.add(target['feature_id'])
    if feature.kind=='extrude':
        from UI.model.component_extrude_scope import COMPONENT_EXTRUDE_TARGET
        from UI.model.component_multi_profile_extrude import OWNED_EXTRUDE_PROFILES
        for field in (COMPONENT_EXTRUDE_TARGET, OWNED_EXTRUDE_PROFILES):
            if isinstance(scope:=args.get(field),dict) and isinstance(scope.get('component'),str):
                dependencies.add(scope['component'])
    for field, id_key in (('links', 'source_id'), ('sections', 'sketch_id'),
                          ('profiles', 'sketch_id'), ('tools', 'feature_id')):
        refs = args.get(field)
        if isinstance(refs, list):
            dependencies.update(ref[id_key] for ref in refs if isinstance(ref, dict)
                                and isinstance(ref.get(id_key), str))
    if feature.kind=='revolve' and isinstance(limit:=args.get('target'),dict) and limit.get('kind') in ('surface','surface_shell'):
        if isinstance(identity:=limit.get('feature_id'),str):dependencies.add(identity)
    if feature.kind == 'thread':
        from UI.model.thread_stations import THREAD_STATION_KEYS

        dependencies.update(ref['feature_id'] for key in THREAD_STATION_KEYS
                            if isinstance(ref := args.get(key), dict) and isinstance(ref.get('feature_id'), str))
    if feature.kind == 'trim_surface_with_solid' and isinstance(tool := args.get('tool'), dict):
        if isinstance(signature := tool.get('feature_id'), str):
            dependencies.add(signature)
    if feature.kind == 'placed_primitive':
        from UI.model.placed_primitive import primitive_dependencies

        dependencies.update(primitive_dependencies(args))
    if feature.kind == 'drawing_annotations':
        from UI.model.drawing_annotations import annotation_dependencies

        dependencies.update(annotation_dependencies(args, strict=False))
    if feature.kind == 'surface_body_mirror':
        from UI.model.surface_body_mirror import surface_mirror_dependencies
        dependencies.update(surface_mirror_dependencies(args))
    if feature.kind == 'surface_body_pattern' and isinstance(axis := args.get('axis'), dict):
        if isinstance(datum := axis.get('datum'), str):
            dependencies.add(datum)
    if feature.kind == 'sheet_edge_flange' and isinstance(plane_id := args.get('target_plane_id'), str):
        dependencies.add(plane_id)
    if feature.kind == 'sheet_line_bend' and isinstance(line_sketch := args.get('line_sketch'), str):
        dependencies.add(line_sketch)
    if feature.kind == 'sheet_unfold_hole' and isinstance(sketch_id := args.get('cut_sketch'), str):
        dependencies.add(sketch_id)
    if feature.kind == 'split_body' and 'split_supports' in args:
        from UI.model.split_body_mixed import mixed_split_dependencies

        dependencies.update(mixed_split_dependencies(args))
    if feature.kind == 'sheet_opposite_returns':
        from UI.model.sheet_opposite_returns import opposite_return_dependencies

        dependencies.update(opposite_return_dependencies(args))
    if feature.kind == 'sheet_parallel_bends':
        from UI.model.sheet_parallel_bends import parallel_bend_dependencies
        dependencies.update(parallel_bend_dependencies(args))
    if feature.kind == 'planar_sketch':
        from UI.model.component_sketch_scope import read_sketch_scope

        if scope := read_sketch_scope(args):
            dependencies.add(scope[0])
    if feature.kind == 'planar_sketch' and isinstance(args.get('links'), list):
        from UI.model.sketch_component_origin import KIND, origin_dependency_ids
        dependencies.update(dep for link in args['links'] if isinstance(link, dict) and link.get('kind') == KIND
                            for dep in origin_dependency_ids(link))
        dependencies.update(target['feature_id'] for link in args['links'] if isinstance(link, dict)
                            and isinstance(target := (link.get('target_sketch') or link.get('target_face')), dict)
                            and isinstance(target.get('feature_id'), str))
        from UI.model.sketch_projection_direction import projection_direction_dependency
        dependencies.update(axis for link in args['links'] if (axis := projection_direction_dependency(link)))
    if feature.kind == 'form_bridge' and isinstance(end := args.get('end'), str):
        dependencies.add(end)
    if feature.kind == 'form_plane_t_junction_result' and isinstance(owners := args.get('owners'),list):
        dependencies.update(key for key in owners if isinstance(key,str))
    if feature.kind == 'form_plane_mosaic_result' and isinstance(tiles := args.get('tiles'),list):
        dependencies.update(tile['id'] for tile in tiles if isinstance(tile,dict) and isinstance(tile.get('id'),str))
    if feature.kind == 'form_bridge_chain_result' and isinstance(bridges := args.get('bridges'),list):
        dependencies.update(key for key in bridges if isinstance(key,str))
    if feature.kind == 'patch_rectangular_bezier_rail':
        if isinstance(rail := args.get('rail_source'), str):
            dependencies.add(rail)
        if isinstance(rails := args.get('rails'), (list, tuple)):
            dependencies.update(reference[0] for reference in rails
                                if isinstance(reference, (list, tuple)) and len(reference)==2
                                and isinstance(reference[0], str))
        if isinstance(points := args.get('rail_points'), (list, tuple)):
            dependencies.update(identity for identity in points if isinstance(identity, str))
    for field in ('guides', 'path', 'guide', 'curves'):
        refs = args.get(field)
        if isinstance(refs, list):
            dependencies.update(ref[0] for ref in refs if isinstance(ref, list) and ref and isinstance(ref[0], str))
    dependencies.update(ref['feature_id'] for ref in geometry_references(args))
    if feature.kind == 'hole':
        if isinstance(centers := args.get('centers'), dict):
            dependencies.add(centers.get('sketch_id'))
        for field in ('hole_placement', 'depth_target'):
            if isinstance(reference := args.get(field), dict):
                dependencies.add(reference.get('feature_id'))
    if feature.kind == 'fillet' and isinstance(rule := args.get('rule_fillet'), dict):
        sets = rule.get('operation_sets')
        if isinstance(sets, list):
            dependencies.update(identity for group in sets if isinstance(group, list)
                                for identity in group if isinstance(identity, str))
    if feature.kind == 'move':
        if REFERENCED_MOVE in args:
            dependencies.update(move_dependencies(args[REFERENCED_MOVE], validated=False))
        for role in ('align_origin', 'align_destination'):
            target = args.get(role)
            if isinstance(target, dict) and target.get('kind') == 'align_datum' and isinstance(target.get('feature_id'), str):
                dependencies.add(target['feature_id'])
    if feature.kind == 'scale' and 'referenced_scale' in args:
        from UI.model.referenced_scale import scale_dependencies

        dependencies.update(scale_dependencies(args['referenced_scale'], validated=False))
    if feature.kind == 'replace_face':
        from UI.model.face_edit_feature import replacement_dependencies

        dependencies.update(replacement_dependencies(args))
    if feature.kind == 'split_face':
        from UI.model.split_face_groups import group_dependencies

        dependencies.update(group_dependencies(args))
        dependencies.update(tool['feature_id'] for tool in args.get('tools', ())
                            if isinstance(tool, dict) and isinstance(tool.get('feature_id'), str))
        if isinstance(axis := args.get('split_axis'), dict) and isinstance(axis.get('feature_id'), str):
            dependencies.add(axis['feature_id'])
    if feature.kind == 'split_body' and isinstance(tool := args.get('surface_tool'), dict):
        if tool.get('kind') == 'surface' and isinstance(tool.get('feature_id'), str):
            dependencies.add(tool['feature_id'])
    if feature.kind == 'boundary_fill':
        from UI.model.boundary_fill_feature import boundary_tool_dependencies

        dependencies.update(boundary_tool_dependencies(args))
    if feature.kind == 'ruled_surface_loft':
        from UI.model.ruled_surface_loft import ruled_loft_dependencies

        dependencies.update(ruled_loft_dependencies(args))
    if feature.kind == 'sweep':
        from UI.model.sweep_surface_guide import independent_guide_dependencies
        dependencies.update(independent_guide_dependencies(args))
    if feature.kind == 'linear_solid_sweep':
        from UI.model.solid_sweep_linear import linear_solid_sweep_source

        dependencies.add(linear_solid_sweep_source(args))
    if feature.kind == 'draft':
        for field in ('neutral', 'pull', 'parting_tool', 'pull_axis'):
            if isinstance(ref := args.get(field), dict) and isinstance(ref.get('feature_id'), str):
                dependencies.add(ref['feature_id'])
    if feature.kind == 'coil' and isinstance(axis := args.get('coil_axis'), dict):
        dependencies.add(axis.get('feature_id'))
    if feature.kind == 'loft' and isinstance(tips := args.get('loft_point_tips'), dict):
        dependencies.update(entry.get('feature_id') for entry in tips.values() if isinstance(entry, dict))
    if feature.kind == 'loft' and 'loft_model_guides' in args:
        from UI.model.loft_model_guides import model_guide_dependencies

        dependencies.update(model_guide_dependencies(args['loft_model_guides']))
    if feature.kind == 'loft' and isinstance(chains := args.get('loft_guide_chains'), list):
        dependencies.update(segment[0] for chain in chains if isinstance(chain, list)
                            for segment in chain if isinstance(segment, list) and segment and isinstance(segment[0], str))
    if feature.kind == 'feature_pattern':
        if 'ordered_pattern' in args:
            from UI.model.ordered_feature_pattern import ordered_dependencies

            dependencies.update(ordered_dependencies(args['ordered_pattern']))
        else:
            dependencies.update((args.get('seed_id'), args.get('before_id')))
    if feature.kind == 'construction_pattern':
        from UI.model.construction_pattern import dependencies as construction_pattern_dependencies

        dependencies.update(construction_pattern_dependencies(args))
    if feature.kind == 'emboss' and 'native_emboss' in args:
        from UI.model.native_emboss import dependencies as emboss_dependencies

        dependencies.update(emboss_dependencies(args['native_emboss']))
    if feature.kind in ('construction_mirror', 'material_mirror'):
        from UI.model.entity_mirror import construction_dependencies, material_dependencies

        dependencies.update((construction_dependencies if feature.kind == 'construction_mirror'
                             else material_dependencies)(args))
    if feature.kind == 'face_pattern':
        from UI.model.native_face_pattern import face_pattern_dependencies

        dependencies.update(face_pattern_dependencies(args))
    if feature.kind in ('stitch_planar_surfaces', 'stitch_open_shell', 'stitch_open_shell_with_tolerance') and isinstance(second := args.get('second_surface_id'), str):
        dependencies.add(second)
    if feature.kind in ('unstitch_surface_face', 'copy_form_chain_chart') and isinstance(source_face := args.get('source_face_id'), str):
        dependencies.add(source_face)
    if feature.kind == 'copy_form_chain_shell' and isinstance(route := args.get('source_face_ids'), list):
        dependencies.update(member for member in route if isinstance(member, str))
    if feature.kind == 'patch_interior_point' and isinstance(point := args.get('point_id'), str):
        dependencies.add(point)
    if feature.kind == 'stitch_closed_solid' and isinstance(surfaces := args.get('surface_ids'), list):
        dependencies.update(identity for identity in surfaces if isinstance(identity, str))
    if feature.kind in ('trim_polynomial_surface_with_sketch', 'trim_polynomial_surface_with_conic',
                        'trim_polynomial_surface_with_concave'):
        from UI.model.trim_polynomial_spline_polygon import polynomial_trim_profiles

        try:
            references = polynomial_trim_profiles(args)
        except ValueError:
            pass
        else:
            dependencies.update(identity for identity, _key in references)
    if feature.kind == 'split_projected_spline':
        from UI.model.split_projected_spline import projected_split_references

        try:
            refs = projected_split_references(args)
        except ValueError:
            pass
        else:
            dependencies.update(identity for identity, _key in refs)
    if feature.kind == 'restore_outer_trim_surface' and isinstance(ancestor := args.get('ancestor_surface_id'), str):
        dependencies.add(ancestor)
    if feature.kind == 'patch_two_interior_points' and isinstance(points := args.get('point_ids'), list):
        dependencies.update(point for point in points if isinstance(point, str))
    if feature.kind == 'component_create' and isinstance(parent := args.get('parent_component'), str):
        dependencies.add(parent)
    if feature.kind == 'component_ground_to_parent':
        dependencies.update(args.get(key) for key in ('parent', 'child') if isinstance(args.get(key), str))
    if feature.kind == MESH_COMPONENT_POSE:
        dependencies.update(motion_dependencies(args))
    if feature.kind == 'component_pose_pin' and isinstance(component := args.get('component'), str):
        dependencies.add(component)
    if feature.kind == 'component_assign' and isinstance(destination := args.get('destination'), str):
        dependencies.add(destination)
    if feature.kind == LINKED_KIND:
        from UI.model.component_spatial_pattern import SPATIAL_PATTERN, spatial_pattern_dependencies
        from UI.model.component_axis_pattern import COMPONENT_AXIS_PATTERN, component_axis_dependency
        from UI.model.component_path_pattern import COMPONENT_PATH, component_path_dependency

        if SPATIAL_PATTERN in args:
            dependencies.update(spatial_pattern_dependencies(args[SPATIAL_PATTERN]))
        if COMPONENT_AXIS_PATTERN in args:
            dependencies.add(component_axis_dependency(args[COMPONENT_AXIS_PATTERN]))
        if COMPONENT_PATH in args:
            dependencies.add(component_path_dependency(args[COMPONENT_PATH]))
    if feature.kind == COMPONENT_MIRROR_KIND:
        from UI.model.entity_mirror import support_dependencies

        dependencies.update(support_dependencies(args.get('support')))
    if feature.kind in (REMOVE_KIND, LINKED_KIND, COMPONENT_MIRROR_KIND) and isinstance(component := args.get('component'), str):
        dependencies.add(component)
    if feature.kind in COMPONENT_PLACEMENT_KINDS:
        dependencies.update(placement_dependencies(args))
    if feature.kind == 'component_contact_settings':
        from UI.model.component_contact import contact_settings

        dependencies.update(key for row in contact_settings(args).sets for key in row.components)
    if feature.kind in ASSEMBLY_JOINT_KINDS:
        dependencies.update(rigid_dependencies(args))
    if feature.kind == 'assembly_pose_preset':
        from UI.model.assembly_pose_preset import pose_dependencies
        dependencies.update(pose_dependencies(args))
    if feature.kind == 'tangent_slider_relationship':
        from UI.model.tangent_relationship import tangent_relationship_dependencies

        dependencies.update(tangent_relationship_dependencies(args))
    if feature.kind == MOTION_LINK_KIND:
        from UI.model.motion_link import motion_link_endpoint_ids
        dependencies.update(motion_link_endpoint_ids(args))
    if feature.kind in ('datum_plane', 'datum_axis', 'datum_point'):
        dependencies.update(ref.get('feature_id') for ref in args.get('references', ()))
        from UI.model.surface_construction_axis import (
            SURFACE_ANGLE_PLANE, SURFACE_AXIS_METHODS, SURFACE_EDGE_PLANE_POINT, SURFACE_MIDPLANE,
            SURFACE_OFFSET_METHODS, SURFACE_PERPENDICULAR_PLANE,
            SURFACE_TANGENT_PLANE, SURFACE_THREE_PLANES_POINT,
            mixed_planar_support_dependencies, surface_axis_dependencies,
        )
        if ((feature.kind == 'datum_plane' and args.get('method') == SURFACE_MIDPLANE)
                or (feature.kind == 'datum_point' and args.get('method') == SURFACE_THREE_PLANES_POINT)):
            dependencies.update(mixed_planar_support_dependencies(args.get('references', ())))
        from UI.model.surface_center_point import SURFACE_CENTER_POINT
        if ((feature.kind == 'datum_axis' and args.get('method') in SURFACE_AXIS_METHODS)
                or (feature.kind == 'datum_plane' and args.get('method') in (
                    *SURFACE_OFFSET_METHODS, SURFACE_ANGLE_PLANE, SURFACE_PERPENDICULAR_PLANE, SURFACE_TANGENT_PLANE))
                or (feature.kind == 'datum_point' and args.get('method') in (SURFACE_CENTER_POINT, SURFACE_EDGE_PLANE_POINT))):
            dependencies.update(surface_axis_dependencies(args.get('references', ())))
        if feature.kind == 'datum_plane' and args.get('method') == SURFACE_ANGLE_PLANE:
            refs = args.get('references', ())
            if refs and isinstance(axis := refs[0], dict) and axis.get('kind') == 'edge':
                if isinstance(ref := axis.get('reference'), dict):
                    dependencies.add(ref.get('feature_id'))
    if (feature.kind == 'datum_plane' and args.get('method') == JOINT_PLANE_METHOD
            and isinstance(origin_id := args.get('origin_id'), str)):
        dependencies.add(origin_id)
    if feature.kind == 'revolve' and isinstance(opposite := args.get('opposite_target'), dict):
        dependencies.add(opposite.get('feature_id'))
    for field in ('target', 'start', 'second_target', 'axis_selection', 'plane', 'tool', 'neutral', 'mirror_plane', 'direction_x', 'direction_y'):
        if isinstance(selection := args.get(field), dict) and isinstance(selection.get('feature_id'), str):
            dependencies.add(selection['feature_id'])
    return {entry for entry in dependencies if isinstance(entry, str)}


class FeatureGraph:
    @staticmethod
    def _triangular_point_result(prior,feature,source,args,points):
        from UI.model.triangular_patch import (
            TRIANGULAR_PATCH_BOUNDARY, TRIANGULAR_POINT_CONSTRAINTS, fit_triangular_point_patch,
        )
        if args.get(TRIANGULAR_POINT_CONSTRAINTS) is not True:
            return None
        base = next((item for item in prior if item.id == feature.input_id),None)
        if (base is None or base.kind != 'patch_boundary_surface'
                or base.parameters.get(TRIANGULAR_PATCH_BOUNDARY) is not True):
            raise ValueError('Choose an earlier native triangular Spatial Patch.')
        return fit_triangular_point_patch(source,points,feature.kind)

    def __init__(self, features=(), parameters=None, *, previous=None, design_intent=None, _replay_ids=None):
        from UI.model.design_intent import HYBRID_DESIGN, validate_design_intent

        self._design_intent = validate_design_intent(
            getattr(previous, 'design_intent', HYBRID_DESIGN) if design_intent is None else design_intent)
        self._features = tuple(deepcopy(tuple(features)))
        self._parameters = ParameterExpressions(parameters if parameters is not None else {})
        self._body_materials = previous._body_materials if previous is not None else None
        self._pending_replay = frozenset()
        self._evaluate(self._features, self._parameters, previous, _replay_ids)

    @property
    def features(self):
        return deepcopy(self._features)

    @property
    def evaluation_token(self):
        """Invalidate in-flight geometry even on in-place history edits."""
        return self._evaluation_token

    @property
    def design_intent(self):
        return self._design_intent

    def _validate_design_features(self, features):
        from UI.model.design_intent import HYBRID_DESIGN, feature_design_notice
        from UI.model.direct_document_mode import validate_direct_document_marker

        validate_direct_document_marker(features)
        if self.design_intent == HYBRID_DESIGN:
            return
        for feature in features:
            if notice := feature_design_notice(self.design_intent, feature.kind, feature.parameters):
                raise RebuildError(notice, feature.id)

    def steps_of_kind(self, kind):
        return deepcopy(tuple(feature for feature in self._features if feature.kind == kind))

    def feature_name(self, feature_id):
        return next((feature.name for feature in self._features if feature.id == feature_id), None)

    def feature_step(self, feature_id):
        return deepcopy(next((feature for feature in self._features if feature.id == feature_id), None))

    def feature_precedes(self, earlier_id, later_id):
        """Check Timeline order without copying feature parameters for a viewport pick."""
        seen = False
        for step in self._features:
            if step.id == later_id:
                return seen
            if step.id == earlier_id:
                seen = True
        return False

    def construction_method(self, feature_id):
        feature = next((item for item in self._features if item.id == feature_id), None)
        return feature.parameters.get('method') if feature is not None else None

    def datum_display_mode(self, feature_id):
        from UI.model.construction_display import datum_display_mode

        feature = next((feature for feature in self._features if feature.id == feature_id), None)
        return datum_display_mode(feature) if feature is not None else 'default'

    @property
    def parameters(self):
        return deepcopy(self._parameters)

    def inherit_body_materials(self, previous):
        # A forced rebuild may construct the candidate without a predecessor.
        # Deserialized Undo/reopen states explicitly carry their own map.
        if self._body_materials is None and previous is not None:
            self._body_materials = previous._body_materials

    def _material_source_index(self, index):
        from UI.model.linked_occurrence import member_name

        names = self.body_names.get(self.latest_solid_id, ())
        if type(index) is not int or not 0 <= index < len(names):
            return index
        for feature in self._features:
            if feature.kind != LINKED_KIND or feature.id not in self.results:
                continue
            for original in feature.parameters['members']:
                if member_name(feature.id, original) == names[index] and names.count(original) == 1:
                    return names.index(original)
        return index

    def edit_body_material(self, indices, material):
        indices = tuple(indices)
        names = self.body_names.get(self.latest_solid_id, ())
        if any(type(index) is int and 0 <= index < len(names) and
               (external_material(self._features, self.results, names[index])[0] or
                derived_material(self._features, self.results, names[index])[0]) for index in indices):
            raise ValueError('Edit the external source design, then update its reference.')
        if all(type(index) is int for index in indices) and len(set(indices)) == len(indices):
            indices = tuple(dict.fromkeys(self._material_source_index(index) for index in indices))
        candidate = copy(self)
        candidate._body_materials = edit_body_materials(
            self._body_materials or {}, self.body_names.get(self.latest_solid_id, ()), indices, material)
        return candidate

    def body_material(self, index):
        names = self.body_names.get(self.latest_solid_id, ())
        if type(index) is int and 0 <= index < len(names):
            external, material = external_material(self._features, self.results, names[index])
            if external:
                return material
            derived, material = derived_material(self._features, self.results, names[index])
            if derived:
                return material
        return material_for_body(self._body_materials or {}, names, self._material_source_index(index))

    def body_material_base_colors(self):
        """Skip lineage resolution entirely for documents with no authored tints."""
        if not (any('base_color' in material for material in (self._body_materials or {}).values())
                or any(isinstance(member, dict) and isinstance(material := member.get('material'), dict)
                       and 'base_color' in material
                       for feature in self._features
                       if isinstance(members := feature.parameters.get('members'), list)
                       for member in members)):
            return {}
        names = self.body_names.get(self.latest_solid_id, ())
        return {i: material['base_color'] for i in range(len(names))
                if (material := self.body_material(i)) is not None and 'base_color' in material}

    def is_material_only_edit_of(self, previous):
        return (previous is not None
                and (self._body_materials or {}) != (previous._body_materials or {})
                and self._parameters == previous._parameters
                and self._parameters.annotations == previous._parameters.annotations
                and self._features == previous._features
                and self.latest_solid is previous.latest_solid)

    def values_for(self, feature_id=None, *, typed=False):
        """Return document parameters and reference measurements available before a step."""
        values = {} if typed else resolve_parameters(self._parameters)
        for feature in self._features:
            if feature.id == feature_id:
                break
            values.update(self.measurements.get(feature.id, {}))
        if typed:
            values.update(_resolve_parameter_quantities(self._parameters))
        return values

    def model_dimensions_for(self, feature_id=None):
        """Expose typed linked dimensions only to editors that persist dependencies."""
        values = {}
        for feature in self._features:
            if feature.id == feature_id:
                break
            values.update(self.model_dimension_values.get(feature.id, {}))
        return values

    def text_parameters(self):
        """Return literal document strings, separate from numeric values_for()."""
        return split_user_parameters(self._parameters)[1]

    @property
    def sweep_touched(self):
        # Compatibility for callers of the earlier Sweep-only preview metadata.
        ids = {step.id for step in self._features if step.kind == 'sweep'}
        return {key: value for key, value in self.reviewed_touched.items() if key in ids}

    def before(self, feature_id):
        index = next(i for i, feature in enumerate(self._features) if feature.id == feature_id)
        return self._prefix(index)

    def _prefix(self, index):
        if type(index) is not int or not 0 <= index <= len(self._features):
            raise ValueError('Invalid history marker position.')
        prefix = copy(self)
        prefix._features = self._features[:index]
        ids = {feature.id for feature in prefix._features}
        prefix._pending_replay = self._pending_replay & ids
        for name in ('results', 'body_names', 'blocked', 'replay_errors', 'link_issues', 'measurements', 'reviewed_touched',
                     'model_dimension_values', 'drilled_threads', 'fillet_patch_groups'):
            setattr(prefix, name, {key: value for key, value in getattr(self, name).items() if key in ids})
        return prefix

    def inserting(self, step, features, *, parameters=None):
        """Return a candidate with new explicitly linked steps and optional parameter edits."""
        if type(step) is not int or not 0 <= step <= len(self._features):
            raise ValueError('Invalid history marker position.')
        additions = tuple(features)
        if not additions or not all(isinstance(item, Feature) for item in additions):
            raise ValueError('Choose at least one feature to insert.')
        ids = {item.id for item in self._features}
        available = {item.id for item in self._features[:step]}
        for item in additions:
            if item.id in ids:
                raise ValueError('An inserted feature already exists in history.')
            if not feature_dependencies(item).issubset(available):
                raise ValueError('An inserted feature cannot refer to a later step.')
            available.add(item.id)
            ids.add(item.id)
        return FeatureGraph((*self._features[:step], *additions, *self._features[step:]),
                            self._parameters if parameters is None else self._parameters.with_expressions(parameters),
                            previous=self)

    def replacing(self, feature):
        return FeatureGraph([feature if saved.id == feature.id else saved for saved in self._features],
                            self._parameters, previous=self)

    def replacing_many(self, replacements):
        if (not replacements or replacements.keys() - {saved.id for saved in self._features}
                or any(not isinstance(value, Feature) or value.id != key for key, value in replacements.items())):
            raise ValueError('All replacements must preserve an existing feature identity.')
        return FeatureGraph([replacements.get(saved.id, saved) for saved in self._features],
                            self._parameters, previous=self)

    def with_dimension_placement(self, feature_id, index, placement):
        """Copy display metadata; placement is not an input to any solved result."""
        from UI.model.sketch_dimensions import dimension_placement_data

        def update(entry):
            sketch = self.results.get(feature_id)
            if sketch is None or sketch.constraint_status is None:
                raise ValueError('Choose an active sketch dimension.')
            entry.update(dimension_placement_data(entry, sketch.constraint_status, placement))

        return self._with_dimension_presentation(feature_id, index, update)

    def with_opposite_angular_label(self, feature_id, index):
        from UI.model.sketch_dimensions import opposite_angular_label

        def update(entry):
            sketch = self.results.get(feature_id)
            if sketch is None or sketch.constraint_status is None:
                raise ValueError('Choose an active sketch dimension.')
            entry.update(opposite_angular_label(entry, sketch.constraint_status))

        return self._with_dimension_presentation(feature_id, index, update)

    def with_adjacent_angular_label(self, feature_id, index):
        from UI.model.sketch_dimensions import toggle_adjacent_angular_label

        def update(entry):
            sketch = self.results.get(feature_id)
            if sketch is None or sketch.constraint_status is None:
                raise ValueError('Choose an active sketch dimension.')
            updated = toggle_adjacent_angular_label(entry, sketch.constraint_status)
            entry.clear()
            entry.update(updated)

        return self._with_dimension_presentation(feature_id, index, update)

    def with_radial_reference_display(self, feature_id, index):
        from UI.model.sketch_dimensions import toggle_radial_reference_display
        return self._with_dimension_presentation(feature_id, index, toggle_radial_reference_display)

    def _with_dimension_presentation(self, feature_id, index, edit):
        from UI.model.sketch_dimensions import DIMENSION_NAMES
        feature = next((item for item in self._features if item.id == feature_id), None)
        if feature is None or feature.kind != 'planar_sketch':
            raise ValueError('Choose an active sketch dimension.')
        params = deepcopy(feature.parameters)
        constraints = params.get('constraints', [])
        if not 0 <= index < len(constraints) or constraints[index]['kind'] not in DIMENSION_NAMES:
            raise ValueError('Choose an active sketch dimension.')
        edit(constraints[index])
        return self._with_replaced_result_state(feature, params)

    def with_flat_pattern_settings(self, feature_id, settings):
        """Update a manufacturing-only result without replacing the folded BReps."""
        from UI.model.sheet_flat_pattern import SHEET_FLAT_PATTERN_KIND, flat_pattern_input, flat_pattern_parameters

        feature = next((item for item in self._features if item.id == feature_id), None)
        if (feature is None or feature.kind != SHEET_FLAT_PATTERN_KIND or feature.suppressed
                or feature.id not in self.results):
            raise ValueError('The selected saved flat pattern is unavailable.')
        # Manufacturing settings do not publish model aliases. Protect any
        # explicitly dependent feature rather than copying a stale result.
        if any(feature.id in feature_dependencies(item) for item in self._features if item is not feature):
            raise ValueError('This change would break a later sheet operation.')
        params = flat_pattern_parameters(**settings)
        result = flat_pattern_input(self, feature.input_id).develop(params['k'])
        candidate = self._with_replaced_result_state(feature, params)
        candidate.results[feature.id] = result
        return candidate

    def _with_replaced_result_state(self, feature, params):
        candidate = copy(self)
        candidate._features = tuple(replace(feature, parameters=params) if item is feature else item
                                    for item in self._features)
        for key in ('results', 'body_names', 'blocked', 'replay_errors', 'link_issues', 'measurements', 'reviewed_touched',
                    'model_dimension_values', 'drilled_threads', 'fillet_patch_groups'):
            setattr(candidate, key, getattr(self, key).copy())
        return candidate

    def reviewed_extrusion_scope(self, feature, field):
        """Freeze only the affected subset of a just-evaluated Auto-Select.

        Scoped Cut and Intersect retain the original solid for every miss.
        Narrowing the saved targets to actual hits preserves both the result
        and its body lineage without repeating the same Boolean.
        """
        from UI.model.extrude_cut_scope import CUT_TARGETS, INTERSECT_TARGETS

        if (field not in (CUT_TARGETS, INTERSECT_TARGETS) or feature.kind != 'extrude'
                or not self._features or self._features[-1] != feature
                or feature.parameters[field]['mode'] != 'auto'):
            raise ValueError('Expected an Auto-Select extrusion preview.')
        hits = self.reviewed_touched[feature.id]
        if not hits or not set(hits).issubset(feature.parameters[field]['bodies']):
            raise ValueError('Invalid extrusion body scope.')
        # The evaluator copied the input feature. Substitute the instance
        # owned by this graph, leaving the caller's request unchanged.
        saved = self._features[-1]
        params = {**saved.parameters, field: dict(mode='auto', bodies=list(hits))}
        return self._with_replaced_result_state(saved, params)

    @property
    def latest_solid_id(self):
        return self.solid_id_at(len(self._features))

    def solid_id_at(self, step):
        return self._solid_id(self._features, self.results, step)

    def solid_id_before(self, feature_id):
        """Use the evaluated prefix without copying Timeline recipes for a viewport pick."""
        index = next((i for i, step in enumerate(self._features) if step.id == feature_id), None)
        return self.solid_id_at(index) if index is not None else None

    @staticmethod
    def _solid_id(features, results, step):
        for feature in reversed(features[:step]):
            result = results.get(feature.id)
            # A pose preview asks for the active solid on each mouse event.
            # Testing existence needs the first solid, not wrappers for every
            # body of the assembly.
            if isinstance(result, cad.Shape) and result.wrapped is not None:
                if TopExp_Explorer(result.wrapped, TopAbs_SOLID).More():
                    return feature.id
            elif hasattr(result, 'solids') and result.solids():
                return feature.id
            if feature.id in results and stops_solid_history(feature):
                break
        return None

    @property
    def latest_solid(self):
        return self.results.get(self.latest_solid_id)

    def surface_body_steps(self):
        """Project surface-body results without copying every feature's CAD parameters."""
        from UI.model.surface_body import SURFACE_KINDS, SewnSurfaceBody, SurfaceBody
        return tuple((index, item.id, item.name, result) for index, item in enumerate(self._features, 1)
                     if item.kind in SURFACE_KINDS and isinstance(result := self.results.get(item.id), (SurfaceBody, SewnSurfaceBody)))

    @staticmethod
    def _build(features, parameters, previous=None, *, timings=None, replay_ids=frozenset()):
        if issue := validate_rigid_history(features):
            raise RebuildError(issue[1], issue[0])
        from UI.model.derive_parameters import validate_linked_parameters

        validate_linked_parameters(features, parameters)
        quantities = _resolve_parameter_quantities(parameters)
        _, text_parameters = split_user_parameters(parameters)
        values = {name: float(quantity.value) for name, quantity in quantities.items()}
        replay_errors = {}
        if any(ALIASES in step.parameters or BINDINGS in step.parameters for step in features):
            catalog = alias_sources(features, parameters)
            earlier = set()
            bindings_by_id = {}
            for step in features:
                try:
                    bindings_by_id[step.id] = checked_bindings(step, catalog, earlier)
                except ValueError as exc:
                    if step.id not in replay_ids:
                        raise RebuildError(f'{step.name}: {exc}', step.id) from exc
                    if not step.suppressed:
                        replay_errors[step.id] = str(exc)
                earlier.add(step.id)
        else:
            catalog, bindings_by_id = {}, {}
        exports_by_id = {}
        for alias, (owner, _signature, field) in catalog.items():
            exports_by_id.setdefault(owner, {})[alias] = field
        model_dimension_values, bound_quantities = {}, {}
        typed_scope = ChainMap(bound_quantities, quantities, values)
        results, blocked, seen = {}, {}, set()
        body_names, link_issues, measurements, reviewed_touched = {}, {}, {}, {}
        drilled_threads, fillet_patch_groups = {}, {}
        checked_form_chains, copied_form_charts = {}, set()
        start = 0
        active_links = []
        feature_kinds = {feature.id: feature.kind for feature in features}
        all_ids = set(feature_kinds)
        from UI.model.construction_display import DISPLAY_EXTENT, construction_parameters, datum_display_mode, same_construction_geometry

        from UI.model.rotational_profile_fillet import profile_mode
        from UI.model.sweep_exact_parallel_twist import exact_parallel_twist_used
        from UI.model.sweep_synchronized_curved_rail import synchronized_rail_mode
        from UI.model.closed_polygon_ring import (
            closed_polygon_ring_used, closed_polygon_bore_used, closed_polygon_corners_used, closed_polygon_resample_used,
            closed_polygon_multi_bore_used, resolve_closed_bore_names,
        )

        from UI.model.closed_elliptical_polygon_loft import EllipticalRingChart, elliptical_polygon_options

        for feature in features:
            if feature.kind == 'loft':
                try:
                    closed_polygon_ring_used(feature.parameters)
                    closed_polygon_bore_used(feature.parameters)
                    closed_polygon_corners_used(feature.parameters)
                    closed_polygon_resample_used(feature.parameters)
                    closed_polygon_multi_bore_used(feature.parameters)
                    elliptical_polygon_options(feature.parameters)
                except ValueError as exc:
                    raise RebuildError(str(exc), feature.id) from exc
            if feature.kind == 'sweep':
                try:
                    exact_parallel_twist_used(feature.parameters)
                    synchronized_rail_mode(feature.parameters)
                except ValueError as exc:
                    raise RebuildError(str(exc), feature.id) from exc
            if feature.kind == 'fillet' and {'asymmetric_fillet', 'curvature_fillet'}.intersection(feature.parameters):
                try:
                    profile_mode(feature.parameters, curvature=False)
                    profile_mode(feature.parameters, curvature=True)
                except ValueError as exc:
                    raise RebuildError(str(exc), feature.id) from exc
            if feature.kind == PARAMETER_PIN_KIND:
                try:
                    pin_arguments(feature)
                except ValueError as exc:
                    raise RebuildError(str(exc), feature.id) from exc
            if feature.kind == DERIVE_SKETCH_KIND:
                try:
                    derive_sketch_arguments(feature)
                except ValueError as exc:
                    raise RebuildError(str(exc), feature.id) from exc
            if feature.kind in DERIVED_KINDS:
                try:
                    derive_arguments(feature)
                except ValueError as exc:
                    raise RebuildError(str(exc), feature.id) from exc
            if feature.kind in REMOVE_KINDS:
                try:
                    removal_arguments(feature)
                except ValueError as exc:
                    raise RebuildError(str(exc), feature.id) from exc
            if DISPLAY_EXTENT in feature.parameters:
                try:
                    datum_display_mode(feature)
                except ValueError as exc:
                    raise RebuildError(str(exc), feature.id) from exc
        component_registry = validate_component_registry(features)
        if previous is not None:
            parameters_changed = parameters != previous._parameters
            new_ids = all_ids - {feature.id for feature in previous._features}
            for new, old in zip(features, previous._features):
                # Appending a feature may also introduce a document parameter.
                # A plain imported root and its body names depend only on the
                # saved BREP and feature ID. Re-evaluate everything after it.
                if parameters_changed and (start or new.kind != 'frozen_body' or new.input_id is not None
                                           or new.parameters.keys() != {'brep'} or new.id not in previous.results):
                    break
                if new.id in replay_errors or (old.id in previous.replay_errors and old.id not in replay_ids):
                    break
                component_metadata = same_component_geometry(new, old) and new != old
                if (not component_metadata and not same_construction_geometry(new, old)
                        and not same_component_placement_geometry(new, old)
                        and not same_derived_geometry(new, old)
                        and not same_derived_sketch_geometry(new, old)):
                    break
                if new.kind == 'planar_sketch' and new_ids.intersection(feature_dependencies(new)):
                    break
                key = new.id
                seen.add(key)
                for source, target in ((previous.results, results), (previous.blocked, blocked),
                                       (previous.replay_errors, replay_errors),
                                       (previous.body_names, body_names), (previous.link_issues, link_issues),
                                       (previous.measurements, measurements),
                                       (previous.reviewed_touched, reviewed_touched),
                                       (previous.model_dimension_values, model_dimension_values),
                                       (previous.drilled_threads, drilled_threads),
                                       (previous.fillet_patch_groups, fillet_patch_groups)):
                    if key in source:
                        target[key] = source[key]
                if new.kind in (LINKED_KIND, EXTERNAL_KIND, COMPONENT_MIRROR_KIND) and key in results:
                    active_links.append(new)
                if component_metadata and key in results:
                    results[key] = component_registry[key]
                values.update(measurements.get(key, {}))
                start += 1
        copied_form_charts.update((step.input_id, step.parameters.get('source_face_id'))
                                  for step in features[:start] if step.kind == 'copy_form_chain_chart'
                                  and step.id in results)
        def number(value, expected=None):
            if isinstance(value, str):
                if expected is None:
                    return evaluate_expression(value, values)
                return evaluate_expression(value, typed_scope, expected=expected)
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError('Numeric parameter must be finite.')
            return float(value)
        def count(value):
            numeric = number(value, 'scalar')
            if not numeric.is_integer() or numeric < 1 or numeric > 100:
                raise ValueError('Pattern count must be a whole number from 1 to 100.')
            return int(numeric)
        for index, feature in enumerate(features[start:], start):
            started = perf_counter_ns() if timings is not None else 0
            if not feature.id or feature.id in seen:
                raise RebuildError('Duplicate or empty feature identifier.', feature.id)
            seen.add(feature.id)
            if feature.suppressed:
                blocked[feature.id] = 'Suppressed'
                record_feature_timing(timings, feature, started, 'suppressed')
                continue
            if feature.id in replay_errors:
                blocked[feature.id] = replay_errors[feature.id]
                record_feature_timing(timings, feature, started, 'failed')
                continue
            bound_quantities.clear()
            for alias, owner in bindings_by_id.get(feature.id, {}).items():
                if alias not in model_dimension_values.get(owner, {}):
                    blocked[feature.id] = f'Model dimension {alias} is suppressed or blocked.'
                    break
                bound_quantities[alias] = model_dimension_values[owner][alias]
            if feature.id in blocked:
                record_feature_timing(timings, feature, started, 'blocked')
                continue
            failed = False
            extrusion_origins = reviewed_pattern_names = stitch_anchors = None
            try:
                source = None
                if feature.input_id:
                    if feature.input_id == feature.id or feature.input_id not in seen:
                        raise ValueError('Dependency is missing or occurs later in the timeline.')
                    input_id = feature.input_id
                    if input_id not in results and feature.kind == LINKED_KIND:
                        from UI.model.linked_occurrence import linked_input_after_suppression

                        input_id = linked_input_after_suppression(feature, features[:index], results)
                    if input_id not in results:
                        blocked[feature.id] = f'Dependency {feature.input_id} is suppressed or blocked.'
                        continue
                    source = results[input_id]
                args = (construction_parameters(feature) if DISPLAY_EXTENT in feature.parameters
                        else feature.parameters)
                if ALIASES in args or BINDINGS in args:
                    args = {key: value for key, value in args.items() if key not in (ALIASES, BINDINGS)}
                if feature.kind in ('datum_plane','datum_axis','datum_point'):
                    from UI.model.component_datum_scope import read_datum_scope,datum_scope_on_prefix,COMPONENT_LOCAL_DATUM
                    if (scope:=read_datum_scope(args)) is not None:
                        if scope[0] not in seen:
                            raise ValueError('The component construction owner is missing or comes later in the timeline.')
                        if scope[0] not in results:
                            blocked[feature.id]='The component construction owner is suppressed or blocked.'
                            continue
                        datum_scope_on_prefix(args,features[:index],results)
                        if args.get('method')==COMPONENT_LOCAL_DATUM and args.get('frame_witness') not in results:
                            if args.get('frame_witness') not in seen:
                                raise ValueError('The reviewed component construction frame is missing.')
                            blocked[feature.id]='The component construction frame is suppressed or blocked.'
                            continue
                if link_issues:
                    from UI.model.sketch_intersection_groups import uses_unresolved_section
                    parents = feature_dependencies(feature) & link_issues.keys()
                    if parents and uses_unresolved_section(args, (results.get(key) for key in parents)):
                        blocked[feature.id] = 'A linked intersection curve used by this operation is unresolved.'
                        continue
                full_source, body_index = source, None
                if 'body_face' in args:
                    if feature.kind not in ('move', 'scale', 'mirror', 'rectangular_pattern', 'circular_pattern', 'offset', 'shell', 'hole'):
                        raise ValueError('This operation does not support a body reference.')
                    face_index = resolve_reference(args['body_face'], source, feature.input_id, body_names=body_names.get(feature.input_id))
                    body_index = body_index_for_face(source, face_index)
                    if body_index is None:
                        raise ValueError('The referenced body is ambiguous or missing.')
                    source = list(source.solids())[body_index]
                if feature.kind == 'component_create':
                    from UI.model.component_graph import PARENT_COMPONENT, validate_live_component_parent

                    if PARENT_COMPONENT in args:
                        issue = validate_live_component_parent(args[PARENT_COMPONENT], features[:index], results)
                        if issue is not None:
                            blocked[feature.id] = issue
                            continue
                    result = component_registry[feature.id]
                elif feature.kind in ('component_ground_to_parent', 'component_pose_pin'):
                    from UI.model.component_ground import GROUND_KIND, build_parent_ground
                    from UI.model.component_pin import build_component_pin

                    if feature.kind == GROUND_KIND:
                        result, issue = build_parent_ground(feature, features[:index], results)
                    else:
                        result, issue = build_component_pin(feature, features[:index], results, body_names)
                    if issue is not None:
                        blocked[feature.id] = issue
                        continue
                elif feature.kind == MESH_COMPONENT_POSE:
                    try:
                        result = evaluate_mesh_occurrence_pose(feature, features[:index], results, body_names)
                    except UnresolvedMeshPose as exc:
                        blocked[feature.id] = str(exc)
                        continue
                elif feature.kind == 'component_assign':
                    from UI.model.component_graph import assignment_ids
                    from UI.model.component_ground import guard_grounded_assignment
                    from UI.model.component_pin import guard_pinned_assignment

                    guard_linked_assignment(active_links, args)
                    assigned, destination = assignment_ids(feature)
                    guard_grounded_assignment(features[:index], results, assigned, destination)
                    guard_pinned_assignment(features[:index], results, assigned, destination)
                    result, issue = assign_result(feature, body_names, results, seen, features[:index])
                    if issue is not None:
                        blocked[feature.id] = issue
                        continue
                elif feature.kind == 'tangent_slider_relationship':
                    from UI.model.tangent_relationship import build_tangent_relationship

                    try:
                        result = build_tangent_relationship(feature, features[:index], results, body_names)
                    except (ValueError, RuntimeError) as exc:
                        blocked[feature.id] = str(exc)
                        continue
                elif feature.kind == 'component_contact_settings':
                    from UI.model.component_contact import contact_settings

                    if feature.input_id is not None:
                        raise ValueError('Contact settings must not have a solid input.')
                    result = contact_settings(args)
                    if result.mode != 'off' and any(step.kind == 'tangent_slider_relationship' and not step.suppressed
                                                    for step in features[:index]):
                        raise ValueError('Slider Tangency cannot be combined with Contact Sets, Motion Links or serial joints.')
                elif feature.kind in COMPONENT_PLACEMENT_KINDS:
                    builder = build_component_translation if feature.kind == PLACEMENT_KIND else build_component_position_set
                    result, issue = builder(feature, features[:index], results, body_names, seen)
                    if issue is not None:
                        blocked[feature.id] = issue
                        continue
                elif feature.kind in ASSEMBLY_JOINT_KINDS:
                    result, issue = build_rigid_joint(feature, features[:index], results, body_names, seen)
                    if issue is not None:
                        blocked[feature.id] = issue
                        continue
                elif feature.kind == 'assembly_pose_preset':
                    from UI.model.assembly_pose_preset import evaluate_preset
                    result = evaluate_preset(feature, features[:index])
                elif feature.kind == MOTION_LINK_KIND:
                    from UI.model.motion_link import evaluate_motion_link
                    result, issue = evaluate_motion_link(feature, features[:index], results)
                    if issue is not None:
                        blocked[feature.id] = issue
                        continue
                elif feature.kind in JOINT_ORIGIN_KINDS:
                    try:
                        result = build_joint_origin(feature, features[:index], results, body_names)
                    except ValueError as exc:
                        blocked[feature.id] = str(exc)
                        continue
                elif feature.kind == 'datum_plane' and args.get('method') == JOINT_PLANE_METHOD:
                    origin_id = args.get('origin_id')
                    if not isinstance(origin_id, str) or origin_id == feature.id or origin_id not in seen:
                        raise ValueError('The Joint Origin is missing or occurs later in the Timeline.')
                    try:
                        result = resolve_origin_frame(results.get(origin_id), feature.input_id,
                                                      features[:index], results, body_names)
                    except ValueError as exc:
                        blocked[feature.id] = str(exc)
                        continue
                elif feature.kind == 'offset_surface':
                    from UI.model.surface_body import rebuild_surface_body
                    result = rebuild_surface_body(source, feature.input_id, args,
                                                  body_names.get(feature.input_id, ()), number)
                elif feature.kind == 'offset_freeform_surface':
                    from UI.model.freeform_surface_offset import rebuild_freeform_offset
                    result = rebuild_freeform_offset(source, feature.input_id, args,
                                                     body_names.get(feature.input_id, ()), number)
                elif feature.kind == 'offset_polygonal_native_spline':
                    from UI.model.polygonal_spline_offset import rebuild_polygonal_offset

                    result = rebuild_polygonal_offset(source,feature.input_id,args,body_names.get(feature.input_id,()),number)
                elif feature.kind == 'offset_conical_surface':
                    from UI.model.conical_surface_offset import rebuild_conical_offset
                    result = rebuild_conical_offset(source, feature.input_id, args,
                                                     body_names.get(feature.input_id, ()), number)
                elif feature.kind in ('offset_toroidal_surface', 'extract_toroidal_sector', 'extend_toroidal_surface'):
                    from UI.model.toroidal_surface_tools import (
                        rebuild_toroidal_extension, rebuild_toroidal_offset, rebuild_toroidal_sector,
                    )

                    if feature.kind == 'extend_toroidal_surface':
                        result = rebuild_toroidal_extension(source, args, number)
                    else:
                        rebuild_torus = (rebuild_toroidal_offset if feature.kind == 'offset_toroidal_surface'
                                         else rebuild_toroidal_sector)
                        result = rebuild_torus(source, feature.input_id, args,
                                               body_names.get(feature.input_id, ()), number)
                elif feature.kind == 'offset_spherical_surface':
                    from UI.model.round_surface_thicken import rebuild_spherical_offset

                    result = rebuild_spherical_offset(source, feature.input_id, args,
                                                       body_names.get(feature.input_id, ()), number)
                elif feature.kind == 'offset_cylindrical_surface':
                    from UI.model.cylindrical_surface_offset import rebuild_cylindrical_offset
                    result = rebuild_cylindrical_offset(source, feature.input_id, args,
                                                        body_names.get(feature.input_id, ()), number)
                elif feature.kind == 'restore_outer_trim_surface':
                    from UI.model.restore_spline_domain import RESTORE_NATIVE_SPLINE_DOMAIN,restore_spline_domain
                    from UI.model.restore_polygonal_spline_domain import (
                        RESTORE_HOLED_POLYGONAL_DOMAIN,RESTORE_POLYGONAL_SPLINE_DOMAIN,restore_polygonal_domain,
                    )
                    from UI.model.restore_projected_spline_trim import (
                        RESTORE_PROJECTED_SPLINE, restore_projected_parent_id, restore_projected_spline_outer,
                    )
                    if RESTORE_PROJECTED_SPLINE in args:
                        trimmed_step = next((item for item in features[:index] if item.id == feature.input_id), None)
                        ancestor_id = args.get('ancestor_surface_id')
                        if (set(args) != {RESTORE_PROJECTED_SPLINE, 'ancestor_surface_id'}
                                or args[RESTORE_PROJECTED_SPLINE] is not True
                                or not isinstance(ancestor_id, str)
                                or restore_projected_parent_id(trimmed_step) != ancestor_id
                                or ancestor_id not in results):
                            raise ValueError('The saved immediate finite trim source is missing or no longer matches.')
                        result = restore_projected_spline_outer(trimmed_step, source, results[ancestor_id])
                    elif RESTORE_POLYGONAL_SPLINE_DOMAIN in args or RESTORE_HOLED_POLYGONAL_DOMAIN in args:
                        with_holes = RESTORE_HOLED_POLYGONAL_DOMAIN in args
                        marker = RESTORE_HOLED_POLYGONAL_DOMAIN if with_holes else RESTORE_POLYGONAL_SPLINE_DOMAIN
                        if args != {marker:True}:
                            raise ValueError('Invalid polygonal native spline restoration settings.')
                        result = restore_polygonal_domain(source,preserve_holes=with_holes)
                    elif RESTORE_NATIVE_SPLINE_DOMAIN in args:
                        if args!={RESTORE_NATIVE_SPLINE_DOMAIN:True}:
                            raise ValueError('Invalid native spline outer restoration settings.')
                        result=restore_spline_domain(source)
                    else:
                        from UI.model.restore_outer_trim import restorable_outer_trim_parent, restore_outer_trim
                        trimmed_step = next((item for item in features[:index] if item.id == feature.input_id), None)
                        ancestor_id = args.get('ancestor_surface_id')
                        if (set(args) != {'ancestor_surface_id'} or not isinstance(ancestor_id, str)
                                or trimmed_step is None or restorable_outer_trim_parent(trimmed_step) != ancestor_id
                                or ancestor_id not in results):
                            raise ValueError('The saved immediate finite trim source is missing or no longer matches.')
                        result = restore_outer_trim(source, results[ancestor_id])
                elif feature.kind == 'untrim_surface':
                    from UI.model.selective_untrim import SELECTIVE_UNTRIM, untrim_one_circular_hole
                    from UI.model.native_untrim import NATIVE_UNTRIM,NATIVE_MULTI_UNTRIM,untrim_native_loop,untrim_native_loops
                    from UI.model.surface_body import planar_untrim_internal_holes

                    if args == {'remove': 'all_internal'}:
                        result = planar_untrim_internal_holes(source)
                    elif set(args) == {'remove', 'hole'} and args['remove'] == SELECTIVE_UNTRIM:
                        result, _ = untrim_one_circular_hole(source, args['hole'])
                    elif set(args) == {'remove', 'hole'} and args['remove'] == NATIVE_UNTRIM:
                        result, _ = untrim_native_loop(source, args['hole'])
                    elif set(args)=={'remove','holes'} and args['remove']==NATIVE_MULTI_UNTRIM:
                        if not isinstance(args['holes'],list) or len(args['holes'])<2:
                            raise ValueError('Select at least two distinct native trim loops.')
                        result,_=untrim_native_loops(source,args['holes'])
                    else:
                        raise ValueError('Untrim requires all internal planar holes or one identifiable trim loop.')
                elif feature.kind == 'extend_opposite_planar_surface':
                    from UI.model.surface_body import extend_opposite_surface_edges
                    result = extend_opposite_surface_edges(source, feature.input_id, args, number)
                elif feature.kind in ('trim_parametric_surface', 'extend_parametric_surface'):
                    from UI.model.parametric_surface_extension import rebuild_parametric_surface
                    result = rebuild_parametric_surface(source, feature.kind, args, number)
                elif feature.kind == 'extend_spherical_surface':
                    from UI.model.spherical_surface_extend import rebuild_spherical_extend
                    result = rebuild_spherical_extend(source, args, number)
                elif feature.kind == 'extend_conical_surface':
                    from UI.model.conical_surface_extend import rebuild_conical_extend
                    result = rebuild_conical_extend(source, args, number)
                elif feature.kind == 'extend_cylindrical_surface':
                    from UI.model.cylindrical_surface_extend import rebuild_cylindrical_extend
                    result = rebuild_cylindrical_extend(source, args, number)
                elif feature.kind == 'extend_hinged_surface':
                    from UI.model.hinged_surface_extension import rebuild_hinged_surface
                    result = rebuild_hinged_surface(source, args, number)
                elif feature.kind == 'extend_planar_surface':
                    from UI.model.surface_body import planar_extend_surface
                    result = planar_extend_surface(source, feature.input_id, args, number)
                elif feature.kind in ('stitch_planar_surfaces', 'stitch_open_shell'):
                    from UI.model.surface_body import planar_stitch_second_id, sew_open_shell, stitch_planar_surfaces
                    second_id = planar_stitch_second_id(args)
                    if second_id in (feature.id, feature.input_id) or second_id not in seen:
                        raise ValueError('Planar Stitch needs a distinct second surface earlier in the Timeline.')
                    if second_id not in results:
                        blocked[feature.id] = 'The second Stitch surface is suppressed or blocked.'
                        continue
                    result = (sew_open_shell(source, results[second_id], source_ids=(feature.input_id, second_id))
                              if feature.kind == 'stitch_open_shell' else stitch_planar_surfaces(source, results[second_id]))
                elif feature.kind == 'stitch_open_shell_with_tolerance':
                    from UI.model.tolerant_surface_stitch import sew_open_shell_with_tolerance, tolerant_stitch_source
                    second_id = tolerant_stitch_source(args)
                    if second_id in (feature.id, feature.input_id) or second_id not in seen:
                        raise ValueError('Tolerant Stitch needs a distinct second surface earlier in the Timeline.')
                    if second_id not in results:
                        blocked[feature.id] = 'The second Stitch surface is suppressed or blocked.'
                        continue
                    result = sew_open_shell_with_tolerance(source, results[second_id], feature.input_id, args, number)
                elif feature.kind == 'extract_solid_face':
                    from UI.model.extract_solid_face import extract_solid_face
                    result = extract_solid_face(source, feature.input_id, args, body_names.get(feature.input_id))
                elif feature.kind == 'extract_generated_surface_span':
                    from UI.model.extract_generated_span import extract_generated_surface_span

                    result = extract_generated_surface_span(source, args)
                elif feature.kind == 'unstitch_surface_face':
                    from UI.model.surface_body import unstitch_surface_face
                    result = unstitch_surface_face(source, args)
                elif feature.kind == 'trim_split_rectangular_surface':
                    from UI.model.split_surface_trim import split_remove_strip, split_trim_profile
                    sketch_id, _ = split_trim_profile(args)
                    if not any(item.id == sketch_id and item.kind == 'planar_sketch' for item in features[:index]):
                        raise ValueError('The split trim needs a saved strip sketch earlier in the Timeline.')
                    if sketch_id not in results:
                        blocked[feature.id] = 'The split trim sketch is suppressed or blocked.'
                        continue
                    result = split_remove_strip(source, feature.input_id, results[sketch_id], args)
                elif feature.kind == 'trim_extrusion_native_round_slot':
                    from UI.model.trim_extrusion_round_slot import trim_extrusion_round_slot
                    result = trim_extrusion_round_slot(source, args)
                elif feature.kind == 'trim_surface_with_solid':
                    from UI.model.solid_surface_trim import solid_trim_arguments, trim_surface_with_solid
                    tool_id, _ = solid_trim_arguments(args)
                    if tool_id not in seen or tool_id == feature.id:
                        raise ValueError('The trim solid must occur earlier in the Timeline.')
                    if tool_id not in results:
                        blocked[feature.id] = 'The saved trim solid is suppressed or blocked.'
                        continue
                    result = trim_surface_with_solid(source, results[tool_id], body_names.get(tool_id, ()), args)
                elif feature.kind == 'trim_planar_surface':
                    from UI.model.surface_body import trim_planar_surface, trim_surface_profile
                    sketch_id, _ = trim_surface_profile(args)
                    if not any(item.id == sketch_id and item.kind == 'planar_sketch' for item in features[:index]):
                        raise ValueError('Planar Trim needs a saved planar sketch earlier in the Timeline.')
                    if sketch_id not in results:
                        blocked[feature.id] = 'The trim sketch is suppressed or blocked.'
                        continue
                    result = trim_planar_surface(source, results[sketch_id], args)
                elif feature.kind in ('trim_polynomial_surface_with_sketch', 'trim_polynomial_surface_with_conic',
                                       'trim_polynomial_surface_with_concave'):
                    from UI.model.surface_body import resolve_closed_planar_profile
                    from UI.model.trim_polynomial_spline_concave import CONCAVE_SPLINE_TRIM_KIND, trim_polynomial_with_concave
                    from UI.model.trim_polynomial_spline_conic import CONIC_SPLINE_TRIM_KIND, trim_polynomial_with_conics
                    from UI.model.trim_polynomial_spline_polygon import (
                        PRESERVE_SPLINE_TRIM_HOLES, polynomial_trim_profiles, trim_polynomial_with_polygons,
                    )

                    references = polynomial_trim_profiles(args)
                    sketches = {item.id for item in features[:index] if item.kind == 'planar_sketch'}
                    if any(identity not in sketches for identity, _key in references):
                        raise ValueError('Projected Spline Trim needs an earlier saved planar sketch.')
                    if any(identity not in results for identity, _key in references):
                        blocked[feature.id] = 'The trim sketch is suppressed or blocked.'
                        continue
                    profiles = tuple(resolve_closed_planar_profile(results[identity], key) for identity, key in references)
                    preserve = args.get(PRESERVE_SPLINE_TRIM_HOLES) is True
                    recipes = {CONCAVE_SPLINE_TRIM_KIND: trim_polynomial_with_concave,
                               CONIC_SPLINE_TRIM_KIND: trim_polynomial_with_conics}
                    recipe = recipes.get(feature.kind, trim_polynomial_with_polygons)
                    result = recipe(source, profiles, args['operation'], preserve_holes=preserve)
                elif feature.kind == 'split_projected_spline':
                    from UI.model.split_projected_spline import projected_split_references, split_projected_spline_regions
                    from UI.model.surface_body import resolve_closed_planar_profile
                    from UI.model.trim_polynomial_spline_polygon import PRESERVE_SPLINE_TRIM_HOLES

                    refs = projected_split_references(args)
                    sketches = {item.id for item in features[:index] if item.kind == 'planar_sketch'}
                    if any(identity not in sketches for identity, _key in refs):
                        raise ValueError('Projected Spline Trim needs an earlier saved planar sketch.')
                    if any(identity not in results for identity, _key in refs):
                        blocked[feature.id] = 'The trim sketch is suppressed or blocked.'
                        continue
                    regions = tuple(((identity, key), resolve_closed_planar_profile(results[identity], key))
                                    for identity, key in refs)
                    result = split_projected_spline_regions(source, regions, preserve_holes=args.get(PRESERVE_SPLINE_TRIM_HOLES) is True)
                elif feature.kind == 'split_projected_spline_inside':
                    from UI.model.split_projected_spline import projected_split_inside

                    siblings = tuple(item.parameters for item in features[:index]
                                     if item.kind == feature.kind and item.input_id == feature.input_id)
                    result = projected_split_inside(source, args, siblings=siblings)
                elif feature.kind == 'patch_two_interior_points':
                    from UI.model.surface_body import interior_patch_two_ids, patch_two_interior_points
                    point_ids = interior_patch_two_ids(args)
                    datum_ids = {item.id for item in features[:index] if item.kind == 'datum_point'}
                    if any(identity not in datum_ids for identity in point_ids):
                        raise ValueError('Two-Point Patch needs two construction points earlier in the Timeline.')
                    if any(identity not in results for identity in point_ids):
                        blocked[feature.id] = 'A Two-Point Patch construction point is suppressed or blocked.'
                        continue
                    points = tuple(results[identity] for identity in point_ids)
                    result = FeatureGraph._triangular_point_result(features[:index], feature, source, args, points)
                    if result is None:
                        result = patch_two_interior_points(source, *points)
                elif feature.kind == 'surface_body_mirror':
                    from UI.model.surface_body_mirror import (
                        surface_mirror, surface_mirror_dependencies, validate_independent_surface_mirror,
                    )
                    refs = surface_mirror_dependencies(args)
                    if feature.id in refs or not refs.issubset(seen):
                        raise ValueError('Choose an earlier mirror plane.')
                    if not refs.issubset(results):
                        blocked[feature.id] = 'The selected mirror plane is suppressed or blocked.'
                        continue
                    try:
                        validate_independent_surface_mirror(feature, features[:index])
                        result = surface_mirror(source, args, results, body_names)
                    except ValueError as error:
                        blocked[feature.id] = str(error)
                        continue
                elif feature.kind == 'surface_body_pattern':
                    from UI.model.surface_body_pattern import surface_pattern_axis, surface_pattern_copy, surface_pattern_path
                    if 'path' in args or 'model_path' in args:
                        path_id, _ = surface_pattern_path(args)
                        if not any(item.id == path_id and ('model_path' in args or item.kind == 'planar_sketch')
                                   for item in features[:index]):
                            raise ValueError('Select an earlier sketch path or solid edge.')
                        if path_id not in results:
                            blocked[feature.id] = 'The pattern path is suppressed or blocked.'
                            continue
                        try:
                            result = surface_pattern_copy(source, args, results, body_names)
                        except ValueError as error:
                            blocked[feature.id] = str(error)
                            continue
                    else:
                        datum = surface_pattern_axis(args) if 'axis' in args else None
                        if datum is not None:
                            if not any(item.id == datum and item.kind == 'datum_axis' for item in features[:index]):
                                raise ValueError('Select an earlier construction axis.')
                            if datum not in results:
                                blocked[feature.id] = 'The construction axis is no longer available.'
                                continue
                        result = surface_pattern_copy(source, args, results)
                elif feature.kind == 'form_bridge':
                    from UI.model.form_bridge import bridge_options, build_form_bridge

                    end_id, _axis, _refine, _union, _warped, _curvature = bridge_options(args)
                    prefix = features[:index]
                    if feature.input_id is None or end_id == feature.input_id or not {
                            feature.input_id, end_id}.issubset(
                                item.id for item in prefix if item.kind == 'form_plane'):
                        raise ValueError('Choose two different earlier Form Planes for the bridge.')
                    if end_id not in results:
                        blocked[feature.id] = 'The end Form Plane is suppressed or blocked.'
                        continue
                    try:
                        result = build_form_bridge(replace(feature, parameters=args), prefix, results)
                    except ValueError as error:
                        # Keep the saved step when a valid upstream edit makes
                        # the seam incompatible, but never publish stale geometry.
                        blocked[feature.id] = str(error)
                        continue
                elif feature.kind == 'form_bridge_quilt_result':
                    from UI.model.form_bridge_quilt import build_form_bridge_quilt

                    prefix = features[:index]
                    bridge_step = next((item for item in prefix if item.id == feature.input_id
                                        and item.kind == 'form_bridge'), None)
                    if args or bridge_step is None:
                        raise ValueError('An open Form quilt requires only an earlier editable Form Bridge.')
                    if any(item.kind == feature.kind and item.input_id == feature.input_id for item in prefix):
                        raise ValueError('This Form Bridge already has an open quilt result.')
                    from UI.model.form_plane_mosaic import reserved_mosaic_sources
                    if {bridge_step.input_id, bridge_step.parameters.get('end')} & reserved_mosaic_sources(prefix):
                        raise ValueError('An original chart already belongs to an active finished Form shell.')
                    try:
                        result = build_form_bridge_quilt(bridge_step, prefix, results)
                    except ValueError as error:
                        blocked[feature.id] = str(error)
                        continue
                elif feature.kind == 'form_plane_t_junction_result':
                    from UI.model.form_t_junction import t_junction_ids, build_form_t_junction
                    from UI.model.form_plane_mosaic import mosaic_unavailable_sources

                    prefix=features[:index];members=set(t_junction_ids(args))
                    if feature.input_id is not None or not members <= {item.id for item in prefix if item.kind=='form_plane'}:
                        raise ValueError('A Form T junction requires three earlier original editable Form Planes.')
                    if members & mosaic_unavailable_sources(prefix):
                        raise ValueError('An original chart already belongs to an active finished Form shell.')
                    try:
                        result=build_form_t_junction(args,prefix,results)
                    except ValueError as error:
                        blocked[feature.id]=str(error)
                        continue
                elif feature.kind == 'form_plane_mosaic_result':
                    from UI.model.form_plane_mosaic import mosaic_tiles, build_form_mosaic, mosaic_unavailable_sources

                    prefix = features[:index]
                    members = {tile.owner for tile in mosaic_tiles(args)}
                    if feature.input_id is not None or not members <= {item.id for item in prefix if item.kind == 'form_plane'}:
                        raise ValueError('A Form mosaic requires earlier original editable Form Planes.')
                    if members & mosaic_unavailable_sources(prefix):
                        raise ValueError('An original chart already belongs to an active finished Form shell.')
                    try:
                        result = build_form_mosaic(args,prefix,results)
                    except ValueError as error:
                        blocked[feature.id] = str(error)
                        continue
                elif feature.kind == 'form_bridge_chain_result':
                    from UI.model.form_bridge_chain import (
                        authored_form_chain_members, bridge_chain_ids, reserved_form_chain_owners, sew_form_bridge_chain,
                    )

                    prefix = features[:index]
                    chain_ids = bridge_chain_ids(args)
                    if feature.input_id is not None or not set(chain_ids) <= {
                            item.id for item in prefix if item.kind == 'form_bridge'}:
                        raise ValueError('A Form chain can use only its ordered earlier editable bridges.')
                    active_chains = [item for item in prefix if item.kind == feature.kind
                                     and not item.suppressed]
                    if any(set(chain_ids).intersection(bridge_chain_ids(item.parameters)) for item in active_chains):
                        raise ValueError('One of these bridges already belongs to an active open chain.')
                    active_members = {source for item in active_chains
                                      for source in reserved_form_chain_owners(bridge_chain_ids(item.parameters),prefix)}
                    try:
                        _,members,_ = authored_form_chain_members(chain_ids,prefix)
                    except ValueError as error:
                        blocked[feature.id] = str(error)
                        continue
                    from UI.model.form_plane_mosaic import reserved_mosaic_sources
                    if reserved_mosaic_sources(prefix).intersection(step.id for step in members):
                        raise ValueError('An original chart already belongs to an active finished Form shell.')
                    if active_members.intersection(step.id for step in members):
                        raise ValueError('An original Form Plane already belongs to another active open chain.')
                    try:
                        result = sew_form_bridge_chain(chain_ids,prefix,results)
                    except ValueError as error:
                        blocked[feature.id] = str(error)
                        continue
                elif feature.kind == 'copy_form_chain_shell':
                    from UI.model.form_bridge_chain import (
                        FORM_BRIDGE_CHAIN_KIND, authored_form_chain_members, bridge_chain_ids, check_saved_form_bridge_chain,
                    )
                    from UI.model.form_chain_surface import chain_shell_route, copy_chain_shell

                    route = chain_shell_route(args)
                    prefix = features[:index]
                    parent = next((item for item in prefix if item.id == feature.input_id
                                   and item.kind == FORM_BRIDGE_CHAIN_KIND), None)
                    if parent is None:
                        raise ValueError('Choose an earlier finished Form chain.')
                    if any(item.kind == feature.kind and item.input_id == parent.id and item.id in results
                           for item in prefix):
                        raise ValueError('This Form chain already has a linked ordinary shell.')
                    try:
                        axis, members, _ = authored_form_chain_members(bridge_chain_ids(parent.parameters), prefix)
                        if parent.id not in checked_form_chains:
                            checked_form_chains[parent.id] = check_saved_form_bridge_chain(
                                parent, prefix, results, source_ids=tuple(member.id for member in members))
                        result = copy_chain_shell(checked_form_chains[parent.id], axis, route)
                    except (ValueError, RuntimeError) as error:
                        blocked[feature.id] = str(error)
                        continue
                elif feature.kind == 'copy_form_chain_chart':
                    from UI.model.form_bridge_chain import FORM_BRIDGE_CHAIN_KIND, check_saved_form_bridge_chain
                    from UI.model.form_chain_surface import chain_chart_identity, copy_chain_chart

                    member = chain_chart_identity(args)
                    parent = next((item for item in features[:index] if item.id == feature.input_id
                                   and item.kind == FORM_BRIDGE_CHAIN_KIND), None)
                    if parent is None:
                        raise ValueError('Choose an earlier finished Form chain.')
                    token = (parent.id, member)
                    if token in copied_form_charts:
                        raise ValueError('This Form chart already has a linked ordinary surface.')
                    try:
                        if parent.id not in checked_form_chains:
                            checked_form_chains[parent.id] = check_saved_form_bridge_chain(parent, features[:index], results)
                        result = copy_chain_chart(checked_form_chains[parent.id], member)
                    except (ValueError, RuntimeError) as error:
                        blocked[feature.id] = str(error)
                        continue
                    copied_form_charts.add(token)
                elif feature.kind == 'form_bridge_surface_result':
                    from UI.model.form_bridge_output import build_form_bridge_output

                    if not any(item.id == feature.input_id and item.kind == 'form_bridge'
                               for item in features[:index]):
                        raise ValueError('Choose an earlier editable Form Bridge for the surface result.')
                    result = build_form_bridge_output(source, args)
                elif feature.kind == 'form_plane_surface_result':
                    from UI.model.form_plane_output import build_form_plane_output

                    if not any(item.id == feature.input_id and item.kind == 'form_plane'
                               for item in features[:index]):
                        raise ValueError('Choose an earlier editable Form Plane for the surface result.')
                    result = build_form_plane_output(source, args)
                elif feature.kind == 'form_plane':
                    from UI.model.form_plane import build_form_plane

                    if feature.input_id is not None and (
                            not isinstance(source, cad.Plane) or not any(
                                item.id == feature.input_id and item.kind == 'datum_plane'
                                for item in features[:index])):
                        raise ValueError('Select a valid earlier construction plane for the form.')
                    result = build_form_plane(args, source)
                elif feature.kind == 'faceted_mesh_surface':
                    from UI.model.document_mesh_faceted_surface import build_faceted_surface

                    if feature.input_id is not None:
                        raise ValueError('A native faceted sheet must not have an input feature.')
                    result=build_faceted_surface(args)
                elif feature.kind == 'bezier_surface':
                    from UI.model.bezier_surface import bezier_surface

                    if feature.input_id is not None:
                        raise ValueError('This Bézier surface must have no input feature.')
                    result = bezier_surface(args)
                elif feature.kind == 'patch_rectangular_bezier_rail':
                    from UI.model.rail_patch import rail_arguments, rectangular_rail_patch
                    from UI.model.multi_rail_patch import (MULTI_RAILS,NATIVE_RAILS,RAIL_POINTS,multi_rail_arguments,
                                                          rail_point_arguments,rectangular_multi_rail_patch)
                    from UI.model.triangular_patch import TRIANGULAR_PATCH_BOUNDARY
                    from UI.model.triangular_patch_rail import (
                        TRIANGULAR_RAIL_CONSTRAINT, TRIANGULAR_RAIL_FAMILY,
                        fit_triangular_rail_family, triangular_family_references,
                    )

                    family = TRIANGULAR_RAIL_FAMILY in args
                    triangular = family or args.get(TRIANGULAR_RAIL_CONSTRAINT) is True
                    if family:
                        references = triangular_family_references(args)
                    elif MULTI_RAILS in args:
                        references = multi_rail_arguments(args)
                    else:
                        excluded = (TRIANGULAR_RAIL_CONSTRAINT,RAIL_POINTS) if triangular else ()
                        references = (rail_arguments({key:value for key,value in args.items() if key not in excluded}),)
                    if any(identity in (feature.id,feature.input_id) or identity not in seen
                           for identity,_ in references):
                        raise ValueError('Every Bézier rail must come from a distinct earlier surface.')
                    if any(identity not in results for identity,_ in references):
                        blocked[feature.id] = 'A source Bézier rail is suppressed or blocked.'
                        continue
                    point_ids = rail_point_arguments(args) if MULTI_RAILS in args or triangular else ()
                    datum_ids = {item.id for item in features[:index] if item.kind=='datum_point'}
                    if (triangular and len(point_ids)>2) or any(identity not in datum_ids for identity in point_ids):
                        raise ValueError('Triangular Rail Patch needs up to two earlier construction points.'
                                         if triangular else 'Choose earlier construction points for the rail patch.')
                    if any(identity not in results for identity in point_ids):
                        blocked[feature.id] = 'A source construction point is suppressed or blocked.'
                        continue
                    boundaries = tuple((results[identity],side) for identity,side in references)
                    points = tuple(results[identity] for identity in point_ids)
                    if triangular:
                        boundary = next((item for item in features[:index] if item.id == feature.input_id),None)
                        if (boundary is None or boundary.kind != 'patch_boundary_surface'
                                or boundary.parameters.get(TRIANGULAR_PATCH_BOUNDARY) is not True):
                            raise ValueError('Choose an earlier native triangular Spatial Patch.')
                        result = fit_triangular_rail_family(source,boundaries,points)
                    elif NATIVE_RAILS in args:
                        from UI.model.native_rail_patch import rectangular_native_rail_patch
                        result = rectangular_native_rail_patch(source,boundaries,points)
                    elif MULTI_RAILS in args:
                        result = rectangular_multi_rail_patch(source,boundaries,points)
                    else:
                        (rail,side), = boundaries
                        result = rectangular_rail_patch(source,rail,side)

                elif feature.kind == 'patch_interior_point':
                    from UI.model.surface_body import interior_patch_point_id, patch_interior_point
                    point_id = interior_patch_point_id(args)
                    if not any(item.id == point_id and item.kind == 'datum_point' for item in features[:index]):
                        raise ValueError('Point Patch needs a construction point earlier in the Timeline.')
                    if point_id not in results:
                        blocked[feature.id] = 'The Point Patch construction point is suppressed or blocked.'
                        continue
                    result = FeatureGraph._triangular_point_result(features[:index], feature, source, args, (results[point_id],))
                    if result is None:
                        result = patch_interior_point(source, results[point_id])
                elif feature.kind == 'patch_surface':
                    from UI.model.surface_body import patch_planar_profile
                    if not any(item.id == feature.input_id and item.kind == 'planar_sketch'
                               for item in features[:index]):
                        raise ValueError('Patch Surface needs a saved planar sketch.')
                    result = patch_planar_profile(source, args)
                elif feature.kind == 'patch_boundary_surface':
                    from UI.model.surface_body import rebuild_boundary_patch
                    result = rebuild_boundary_patch(source, feature.input_id, args, body_names.get(feature.input_id))
                elif feature.kind == 'extrude_surface':
                    from UI.model.surface_body import SURFACE_KINDS, extrude_sketch_segment
                    from UI.model.surface_extrude_extent import get_surface_extrude_target
                    from UI.model.surface_extrude_target import (
                        EXTRUDE_PLANE_KINDS, EXTRUDE_SOLID_KINDS, resolve_extrude_solid_face,
                    )

                    if not any(item.id == feature.input_id and item.kind == 'planar_sketch'
                               for item in features[:index]):
                        raise ValueError('Surface Extrude needs a saved planar sketch.')
                    limit = get_surface_extrude_target(args)
                    target = None
                    if limit is not None:
                        target_id = limit['feature_id']
                        solid_target = limit['kind'] in EXTRUDE_SOLID_KINDS
                        kinds = {'datum_plane'} if limit['kind'] in EXTRUDE_PLANE_KINDS else SURFACE_KINDS
                        if not any(item.id == target_id and (solid_target or item.kind in kinds)
                                   for item in features[:index]):
                            raise ValueError('The Surface Extrude target must be an earlier plane or planar surface.')
                        if target_id not in results:
                            blocked[feature.id] = 'The Surface Extrude target is suppressed or blocked.'
                            continue
                        target = results[target_id]
                        if solid_target:
                            target = resolve_extrude_solid_face(limit, target, body_names.get(target_id))
                    result = extrude_sketch_segment(source, args, number, target=target)
                elif feature.kind == 'offset_axial_surface_shell':
                    from UI.model.axial_surface_offset import axial_offset_record, offset_axial_shell

                    result = offset_axial_shell(source, number(axial_offset_record(args), 'length'))
                elif feature.kind == 'continue_polynomial_polygon_spline':
                    from UI.model.bezier_polygon_continuation import rebuild_bezier_polygon_continuation

                    result=rebuild_bezier_polygon_continuation(source,args,lambda raw:number(raw,'length'))
                elif feature.kind == 'adjust_native_polygon_spline_side':
                    from UI.model.polygonal_spline_range import rebuild_polygon_spline_side

                    result = rebuild_polygon_spline_side(source,args,lambda raw:number(raw,'length'))
                elif feature.kind == 'extend_axial_surface_shell':
                    from UI.model.axial_surface_range import rebuild_axial_range

                    result = rebuild_axial_range(source, args, lambda raw: number(raw, 'length'))
                elif feature.kind == 'ruled_surface_loft':
                    from UI.model.ruled_surface_loft import build_ruled_surface_loft, ruled_loft_sections

                    sections = ruled_loft_sections(args)
                    prior = {item.id for item in features[:index] if item.kind == 'planar_sketch'}
                    owners = {item.source for item in sections}
                    if feature.input_id != sections[0].source or not owners <= prior:
                        raise ValueError('Every ruled loft section must be an earlier saved planar sketch.')
                    if owners - results.keys():
                        blocked[feature.id] = 'A ruled loft section is suppressed or blocked.'
                        continue
                    result = build_ruled_surface_loft(args, results)
                elif feature.kind == 'revolve_surface':
                    from UI.model.surface_body import revolve_sketch_segment, surface_revolution_axis_id
                    axis_id = surface_revolution_axis_id(args)
                    prior_kinds = {item.id: item.kind for item in features[:index]}
                    if prior_kinds.get(feature.input_id) != 'planar_sketch':
                        raise ValueError('Surface Revolve needs a saved planar sketch.')
                    if prior_kinds.get(axis_id) != 'datum_axis':
                        raise ValueError('The construction axis is missing or occurs later in the Timeline.')
                    if axis_id not in results:
                        blocked[feature.id] = 'The construction axis is suppressed or blocked.'
                        continue
                    result = revolve_sketch_segment(source, results[axis_id], args, number)
                elif feature.kind in ('sweep_surface', 'sweep_arc_surface'):
                    from UI.model.surface_body import surface_sweep_path, sweep_sketch_segment
                    guide_id, _ = surface_sweep_path(args, arc=feature.kind == 'sweep_arc_surface')
                    prior_kinds = {item.id: item.kind for item in features[:index]}
                    if (guide_id == feature.input_id or prior_kinds.get(feature.input_id) != 'planar_sketch'
                            or prior_kinds.get(guide_id) != 'planar_sketch'):
                        raise ValueError('Surface Sweep needs a profile and a path from different prior planar sketches.')
                    if guide_id not in results:
                        blocked[feature.id] = 'The Surface Sweep path sketch is suppressed or blocked.'
                        continue
                    if feature.kind == 'sweep_arc_surface':
                        from UI.model.arc_surface_sweep import sweep_arc_sketch_segment
                        result = sweep_arc_sketch_segment(source, results[guide_id], args, number)
                    else:
                        result = sweep_sketch_segment(source, results[guide_id], args, number)
                elif feature.kind == 'loft_surface':
                    from UI.model.surface_body import loft_sketch_segments, surface_loft_section
                    section_id, _ = surface_loft_section(args)
                    prior_kinds = {item.id: item.kind for item in features[:index]}
                    if (section_id == feature.input_id or prior_kinds.get(feature.input_id) != 'planar_sketch'
                            or prior_kinds.get(section_id) != 'planar_sketch'):
                        raise ValueError('Surface Loft needs two sections from different prior planar sketches.')
                    if section_id not in results:
                        blocked[feature.id] = 'The second Surface Loft sketch is suppressed or blocked.'
                        continue
                    result = loft_sketch_segments(source, results[section_id], args)
                elif feature.kind == 'sheet_base_flange':
                    from UI.model.sheet_base_flange import build_base_flange

                    if not any(item.id == feature.input_id and item.kind == 'planar_sketch'
                               for item in features[:index]):
                        raise ValueError('Base Flange needs a saved planar sketch.')
                    base_id = args.get('base_id')
                    if base_id is not None:
                        if not isinstance(base_id, str) or base_id == feature.id or base_id not in seen:
                            raise ValueError('The Base Flange solid baseline is missing or comes later in the Timeline.')
                        if base_id not in results:
                            blocked[feature.id] = 'The Base Flange solid baseline is suppressed or blocked.'
                            continue
                    if base_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('Base Flange no longer matches the active solid at this Timeline position.')
                    result = build_base_flange(source, args, results.get(base_id), number)
                elif feature.kind == 'sheet_edge_flange':
                    from UI.model.sheet_edge_flange import FLANGE_TARGET_PLANE, build_edge_flange

                    sheet = next((item for item in features[:index] if item.id == feature.input_id
                                  and item.kind == 'sheet_base_flange'), None)
                    if sheet is None or feature.input_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('Edge Flange needs the active flat Base Flange as its source.')
                    if sheet.input_id not in results:
                        blocked[feature.id] = 'The Base Flange sketch is suppressed or blocked.'
                        continue
                    target_plane = None
                    if FLANGE_TARGET_PLANE in args:
                        target_id = args[FLANGE_TARGET_PLANE]
                        if not isinstance(target_id, str) or not any(
                                item.id == target_id and item.kind == 'datum_plane' for item in features[:index]):
                            raise ValueError('Choose an earlier construction plane for the flange end.')
                        if target_id not in results:
                            blocked[feature.id] = 'The flange target plane is suppressed or blocked.'
                            continue
                        target_plane = results[target_id]

                    base_scope = resolve_parameters(parameters)
                    for item in features[:index]:
                        if item.id == sheet.id:
                            break
                        base_scope.update(measurements.get(item.id, {}))

                    def base_number(value):
                        return evaluate_expression(value, base_scope) if isinstance(value, str) else float(value)

                    result = build_edge_flange(results[sheet.input_id], sheet.parameters, source, args, number,
                                               target_plane=target_plane, base_number=base_number)
                elif feature.kind == 'sheet_corner_relief':
                    from UI.model.sheet_corner_relief import build_sheet_corner_relief

                    sheet = next((item for item in features[:index] if item.id == feature.input_id
                                  and item.kind == 'sheet_base_flange'), None)
                    if sheet is None or feature.input_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('Corner Relief needs the active flat Base Flange.')
                    if sheet.input_id not in results:
                        blocked[feature.id] = 'The Base Flange sketch is suppressed or blocked.'
                        continue
                    base_scope = resolve_parameters(parameters)
                    for item in features[:index]:
                        if item.id == sheet.id:
                            break
                        base_scope.update(measurements.get(item.id, {}))

                    def base_number(value):
                        return evaluate_expression(value, base_scope) if isinstance(value, str) else float(value)

                    result = build_sheet_corner_relief(results[sheet.input_id], sheet.parameters, source,
                                                       args, number, base_number)
                elif feature.kind == 'sheet_line_bend':
                    from UI.model.sheet_line_bend import BendLineReferenceError, build_sheet_line_bend

                    sheet = next((item for item in features[:index] if item.id == feature.input_id
                                  and item.kind == 'sheet_base_flange'), None)
                    line_id = args.get('line_sketch')
                    line = next((item for item in features[:index] if item.id == line_id
                                 and item.kind == 'planar_sketch'), None)
                    if sheet is None or feature.input_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('Bend needs the active flat Base Flange as its source.')
                    if line is None:
                        raise ValueError('Bend needs an earlier saved line sketch.')
                    if line.id not in results or sheet.input_id not in results:
                        blocked[feature.id] = 'The saved bend line is unavailable or ambiguous.'
                        continue
                    scope = resolve_parameters(parameters)
                    for item in features[:index]:
                        if item.id == sheet.id:
                            break
                        scope.update(measurements.get(item.id, {}))

                    def base_number(value):
                        return evaluate_expression(value, scope) if isinstance(value, str) else float(value)

                    try:
                        result = build_sheet_line_bend(results[sheet.input_id], sheet.parameters, source,
                                                       results[line.id], args, number, base_number)
                    except BendLineReferenceError as error:
                        blocked[feature.id] = str(error)
                        continue
                elif feature.kind == 'sheet_opposite_returns':
                    from UI.model.sheet_opposite_returns import (build_opposite_returns, describe_opposite_returns,
                                                               opposite_return_dependencies)

                    prefix = features[:index]
                    sheet = next((item for item in prefix if item.id == feature.input_id
                                  and item.kind == 'sheet_base_flange'), None)
                    if sheet is None or feature.input_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('Opposite edge returns need the active flat Base Flange.')
                    references = opposite_return_dependencies(args)
                    available = {item.id for item in prefix if item.kind == 'datum_plane'}
                    if not references <= available:
                        raise ValueError('Choose an earlier construction plane for the flange end.')
                    if sheet.input_id not in results or not references <= results.keys():
                        blocked[feature.id] = 'The Base Flange sketch or flange end plane is suppressed or blocked.'
                        continue
                    base_scope = resolve_parameters(parameters)
                    for item in prefix:
                        if item.id == sheet.id:
                            break
                        base_scope.update(measurements.get(item.id, {}))

                    def base_number(value):
                        return evaluate_expression(value, base_scope) if isinstance(value, str) else float(value)

                    spec = describe_opposite_returns(results[sheet.input_id], sheet.parameters, args,
                                                     number, base_number, results)
                    result = build_opposite_returns(source, spec)
                elif feature.kind == 'sheet_parallel_bends':
                    from UI.model.sheet_parallel_bends import (build_parallel_bends, describe_parallel_bends,
                                                               parallel_bend_dependencies)

                    prefix = features[:index]
                    sheet = next((item for item in prefix if item.id == feature.input_id
                                  and item.kind == 'sheet_base_flange'), None)
                    if sheet is None or feature.input_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('Parallel bends need the active flat Base Flange.')
                    refs = parallel_bend_dependencies(args)
                    available = {item.id for item in prefix if item.kind == 'planar_sketch' and item.id != sheet.input_id}
                    if not refs <= available:
                        raise ValueError('Parallel bends need earlier saved line sketches other than the stock profile.')
                    if not refs <= results.keys() or sheet.input_id not in results:
                        blocked[feature.id] = 'A saved parallel bend line is unavailable or ambiguous.'
                        continue
                    base_scope = resolve_parameters(parameters)
                    for item in prefix:
                        if item.id == sheet.id:
                            break
                        base_scope.update(measurements.get(item.id, {}))

                    def base_number(value):
                        return evaluate_expression(value, base_scope) if isinstance(value, str) else float(value)

                    try:
                        spec = describe_parallel_bends(results[sheet.input_id], sheet.parameters, args,
                                                       results, number, base_number)
                        result = build_parallel_bends(source, spec)
                    except (ValueError, RuntimeError) as error:
                        blocked[feature.id] = str(error)
                        continue
                elif feature.kind in ('sheet_unfold', 'sheet_unfold_hole', 'sheet_refold'):
                    from UI.model.sheet_unfold import rebuild_unfold_operation

                    if feature.input_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('The sheet operation must follow the active sheet.')

                    def sheet_values_before(identity):
                        scope = resolve_parameters(parameters)
                        for item in features[:index]:
                            if item.id == identity:
                                break
                            scope.update(measurements.get(item.id, {}))
                        return scope

                    result = rebuild_unfold_operation(feature, features[:index], results, sheet_values_before)
                elif feature.kind == 'sheet_flat_pattern':
                    from UI.model.sheet_flat_pattern import flat_pattern_parameters, pattern_input_from_history

                    if set(args) != {'k', 'centerline', 'extents'}:
                        raise ValueError('Invalid Flat Pattern settings.')
                    if any(item.kind == 'sheet_flat_pattern' and item.input_id == feature.input_id
                           and item.id in results for item in features[:index]):
                        raise ValueError('This sheet already has a saved Flat Pattern.')

                    def values_before_sheet_feature(identity):
                        scope = resolve_parameters(parameters)
                        for item in features[:index]:
                            if item.id == identity:
                                break
                            scope.update(measurements.get(item.id, {}))
                        return scope

                    options = flat_pattern_parameters(**args)
                    spec = pattern_input_from_history(features[:index], results, feature.input_id,
                                                      values_before_sheet_feature)
                    result = spec.develop(options['k'])
                elif feature.kind == 'drawing_flat_pattern':
                    from UI.model.drawing_flat_pattern import rebuild_flat_drawing

                    if feature.input_id is not None:
                        raise ValueError('A pinned flat drawing cannot have a local solid input.')
                    if any(step.kind == feature.kind and step.id in results for step in features[:index]):
                        raise ValueError('The drawing already contains a saved flat pattern.')
                    result = rebuild_flat_drawing(args)
                elif feature.kind == 'drawing_base_view':
                    from UI.model.drawing_base_view import rebuild_drawing_base_view

                    result = rebuild_drawing_base_view(source, body_names.get(feature.input_id, ()), args)
                elif feature.kind == 'drawing_annotations':
                    from UI.model.drawing_annotations import (
                        CHILD_VIEW_KINDS, annotation_dependencies, check_annotations_clearance, rebuild_drawing_annotations,
                    )

                    base = next((step for step in features[:index] if step.id == feature.input_id
                                 and step.kind == 'drawing_base_view'), None)
                    extra = annotation_dependencies(args)
                    if base is None or any(identity not in seen for identity in extra):
                        raise ValueError('Drawing annotations must refer to earlier views on the same sheet.')
                    if any(identity not in results for identity in extra):
                        blocked[feature.id] = 'An annotated drawing view is suppressed or blocked.'
                        continue
                    if any(step.input_id == base.id and step.kind == feature.kind and not step.suppressed
                           for step in features[:index]):
                        raise ValueError('This sheet already has a set of drawing annotations.')
                    children = {step.id: results[step.id] for step in features[:index]
                                if step.input_id == base.id and step.kind in CHILD_VIEW_KINDS and step.id in results}
                    if not set(extra).issubset(children):
                        raise ValueError('Choose an active dependent view of this same drawing sheet.')
                    legacy = next((results[step.id] for step in features[:index] if step.input_id == base.id
                                   and step.kind == 'drawing_overall_dimensions' and step.id in results), None)
                    result = rebuild_drawing_annotations(source, args, children)
                    check_annotations_clearance(result, source, children.values(), legacy)
                elif feature.kind == 'drawing_overall_dimensions':
                    from UI.model.drawing_dimensions import rebuild_overall_dimensions

                    if any(step.kind == feature.kind and step.input_id == feature.input_id
                           and not step.suppressed and step.id in results for step in features[:index]):
                        raise ValueError('This view already has overall dimensions. Edit the existing dimensions.')
                    result = rebuild_overall_dimensions(source, args)
                elif feature.kind == 'drawing_projected_view':
                    from UI.model.drawing_projected_view import DUPLICATE_PLACEMENT, rebuild_projected_view

                    parent = next((step for step in features[:index]
                                   if step.id == feature.input_id and step.kind == 'drawing_base_view'), None)
                    if parent is None:
                        raise ValueError('Choose an earlier drawing base view.')
                    if any(step.kind == feature.kind and not step.suppressed and step.id in results
                           and step.input_id == parent.id and step.parameters.get('placement') == args.get('placement')
                           for step in features[:index]):
                        raise ValueError(DUPLICATE_PLACEMENT)
                    result = rebuild_projected_view(source, results.get(parent.input_id),
                                                    body_names.get(parent.input_id, ()), args)
                elif feature.kind in ('drawing_section_view', 'drawing_detail_view'):
                    from UI.model.drawing_detail_view import rebuild_detail_view
                    from UI.model.drawing_section_view import rebuild_section_view

                    parent = next((step for step in features[:index]
                                   if step.id == feature.input_id and step.kind == 'drawing_base_view'), None)
                    if parent is None:
                        raise ValueError('Choose an earlier drawing base view.')
                    if any(step.kind == feature.kind and not step.suppressed and step.id in results
                           and step.input_id == parent.id for step in features[:index]):
                        raise ValueError('The drawing already has this type of view.')
                    build = rebuild_section_view if feature.kind == 'drawing_section_view' else rebuild_detail_view
                    result = build(source, results.get(parent.input_id), body_names.get(parent.input_id, ()), args)
                elif feature.kind == 'stitch_closed_solid':
                    from UI.model.closed_surface_stitch import closed_stitch_surface_ids, stitch_closed_rectangular_solid
                    from UI.model.solid_operations import combine_solid
                    from UI.model.convex_surface_stitch import CONVEX_PLANAR_STITCH, stitch_convex_planar_solid
                    from UI.model.capped_surface_stitch import CAPPED_ROTATIONAL_STITCH, stitch_capped_rotational_solid
                    from UI.model.manifold_surface_stitch import MANIFOLD_STITCH_MODE, stitch_native_manifold_solid
                    from UI.model.cavity_surface_stitch import CAVITY_STITCH_MODE,stitch_native_cavity_solid
                    from UI.model.independent_surface_stitch import INDEPENDENT_STITCH_MODE,stitch_independent_shells

                    surface_ids = closed_stitch_surface_ids(feature.input_id, args)
                    base_id = args['base_id']
                    if (base_id is not None and (not isinstance(base_id, str) or not base_id
                                                 or base_id == feature.id or base_id not in seen)):
                        raise ValueError('The Closed Stitch solid baseline is missing or comes later in the Timeline.')
                    if any(identity == feature.id or identity not in seen for identity in surface_ids):
                        raise ValueError('All Closed Stitch surfaces must be earlier in the Timeline.')
                    if any(identity not in results for identity in surface_ids) or (base_id is not None and base_id not in results):
                        blocked[feature.id] = 'A Closed Stitch source or its solid baseline is suppressed or blocked.'
                        continue
                    if base_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('Closed Stitch no longer matches the active solid at this Timeline position.')
                    sew = {CONVEX_PLANAR_STITCH: stitch_convex_planar_solid,
                           CAPPED_ROTATIONAL_STITCH: stitch_capped_rotational_solid,
                           MANIFOLD_STITCH_MODE: stitch_native_manifold_solid,
                           CAVITY_STITCH_MODE:stitch_native_cavity_solid}.get(
                               args.get('mode'), stitch_closed_rectangular_solid)
                    if args.get('mode')==INDEPENDENT_STITCH_MODE:
                        ordered=tuple(item.id for item in features[:index] if item.id in surface_ids)
                        parts=stitch_independent_shells([results[identity] for identity in ordered],ordered)
                        sewn,stitch_anchors=parts.shape,parts.anchors
                    else:
                        sewn = sew([results[identity] for identity in surface_ids])
                    result = combine_solid(sewn, 'new_body', results.get(base_id))
                elif feature.kind in ('thicken_freeform_surface','thicken_polygonal_native_spline'):
                    from UI.model.freeform_surface_thicken import freeform_thicken, freeform_thicken_source
                    from UI.model.polygonal_spline_thicken import (
                        POLYGON_SPLINE_THICKEN_KIND,PRESERVE_POLYGON_THICKEN_HOLES,polygonal_spline_thicken,
                    )
                    from UI.model.solid_operations import combine_solid

                    preserve=feature.kind==POLYGON_SPLINE_THICKEN_KIND and args.get(PRESERVE_POLYGON_THICKEN_HOLES) is True
                    clean={key:value for key,value in args.items() if key!=PRESERVE_POLYGON_THICKEN_HOLES} if preserve else args
                    face = freeform_thicken_source(source, feature.input_id, body_names.get(feature.input_id, ()), clean)
                    base_id = args['base_id']
                    if base_id is not None and (not isinstance(base_id, str) or base_id == feature.id or base_id not in seen):
                        raise ValueError('The Thicken base is missing or comes later in the timeline.')
                    if base_id is not None and base_id not in results:
                        blocked[feature.id] = 'The Thicken base is suppressed or blocked.'
                        continue
                    if base_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('The Thicken base no longer matches the active solid at this timeline position.')
                    thickness=number(args['thickness'],'length')
                    if feature.kind==POLYGON_SPLINE_THICKEN_KIND:
                        tool=polygonal_spline_thicken(face,thickness,symmetric=args['symmetric'],preserve_holes=preserve)
                    else:
                        tool=freeform_thicken(face,thickness,symmetric=args['symmetric'])
                    result = combine_solid(tool, 'new_body', results.get(base_id))
                elif feature.kind == 'thicken_axial_surface_shell':
                    from UI.model.axial_concave_wall import CONCAVE_AXIAL_WALL_MODE, thicken_simple_closed_shell
                    from UI.model.axial_open_wall import OPEN_AXIAL_WALL_MODE, thicken_open_axial_shell
                    from UI.model.axial_surface_wall import axial_wall_settings, thicken_axial_shell
                    from UI.model.axial_wall_boolean import apply_axial_wall

                    base_id, side = axial_wall_settings(args)
                    if base_id is not None and (base_id == feature.id or base_id not in seen):
                        raise ValueError('The Thicken base is missing or comes later in the timeline.')
                    if base_id is not None and base_id not in results:
                        blocked[feature.id] = 'The Thicken base is suppressed or blocked.'
                        continue
                    if base_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('The Thicken base no longer matches the active solid at this timeline position.')
                    builders = {OPEN_AXIAL_WALL_MODE: thicken_open_axial_shell,
                                CONCAVE_AXIAL_WALL_MODE: thicken_simple_closed_shell, None: thicken_axial_shell}
                    builder = builders[args.get('section')]
                    wall = builder(source, number(args['thickness'], 'length'), side)
                    result = apply_axial_wall(wall, results.get(base_id), body_names.get(base_id, ()), args)
                elif feature.kind in ('thicken_surface', 'thicken_round_surface', 'thicken_toroidal_surface', 'thicken_cylindrical_surface',
                                      'thicken_cylindrical_surface_symmetric',
                                      'thicken_cylindrical_surface_cut'):
                    from UI.model.solid_operations import combine_solid
                    from UI.model.surface_body import cut_thickened_surface, planar_thicken, thicken_cut_target

                    from UI.model.cylindrical_surface_thicken import (
                        CYLINDRICAL_SECTOR_THICKEN, CYLINDRICAL_THICKEN_CUT_KIND, CYLINDRICAL_THICKEN_KINDS,
                        SYMMETRIC_CYLINDRICAL_THICKEN_KIND,
                        cylindrical_thicken, cylindrical_thicken_cut_target,
                    )

                    cylindrical = feature.kind in CYLINDRICAL_THICKEN_KINDS
                    symmetric_cylinder = feature.kind == SYMMETRIC_CYLINDRICAL_THICKEN_KIND
                    cylindrical_cut = feature.kind == CYLINDRICAL_THICKEN_CUT_KIND
                    sector = cylindrical and args.get(CYLINDRICAL_SECTOR_THICKEN) is True
                    required = {'base_id', 'thickness', CYLINDRICAL_SECTOR_THICKEN} if sector else {'base_id', 'thickness'}
                    if cylindrical and not cylindrical_cut and set(args) != required:
                        raise ValueError('Symmetric Cylindrical Thicken supports only New Body.' if symmetric_cylinder
                                         else 'Cylindrical Thicken supports only one-sided New Body.')
                    if feature.kind in ('thicken_round_surface', 'thicken_toroidal_surface'):
                        from UI.model.round_surface_thicken import round_thicken_cut_target

                        target = round_thicken_cut_target(args)
                    else:
                        target = (cylindrical_thicken_cut_target(args, sector=sector) if cylindrical_cut
                                  else None if cylindrical else thicken_cut_target(args))
                    base_id = args['base_id']
                    if base_id is not None:
                        if not isinstance(base_id, str) or base_id == feature.id or base_id not in seen:
                            raise ValueError('The Thicken base is missing or comes later in the timeline.')
                        if base_id not in results:
                            blocked[feature.id] = 'The Thicken base is suppressed or blocked.'
                            continue
                    if base_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('The Thicken base no longer matches the active solid at this timeline position.')
                    if cylindrical:
                        tool = cylindrical_thicken(source, number(args['thickness']), symmetric=symmetric_cylinder,
                                                   sector=sector)
                    elif feature.kind in ('thicken_round_surface', 'thicken_toroidal_surface'):
                        from UI.model.round_surface_thicken import round_thicken, round_thicken_feature_source

                        surface = round_thicken_feature_source(source, feature.input_id,
                                                               body_names.get(feature.input_id, ()), args)
                        if feature.kind == 'thicken_toroidal_surface':
                            from UI.model.toroidal_surface_tools import toroidal_thicken
                            tool = toroidal_thicken(surface, number(args['thickness'], 'length'), symmetric=args['symmetric'])
                        else:
                            tool = round_thicken(surface, number(args['thickness']), symmetric=args['symmetric'])
                    else:
                        tool = planar_thicken(source, number(args['thickness']), args['symmetric'])
                    base = results.get(base_id)
                    result = (combine_solid(tool, 'new_body', base) if target is None
                              else cut_thickened_surface(tool, base, body_names.get(base_id, ()), target))
                elif feature.kind == PARAMETER_PIN_KIND:
                    result = build_parameter_pin(feature)
                elif feature.kind in DERIVED_KINDS:
                    result, reviewed_pattern_names, issue = build_derived_solid(
                        feature, features[:index], results, body_names)
                    if issue is not None:
                        blocked[feature.id] = issue
                        continue
                elif feature.kind in (EXTERNAL_KIND, DETACHED_KIND):
                    result, reviewed_pattern_names, issue = build_external_component(
                        feature, features[:index], results, body_names)
                    if issue is not None:
                        blocked[feature.id] = issue
                        continue
                elif feature.kind == COMPONENT_MIRROR_KIND:
                    from UI.model.component_mirror import build_component_mirror
                    from UI.model.entity_mirror import support_dependencies

                    support_ids = support_dependencies(args['support'])
                    if args['support']['kind'] == 'face':
                        if support_ids != {feature.input_id}:
                            raise ValueError('The mirror face must belong to the component mirror input model.')
                    elif not support_ids.issubset(item.id for item in features[:index] if item.kind == 'datum_plane'):
                        raise ValueError('The mirror plane must be an earlier construction plane.')
                    if args['component'] not in {item.id for item in features[:index] if item.kind == 'component_create'}:
                        raise ValueError('The component mirror requires an earlier original component.')
                    result, reviewed_pattern_names, issue = build_component_mirror(
                        replace(feature, parameters=args), features[:index], results, body_names, number)
                    if issue is not None:
                        blocked[feature.id] = issue
                        continue
                elif feature.kind == LINKED_KIND:
                    result, reviewed_pattern_names, issue = build_linked_instance(
                        feature, features[:index], results, body_names)
                    if issue is not None:
                        blocked[feature.id] = issue
                        continue
                elif feature.kind in REMOVE_KINDS:
                    result, reviewed_pattern_names, issue = build_removal(feature, features[:index], results, body_names)
                    if issue is not None:
                        blocked[feature.id] = issue
                        continue
                elif feature.kind == 'delete_body':
                    bodies = list(source.solids()) if hasattr(source, 'solids') else []
                    if set(args) == {'body_id'} and isinstance(args['body_id'], str):
                        matches = [index for index, name in enumerate(body_names.get(feature.input_id, ()))
                                   if name == args['body_id']]
                        if len(matches) != 1:
                            raise ValueError('The body to delete is unavailable or ambiguous.')
                        index = matches[0]
                    elif set(args) == {'reference'}:
                        index = resolve_body_reference(args['reference'], bodies)
                    else:
                        raise ValueError('Invalid body selection for deletion.')
                    del bodies[index]
                    result = cad.Part(bodies) if bodies else None
                elif feature.kind == 'remove_construction_plane':
                    if (feature.input_id is not None or set(args) != {'name', 'visible'}
                            or not isinstance(args['name'], str) or type(args['visible']) is not bool):
                        raise ValueError('Invalid construction plane deletion.')
                    continue
                elif feature.kind == 'base_feature':
                    from UI.model.base_feature import build_base_feature

                    result = build_base_feature(args, source)
                elif feature.kind == 'material_body_identity':
                    from UI.model.material_body_identity import MaterialBodyUnavailable, rebuild_material_body_identity

                    if feature.input_id != FeatureGraph._solid_id(features,results,index):
                        raise ValueError('Review material identity on the active solid state.')
                    try:
                        result,reviewed_pattern_names = rebuild_material_body_identity(
                            feature.id,args,source,body_names.get(feature.input_id,()))
                    except MaterialBodyUnavailable as exc:
                        blocked[feature.id] = str(exc)
                        continue
                elif feature.kind == 'frozen_body':
                    from UI.model.legacy_conversion import decode_body
                    if args.get('imported_project') is True:
                        if set(args) != {'brep', 'imported_project'} or (
                                source is not None and not hasattr(source, 'solids')):
                            raise ValueError('Invalid imported project.')
                        from UI.model.solid_operations import combine_solid
                        result = combine_solid(decode_body(args['brep']), 'new_body', source)
                    else:
                        if source is not None:
                            raise ValueError('Frozen body cannot have an input.')
                        result = decode_body(args['brep'])
                elif feature.kind == 'construction_mirror':
                    from UI.model.entity_mirror import build_construction_mirror, validate_root_mirror_surface
                    if feature.input_id is not None:
                        raise ValueError('A construction mirror cannot have a solid input.')
                    deps = feature_dependencies(feature)
                    if feature.id in deps or deps - seen:
                        raise ValueError('A mirror seed or plane is missing or comes later in the timeline.')
                    if deps - results.keys():
                        blocked[feature.id] = 'A mirror seed or plane is suppressed or blocked.'
                        continue
                    validate_root_mirror_surface(args, features[:index])
                    kinds = {item.id: item.kind for item in features[:index] if item.id in deps}
                    result = build_construction_mirror(args, kinds, results, body_names, number)
                elif (feature.kind in ('datum_plane', 'datum_axis', 'datum_point')
                      and args.get('method') == 'construction_mirror_instance'):
                    from UI.model.entity_mirror import rebuild_mirror_child
                    result = rebuild_mirror_child(feature, args, source)
                    if result is None:
                        blocked[feature.id] = 'The source is no longer selected in the construction mirror.'
                        continue
                elif feature.kind == 'construction_pattern':
                    from UI.model.construction_pattern import plan
                    if feature.input_id is not None:
                        raise ValueError('A construction pattern must not have a solid input.')
                    deps = feature_dependencies(feature)
                    if feature.id in deps or deps - seen:
                        raise ValueError('A construction pattern source is missing or comes later in the timeline.')
                    if deps - results.keys():
                        blocked[feature.id] = 'A construction pattern source is suppressed or blocked.'
                        continue
                    kinds = {item.id: item.kind for item in features[:index] if item.id in deps}
                    result = plan(args, kinds, results, body_names, number, count)
                elif (feature.kind in ('datum_plane', 'datum_axis', 'datum_point')
                      and args.get('method') == 'construction_pattern_instance'):
                    from UI.model.construction_pattern import instance
                    result = instance(feature, args, source)
                    if result is None:
                        blocked[feature.id] = 'This construction instance is suppressed or no longer in the layout.'
                        continue
                elif feature.kind == 'datum_axis' and args.get('method') == 'assembly_context_axis':
                    from UI.model.assembly_context import replay_context_axis
                    result = replay_context_axis(feature)
                elif feature.kind == 'datum_plane' and args.get('method') == 'assembly_context_plane':
                    from UI.model.assembly_context import replay_context_plane
                    result = replay_context_plane(feature)
                elif feature.kind == 'datum_point' and args.get('method') == 'assembly_context_point':
                    from UI.model.assembly_context import replay_context_point
                    result = replay_context_point(feature)
                elif feature.kind in ('datum_plane','datum_axis','datum_point') and args.get('method')=='component_local_datum':
                    from UI.model.component_datum_scope import rebuild_local_datum
                    result=rebuild_local_datum(feature.kind,args,features[:index],results,body_names,number)
                elif feature.kind in ('datum_plane', 'datum_axis', 'datum_point') and 'method' in args:
                    from UI.model.construction_geometry import build_construction
                    references = args.get('references', ())
                    ids = {ref.get('feature_id') or ref.get('reference', {}).get('feature_id') for ref in references}
                    if feature.kind == 'datum_plane' and args.get('method') == 'sketch_plane_on_surface':
                        if not isinstance(feature.input_id, str) or ids != {feature.input_id}:
                            raise ValueError('The sketch plane needs one linked planar surface.')
                    ids.discard(None)
                    if feature.id in ids or ids - seen:
                        raise ValueError('A construction source is missing or comes later in the timeline.')
                    if ids - results.keys():
                        blocked[feature.id] = 'A construction source is suppressed or blocked.'
                        continue
                    result = build_construction(feature.kind, args, results, body_names, number)
                elif feature.kind == 'datum_plane':
                    from UI.model.lost_sketch_face_support import (PRESERVED_LOST_FACE_SUPPORT, LOST_FACE_SUPPORT_MESSAGE,
                        is_reviewable_planar_support_reference, recoverable_face_support_loss)
                    prior = previous.feature_step(feature.id) if previous is not None else None
                    if PRESERVED_LOST_FACE_SUPPORT in args and (args[PRESERVED_LOST_FACE_SUPPORT] is not True
                            or not is_reviewable_planar_support_reference(args.get('face'),feature.input_id)):
                        raise ValueError('Invalid preserved lost sketch support reference.')
                    origin = tuple(number(x) for x in args.get('origin', (0, 0, 0)))
                    normal = tuple(number(x) for x in args.get('normal', (0, 0, 1)))
                    if 'face' in args:
                        if source is None or not feature.input_id or args['face'].get('kind') != 'face':
                            raise ValueError('Face-supported plane requires a solid face reference.')
                        from UI.model.geometry_references import GeometryReferenceUnavailable
                        try:
                            index = resolve_reference(args['face'], source, feature.input_id, body_names=body_names.get(feature.input_id))
                        except GeometryReferenceUnavailable:
                            if not recoverable_face_support_loss(feature, features[index+1:], previous, args['face']):
                                raise
                            feature.parameters[PRESERVED_LOST_FACE_SUPPORT] = True
                            blocked[feature.id] = LOST_FACE_SUPPORT_MESSAGE
                            continue
                        # A new marker is authorized only by the actual unavailable
                        # native reference above. Redo may replay that loss from an
                        # unmarked prior graph; a live resolved face cannot claim it.
                        if (PRESERVED_LOST_FACE_SUPPORT in args and previous is not None
                                and (prior is None or prior.parameters.get(PRESERVED_LOST_FACE_SUPPORT) is not True)):
                            raise ValueError('Invalid preserved lost sketch support reference.')
                        face = list(source.faces())[index]
                        if face.geom_type != cad.GeomType.PLANE: raise ValueError('Sketch support must remain planar.')
                        origin, normal = tuple(face.center()), tuple(face.normal_at())
                    x_dir = tuple(number(x) for x in args['x_dir']) if 'x_dir' in args else None
                    result = cad.Plane(origin=origin, x_dir=x_dir, z_dir=normal)
                elif feature.kind == 'rectangle_sketch':
                    if not isinstance(source, cad.Plane):
                        raise ValueError('Rectangle sketch requires a datum plane.')
                    width, height = number(args['width']), number(args['height'])
                    if width <= 0 or height <= 0:
                        raise ValueError('Sketch dimensions must be positive.')
                    result = cad.Face.make_rect(width, height, source)
                elif feature.kind == 'spatial_sketch' and args.get('method') == 'assembly_context_circle':
                    from UI.model.assembly_context import replay_context_circle
                    result = replay_context_circle(feature)
                elif feature.kind == 'spatial_sketch' and args.get('method') == 'assembly_context_arc':
                    from UI.model.assembly_context import replay_context_arc
                    result = replay_context_arc(feature)
                elif feature.kind == 'spatial_sketch' and args.get('method') == 'assembly_context_segment':
                    from UI.model.assembly_context import replay_context_segment
                    result = replay_context_segment(feature)
                elif feature.kind == 'spatial_sketch':
                    from UI.model.spatial_sketch import build_spatial_sketch
                    ids = {ref['feature_id'] for ref in geometry_references(args)}
                    if feature.id in ids or ids - seen:
                        raise ValueError('A 3D sketch point references unavailable geometry or a later feature.')
                    if ids - results.keys():
                        blocked[feature.id] = 'A 3D sketch point source is suppressed or blocked.'
                        continue
                    result = build_spatial_sketch(args, number, results, body_names)
                elif feature.kind == DERIVE_SKETCH_KIND:
                    result = build_derive_sketch(feature)
                elif feature.kind == 'planar_sketch':
                    if not isinstance(source, cad.Plane):
                        raise ValueError('Sketch requires a datum plane.')
                    from UI.model.component_sketch_scope import check_sketch_owner, read_sketch_scope
                    if scope := read_sketch_scope(args):
                        if scope[0] in seen and scope[0] not in results:
                            blocked[feature.id] = 'The owning component of this sketch is suppressed or blocked.'
                            continue
                        check_sketch_owner(args, features[:index], results)
                    from UI.model.project_to_surface import (
                        EXACT_SPLINE_CURTAIN_MODES, RATIONAL_REPLAY_VECTOR_MODES, SECTION_GROUP_MODES,
                        SurfaceProjectionReferenceLost, rebuild_surface_projection,
                        surface_projection_target_id,
                    )
                    from UI.model.sketch_round_point_recipe import ROUND_POINT_MODES
                    from UI.model.sketch_rational_ray_recipes import RATIONAL_SURFACE_RAY_MODES
                    from UI.model.sketch_planar_point_projection import DATUM_POINT_KIND, PLANAR_POINT_MODES, PLANAR_POINT_VECTOR_MODES
                    from UI.model.sketch_round_vertex_projection import VERTEX_CLOSEST_MODES

                    links = validate_sketch_links(args.get('links', []))
                    dependencies = {link['source_id'] for link in links}
                    dependencies.update(surface_projection_target_id(link) for link in links
                                        if link['operation'] == 'project_surface')
                    from UI.model.sketch_projection_direction import (
                        PROJECTION_DIRECTION_REFERENCE, projection_direction_dependency, resolve_projection_direction,
                    )

                    dependencies.update(axis for link in links if (axis := projection_direction_dependency(link)))
                    from UI.model.sketch_component_origin import KIND as ORIGIN_KIND, ORIGIN_FRAME_MODELS, origin_dependency_ids
                    dependencies.update(dep for link in links if link['kind'] == ORIGIN_KIND
                                        for dep in origin_dependency_ids(link))
                    if feature.id in dependencies or (dependencies & all_ids) - seen:
                        raise ValueError('A sketch link points to a later feature or creates a cycle.')
                    inactive = {link['source_id'] for link in links
                                if link['source_id'] in blocked and 'fallback' not in link}
                    inactive.update(source for link in links if link['kind'] == ORIGIN_KIND
                                    and link.get('pose_model') in ORIGIN_FRAME_MODELS
                                    for source in {link['source_id'], *origin_dependency_ids(link)} if source in blocked)
                    if inactive:
                        blocked[feature.id] = f'Linked source {min(inactive)} is suppressed or blocked.'
                        continue
                    linked = []
                    origins = {}
                    blend_projection_names = {support['edge'] for entity in args.get('entities', ())
                                              if isinstance(entity, dict) and entity.get('type') == 'curve_blend'
                                              for support in entity.get('supports', ()) if isinstance(support, dict)
                                              and support.get('kind') == 'projected' and isinstance(support.get('edge'), str)}
                    for link in links:
                        source_id = link['source_id']
                        if link['operation'] == 'project_surface':
                            target_id = surface_projection_target_id(link)
                            try:
                                if (link['kind'] == DATUM_POINT_KIND
                                        and feature_kinds.get(source_id) != 'datum_point'):
                                    raise SurfaceProjectionReferenceLost('The selected construction point is no longer available.')
                                geometry = rebuild_surface_projection(
                                    link, results.get(source_id), results.get(target_id), body_names.get(target_id),
                                    source_names=body_names.get(source_id), direction_results=results, direction_body_names=body_names)
                            except SurfaceProjectionReferenceLost as exc:
                                if 'fallback' not in link:
                                    raise
                                geometry = restore_sketch_geometry(link['fallback'], source, link['id'])
                                from UI.model.sketch_tilted_ellipse_cone import TILTED_CONE_CORNER_POINT_MODES
                                from UI.model.sketch_generic_trimmed_closest import GENERIC_NUMERICAL_POINT_MODES

                                point_mode = link['direction_mode'] in (*GENERIC_NUMERICAL_POINT_MODES,*TILTED_CONE_CORNER_POINT_MODES, *PLANAR_POINT_MODES, *ROUND_POINT_MODES,
                                                                          *VERTEX_CLOSEST_MODES, *PLANAR_POINT_VECTOR_MODES,
                                                                          *RATIONAL_SURFACE_RAY_MODES)
                                valid_cache = (not geometry.edges and len(geometry.points) == 1 if point_mode
                                               else bool(geometry.edges) and not geometry.points)
                                if not geometry.spatial or not valid_cache:
                                    raise ValueError('Invalid saved surface projection geometry.') from exc
                                if link['direction_mode'] in SECTION_GROUP_MODES:
                                    from UI.model.sketch_intersection_groups import verify_cached_section
                                    verify_cached_section(link, geometry)
                                from UI.model.tracked_convex_interior_section import INTERIOR_REFERENCE_MODES
                                if link['direction_mode'] in INTERIOR_REFERENCE_MODES:
                                    geometry=replace(geometry,interior_reference_section=True)
                                from UI.model.sketch_generic_trimmed_closest import (
                                    GENERIC_APPROXIMATE_CURVE_CLOSEST, verify_generic_approximate_cache,
                                )
                                if link['direction_mode'] == GENERIC_APPROXIMATE_CURVE_CLOSEST:
                                    verify_generic_approximate_cache(link,geometry)
                                from UI.model.sketch_planar_spline_boundary_path import PLANAR_SPLINE_BOUNDARY_WITNESS
                                if PLANAR_SPLINE_BOUNDARY_WITNESS in link:
                                    if (len(geometry.edges)!=1 or geometry.edges[0][0]!=f"{link['id']}:curve"
                                            or geometry.edges[0][1].geom_type!=cad.GeomType.BEZIER
                                            or geometry.edges[0][1].is_closed):
                                        raise ValueError('Invalid saved planar spline boundary geometry.') from exc
                                    # Mark the exact unavailable reference, but keep it
                                    # non-live: it can never become an eligible Pipe path.
                                    geometry=replace(geometry,planar_spline_boundary=True)
                                if link['direction_mode'] in RATIONAL_REPLAY_VECTOR_MODES:
                                    if (len(geometry.edges) != 1 or geometry.edges[0][0] != f"{link['id']}:section"
                                            or geometry.edges[0][1].geom_type not in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE)):
                                        raise ValueError('Invalid saved directed spline projection geometry.') from exc
                                if link['direction_mode'] in EXACT_SPLINE_CURTAIN_MODES:
                                    if (len(geometry.edges) != 1 or geometry.edges[0][0] != f"{link['id']}:section"
                                            or geometry.edges[0][1].geom_type not in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE)):
                                        raise ValueError('Invalid saved exact spline section geometry.') from exc
                                # Keep the last model-space curves visibly unresolved. Do not
                                # hide invalid new geometry (e.g. projection outside a trim).
                                link_issues.setdefault(feature.id, {})[link['id']] = str(exc)
                            else:
                                link['fallback'] = freeze_sketch_geometry(geometry, source)
                                if reference := link.get(PROJECTION_DIRECTION_REFERENCE):
                                    # Retain the last vector that actually produced a valid projection.
                                    link['vector'] = list(resolve_projection_direction(reference, results, body_names))
                            linked.append(geometry)
                            continue
                        if link['kind'] == 'component_origin':
                            from UI.model.sketch_component_origin import (
                                OriginPlacementReview, cached_origin_point, rebuild_origin_link,
                            )
                            try:
                                geometry = rebuild_origin_link(link, features[:index], results, source,
                                                               body_names=body_names,
                                                               target_occurrence=scope[1] if scope else None)
                            except OriginPlacementReview as exc:
                                geometry = cached_origin_point(link, source)
                                link_issues.setdefault(feature.id, {})[link['id']] = str(exc)
                                live = False
                            else:
                                link['fallback'] = freeze_sketch_geometry(geometry, source)
                                live = True
                            point, = geometry.points
                            origins[link['id']] = point, live
                            linked.append(geometry)
                            continue
                        if link['kind'] == 'sketch_curve' and (prefixes := getattr(
                                results.get(source_id), 'suppressed_pattern_instances', ())):
                            from UI.model.sketch_pattern import suppressed_pattern_edge
                            if suppressed_pattern_edge(link.get('curve'), prefixes):
                                raise ValueError('A projection depends on a suppressed sketch pattern instance.')
                        try:
                            if source_id not in results:
                                raise ValueError('The source is missing or suppressed.')
                            geometry = rebuild_sketch_link(link, results[source_id], body_names.get(source_id), source)
                            expected_ends = {name for name in blend_projection_names if name.startswith(link['id'] + ':')}
                            if expected_ends - {name for name, _ in geometry.endpoint_anchors}:
                                raise ValueError('The Blend projection lost its identifiable endpoints.')
                        except (ValueError, RuntimeError) as exc:
                            if 'fallback' not in link:
                                raise
                            geometry = restore_sketch_geometry(link['fallback'], source, link['id'])
                            link_issues.setdefault(feature.id, {})[link['id']] = str(exc)
                        else:
                            link['fallback'] = freeze_sketch_geometry(geometry, source)
                        linked.append(geometry)
                    detached = args.get('detached_links', [])
                    if not isinstance(detached, list) or len(detached) > 1000:
                        raise ValueError('Invalid detached sketch geometry.')
                    detached_ids = {link['id'] for link in links}
                    independent = []
                    for item in detached:
                        if (not isinstance(item, dict) or not isinstance(item.get('id'), str)
                                or not item['id'] or item['id'] in detached_ids):
                            raise ValueError('Invalid or duplicate detached sketch geometry.')
                        detached_ids.add(item['id'])
                        restored=restore_sketch_geometry(item.get('geometry'),source,item['id'])
                        from UI.model.sketch_generic_trimmed_closest import (
                            GENERIC_APPROXIMATE_REFERENCE_ONLY, is_generic_approximate_curve_name,
                        )
                        if any(is_generic_approximate_curve_name(name) for name,_ in restored.edges):
                            raise ValueError(GENERIC_APPROXIMATE_REFERENCE_ONLY)
                        independent.append(restored)
                    result = build_sketch(source, args.get('entities'), number, args.get('points'), args.get('constraints'),
                                          linked, independent, offsets=args.get('offsets'), corners=args.get('corners'),
                                          mirrors=args.get('mirrors'), patterns=args.get('patterns'),
                                          text_parameters=text_parameters, origins=origins)
                    if 'inline_spatial_curves' in args:
                        from UI.model.inline_spatial_geometry import with_inline_spatial_geometry
                        result = with_inline_spatial_geometry(result, args['inline_spatial_curves'], variables=quantities)
                elif feature.kind == 'loft':
                    from UI.model.component_loft_scope import COMPONENT_LOFT_TARGET,validate_component_loft,reviewed_loft_index,apply_owned_loft
                    from UI.model.closed_rotating_ellipse_loft import ROTATING_ELLIPSE_RING
                    from UI.model.rectangular_loft_direction import RECTANGLE_DIRECTION
                    from UI.model.polygon_direction_loft import validate_polygon_direction
                    from UI.model.polygon_loft_wall_support import polygon_wall_records, resolve_polygon_wall_bodies
                    from UI.model.axial_point_loft import AXIAL_POINT_TIPS
                    from UI.model.polygon_point_loft import POLYGON_POINT_TIPS
                    from UI.model.elliptical_direction_loft import ELLIPTICAL_DIRECTION
                    from UI.model.elliptical_direction_bore import ELLIPTICAL_DIRECTION_BORE
                    from UI.model.variable_axial_point_loft import VARIABLE_AXIAL_TIPS, OFFSET_AXIAL_CENTERS, ROTATED_AXIAL_SECTIONS
                    from UI.model.closed_rectangular_loft import RECTANGULAR_RING
                    from UI.model.loft_end_conditions import loft_direction_options, resolve_loft_support
                    from UI.model.loft_rims import resolve_hole_matches, section_rims
                    from UI.model.loft_point_tips import loft_tip_dependencies, resolve_loft_tips
                    from UI.model.loft_guide_chains import build_loft_guide_chains, loft_guide_chain_specs
                    from UI.model.loft_model_guides import MODEL_GUIDES, build_model_guides, model_guide_dependencies
                    from UI.model.sketch_loft import build_sketch_loft
                    from UI.model.sketch_sweep import sweep_chain, sweep_curves
                    tip_args = args.get('loft_point_tips', {})
                    tip_ids = loft_tip_dependencies(tip_args)
                    wall_records = polygon_wall_records(args)
                    sections = args.get('sections')
                    if not isinstance(sections, list) or not (1 if tip_args else 2) <= len(sections) <= 100:
                        raise ValueError('Select closed sketch profiles or planar faces (at least one with a Loft point end).')
                    from UI.model.loft_section_sources import (
                        loft_section_source, resolve_loft_section, loft_native_rims, native_loft_bores_used,
                    )

                    dependencies = ({loft_section_source(section) for section in sections} | tip_ids
                                    | {row['source_id'] for row in wall_records.values()})
                    elliptical = elliptical_polygon_options(args)
                    native_bores = native_loft_bores_used(args)
                    ellipse_plane = None
                    if elliptical is not None:
                        ellipse_plane = elliptical['plane']
                        if not any(item.id == ellipse_plane and item.kind == 'datum_plane'
                                   for item in features[:index]):
                            raise ValueError('Choose an earlier construction plane for the elliptical Loft.')
                        dependencies.add(ellipse_plane)
                    scoped=validate_component_loft(args) if COMPONENT_LOFT_TARGET in args else None
                    if scoped is not None:
                        if wall_records:
                            raise ValueError('Use polygon wall supports in the Root modeling context.')
                        dependencies.add(scoped['component'])
                    guide_refs = args.get('guides', [])
                    if (not isinstance(guide_refs, list) or len(guide_refs) > 100
                            or any(not isinstance(ref, list) or len(ref) != 2
                                   or not all(isinstance(value, str) and value for value in ref) for ref in guide_refs)):
                        raise ValueError('Invalid Loft guide references.')
                    guide_keys = list(map(tuple, guide_refs))
                    if len(set(guide_keys)) != len(guide_keys):
                        raise ValueError('A Loft guide was selected more than once.')
                    guide_chains = args.get('loft_guide_chains', [])
                    chain_keys = loft_guide_chain_specs(guide_chains)
                    if set(guide_keys).intersection(chain_keys):
                        raise ValueError('A Loft guide segment is selected both alone and in a chain.')
                    guide_mode = args.get('guide_mode', 'rails')
                    if guide_mode == 'centerline' and guide_chains:
                        raise ValueError('Use tangent guide groups with Rails, not Centerline.')
                    if guide_mode not in ('rails', 'centerline'):
                        raise ValueError('Select a Loft guide mode.')
                    model_groups = args.get(MODEL_GUIDES)
                    if MODEL_GUIDES in args:
                        dependencies.update(model_guide_dependencies(model_groups))
                        if guide_mode == 'centerline' and (guide_refs or len(model_groups) != 1):
                            raise ValueError('Choose one model centerline or a sketch centerline, not both.')
                    dependencies.update(sketch_id for sketch_id, _ in [*guide_keys, *chain_keys])
                    end_refs = args.get('ends', {})
                    rim_refs = args.get('rim_ends', {})
                    sides = {'start', 'end'}
                    if (not isinstance(end_refs, dict) or set(end_refs) - sides
                            or not isinstance(rim_refs, dict) or set(rim_refs) - sides
                            or (end_refs and rim_refs)
                            or any(not isinstance(rims, dict) or any(not isinstance(key, str) or not key
                                                                     for key in rims)
                                   for rims in rim_refs.values())):
                        raise ValueError('Invalid Loft end conditions.')
                    conditions = [*end_refs.values(),
                                  *(condition for rims in rim_refs.values() for condition in rims.values())]
                    for condition in conditions:
                        if not isinstance(condition, dict) or condition.get('mode') not in ('tangent', 'curvature'):
                            raise ValueError('Invalid Loft end condition.')
                        reference = condition.get('face')
                        if (not isinstance(reference, dict) or reference.get('kind') != 'face'
                                or not isinstance(reference.get('feature_id'), str)):
                            raise ValueError('Select a support face for each Loft end condition.')
                        dependencies.add(reference['feature_id'])
                    if args.get('base_id'):
                        dependencies.add(args['base_id'])
                    if feature.id in dependencies or dependencies - seen:
                        raise ValueError('Loft dependency is missing or occurs later in the timeline.')
                    if dependencies - results.keys():
                        blocked[feature.id] = 'A loft dependency is suppressed or blocked.'
                        continue
                    ellipse_chart = None if elliptical is None else EllipticalRingChart.from_radii(
                        results[ellipse_plane], number(elliptical['x_radius'], 'length'),
                        number(elliptical['y_radius'], 'length'))
                    profiles = []
                    section_sketches = []
                    selected = set()
                    for selection in sections:
                        source_id = loft_section_source(selection)
                        section_index, profile, sketch = resolve_loft_section(selection, results[source_id],
                                                                      body_names.get(source_id))
                        identity = (source_id, section_index)
                        if identity in selected:
                            raise ValueError('A Loft section was selected more than once.')
                        selected.add(identity)
                        profiles.append(profile)
                        section_sketches.append(sketch)
                    available = dict(sweep_curves({sketch_id: results[sketch_id] for sketch_id, _ in guide_keys}))
                    if any(key not in available for key in guide_keys):
                        raise ValueError('A Loft guide curve is missing or ambiguous.')
                    def resolve_condition(profile, condition):
                        reference = condition['face']
                        support_id = reference['feature_id']
                        support = results[support_id]
                        if not hasattr(support, 'solids') or not support.solids():
                            raise ValueError('A Loft support must reference a solid face.')
                        face = resolve_loft_support(profile, reference, support,
                                                    support_id, body_names.get(support_id))
                        return condition['mode'], face

                    matched = None
                    if 'loft_corner_refs' in args:
                        from UI.model.loft_corner_mapping import resolve_corner

                        refs = args['loft_corner_refs']
                        if not isinstance(refs, list) or len(refs) != len(sections):
                            raise ValueError('Match one saved corner per Loft section.')
                        matched = []
                        for selection, profile, ref in zip(sections, profiles, refs, strict=True):
                            identity = loft_section_source(selection)
                            matched.append(resolve_corner(
                                ref, identity, results[identity], profile, body_names.get(identity),
                                outer_only=elliptical is not None and elliptical.get('moving_bores') is True))

                    rim_cache = {}

                    def rims_at(level):
                        if level not in rim_cache:
                            sketch = section_sketches[level]
                            if sketch is not None:
                                rims = section_rims(sketch, profiles[level])
                            else:
                                selection = sections[level]
                                identity = loft_section_source(selection)
                                rims = loft_native_rims(
                                    profiles[level], selection=selection, shape=results[identity],
                                    names=body_names.get(identity), allow_named_bores=native_bores,
                                    allow_conics=args.get('closed', False) is False,
                                )
                            rim_cache[level] = {key: (index, face) for index, (key, face) in enumerate(rims)
                                                if key is not None}
                        return rim_cache[level]

                    hole_refs = args.get('hole_matches', [])
                    closed_bore_map = elliptical_bore_map = None
                    if elliptical is not None and elliptical.get('moving_bores'):
                        elliptical_bore_map = resolve_closed_bore_names(hole_refs, profiles, rims_at, allow_single=True)
                        hole_matches = {}
                    elif closed_polygon_multi_bore_used(args):
                        closed_bore_map = resolve_closed_bore_names(hole_refs, profiles, rims_at)
                        hole_matches = {}
                    else:
                        hole_matches = resolve_hole_matches(hole_refs, len(profiles), rims_at)
                    end_levels = {'start': 0, 'end': len(profiles) - 1}
                    ends = {side: resolve_condition(profiles[end_levels[side]], condition)
                            for side, condition in end_refs.items()}
                    rim_ends = {}
                    for side, refs in rim_refs.items():
                        if not refs:
                            continue
                        level = end_levels[side]
                        rims = rims_at(level)
                        if refs.keys() - rims.keys():
                            name = 'first' if side == 'start' else 'last'
                            raise ValueError(f'A supported contour of the {name} Loft section is missing or ambiguous.')
                        rim_ends[side] = {rims[key][0]: resolve_condition(rims[key][1], condition)
                                          for key, condition in refs.items()}
                    model_guides = build_model_guides(model_groups, results, body_names) if model_groups else []
                    native_centerline = bool(model_guides) and guide_mode == 'centerline'
                    if native_centerline:
                        from UI.model.loft_centerline import validate_model_centerline

                        centerline = [validate_model_centerline(profiles, model_guides[0])]
                    else:
                        centerline = sweep_chain(guide_refs, results) if guide_refs and guide_mode == 'centerline' else ()
                    takeoff, tangency_weights = loft_direction_options(
                        args.get('loft_takeoff', {}), args.get('loft_tangency_weights', {}), number)
                    from UI.model.sweep_scope import sweep_scope_indices

                    base_id = args.get('base_id')
                    base, names = results.get(base_id), body_names.get(base_id, ())
                    operation = args.get('operation', 'new_body')
                    indices = (sweep_scope_indices(args['loft_body_scope'], operation, base, names, label='Loft')
                               if 'loft_body_scope' in args else None)
                    owned_index=None
                    if scoped is not None:
                        if base_id!=FeatureGraph._solid_id(features,results,index):
                            raise ValueError('The reviewed component Loft must follow the active solid state.')
                        owned_index=reviewed_loft_index(features[:index],results,args,base,names,
                                                       [item[0] for item in (*guide_keys,*chain_keys)])
                    groups = build_loft_guide_chains(guide_chains, results) if guide_chains else []
                    result = build_sketch_loft(profiles, None if owned_index is not None else base,
                        guides=[] if centerline else [*(available[key] for key in guide_keys), *groups, *model_guides],
                        ends=ends, ordered_centerline=native_centerline,
                        rim_ends=rim_ends, hole_matches=hole_matches, centerline=centerline,
                        operation='new_body' if owned_index is not None else operation, closed=args.get('closed', False), closed_rectangle=args.get(RECTANGULAR_RING, False),
                        closed_rotating_ellipse=args.get(ROTATING_ELLIPSE_RING, False),
                        closed_polygon=closed_polygon_ring_used(args),
                        closed_polygon_bore=closed_polygon_bore_used(args),
                        closed_polygon_corners=closed_polygon_corners_used(args),
                        closed_polygon_resample=closed_polygon_resample_used(args),
                        closed_polygon_bore_map=closed_bore_map,
                        elliptical_polygon_ring=ellipse_chart,
                        elliptical_correspondence=None if elliptical is None else elliptical.get('correspondence'),
                        elliptical_bore_map=elliptical_bore_map,
                        tangent_edges=args.get('loft_tangent_edges'), point_tips=resolve_loft_tips(tip_args, results, number),
                        axial_point_tangent=args.get(AXIAL_POINT_TIPS, False),
                        variable_axial_tangent=args.get(VARIABLE_AXIAL_TIPS, False),
                        offset_axial_centers=args.get(OFFSET_AXIAL_CENTERS, False),
                        rotated_axial_sections=args.get(ROTATED_AXIAL_SECTIONS, False),
                        polygon_point_tangent=args.get(POLYGON_POINT_TIPS, False),
                        elliptical_direction=args.get(ELLIPTICAL_DIRECTION, False),
                        elliptical_direction_bore=args.get(ELLIPTICAL_DIRECTION_BORE, False),
                        rectangle_direction=args.get(RECTANGLE_DIRECTION, False),
                        polygon_direction=validate_polygon_direction(args),
                        polygon_walls=resolve_polygon_wall_bodies(wall_records, results, body_names, number),
                        takeoff=takeoff, tangency_weights=tangency_weights, scope_indices=indices, matched_corners=matched)
                    if owned_index is not None:
                        result=apply_owned_loft(base,result,owned_index,operation)
                    if indices is not None or owned_index is not None:
                        reviewed_touched[feature.id] = tuple(names[index] for index in result.touched)
                        extrusion_origins = result.source_indices
                        result = result.shape
                elif feature.kind == 'coil':
                    from UI.model.coil import apply_coil, build_coil, coil_parameters
                    from UI.model.component_coil_scope import COMPONENT_COIL_TARGET,validate_component_coil,reviewed_coil_index,apply_owned_coil

                    if args.get('base_id') != feature.input_id or feature.input_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('The Coil must use the active body state at this Timeline position.')
                    axis_ref = args.get('coil_axis')
                    axis_id = axis_ref.get('feature_id') if isinstance(axis_ref, dict) else None
                    if axis_id is not None:
                        if not isinstance(axis_id, str) or axis_id == feature.id or axis_id not in seen:
                            raise ValueError('The Coil axis is missing or comes later in the timeline.')
                        if axis_id not in results:
                            blocked[feature.id] = f'Coil axis {axis_id} is suppressed or blocked.'
                            continue
                    names = body_names.get(feature.input_id, ())
                    op = args.get('operation', 'new_body')
                    if COMPONENT_COIL_TARGET in args:
                        scope=validate_component_coil(args)
                        if scope['component'] not in seen:
                            raise ValueError('The reviewed Coil owner is missing or later in the timeline.')
                        if scope['component'] not in results:
                            blocked[feature.id]='The reviewed Coil owner is suppressed or blocked.'
                            continue
                        owned=reviewed_coil_index(features[:index],results,args,source,names)
                        tool=build_coil(*coil_parameters(args,results,number,body_names=body_names))
                        scoped=apply_owned_coil(source,tool,owned,op)
                        reviewed_touched[feature.id]=tuple(names[i] for i in scoped.touched)
                        result,extrusion_origins=scoped.shape,scoped.source_indices
                    else:
                        tool=build_coil(*coil_parameters(args,results,number,body_names=body_names))
                        result,touched,extrusion_origins=apply_coil(tool,op,source,names,args.get('coil_targets'))
                        if touched:
                            reviewed_touched[feature.id]=tuple(names[i] for i in touched)
                            if set(reviewed_touched[feature.id])!=set(args['coil_targets']):
                                raise ValueError('The Coil no longer touches all reviewed bodies.')
                elif feature.kind == 'pipe':
                    from UI.model.sketch_pipe import pipe_input_id, rebuild_pipe,pipe_tool
                    from UI.model.component_pipe_scope import COMPONENT_PIPE_TARGET,validate_component_pipe,reviewed_pipe_index,apply_owned_pipe

                    path_id = pipe_input_id(args)
                    if path_id != feature.input_id or ('path' in args and not isinstance(source, ParametricSketch)):
                        raise ValueError('Pipe requires its saved sketch or solid path source.')
                    base_id = args.get('base_id')
                    if base_id is not None:
                        if not isinstance(base_id, str) or base_id == feature.id or base_id not in seen:
                            raise ValueError('The Pipe base is missing or occurs later in the timeline.')
                        if base_id not in results:
                            blocked[feature.id] = 'The Pipe base is suppressed or blocked.'
                            continue
                        if not hasattr(results[base_id], 'solids'):
                            raise ValueError('The Pipe base has no solid bodies.')
                    if COMPONENT_PIPE_TARGET in args:
                        record=validate_component_pipe(args)
                        if record['component'] not in seen or base_id!=FeatureGraph._solid_id(features,results,index):
                            raise ValueError('The reviewed component Pipe must follow the active solid state.')
                        if record['component'] not in results:
                            blocked[feature.id]='The reviewed Pipe owner is suppressed or blocked.'
                            continue
                        base,names=results[base_id],body_names[base_id]
                        owned=reviewed_pipe_index(features[:index],results,args,base,names,path_id)
                        tool=pipe_tool(args,results,number,body_names)
                        scoped=apply_owned_pipe(base,tool,owned,args['operation'])
                        reviewed_touched[feature.id]=tuple(names[i] for i in scoped.touched)
                        result,extrusion_origins=scoped.shape,scoped.source_indices
                    else:
                        result, extrusion_origins = rebuild_pipe(
                            args, results, results.get(base_id), body_names.get(base_id), number, body_names)
                elif feature.kind == 'linear_solid_sweep':
                    from UI.model.solid_sweep_linear import build_linear_solid_sweep, linear_solid_sweep_source

                    if feature.input_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('Solid Sweep must use the active body state at this Timeline position.')
                    path_id = linear_solid_sweep_source(args)
                    if path_id == feature.id or path_id not in seen:
                        raise ValueError('The Solid Sweep path must occur earlier in the Timeline.')
                    if path_id not in results:
                        blocked[feature.id] = 'The Solid Sweep path is suppressed or blocked.'
                        continue
                    result = build_linear_solid_sweep(source, feature.input_id, results, body_names, args, number)
                elif feature.kind == 'sweep':
                    from UI.model.component_sweep_scope import COMPONENT_SWEEP_SCOPE,validate_component_sweep,reviewed_sweep_index,apply_owned_sweep
                    from UI.model.parallel_sweep_native import EXACT_PARALLEL_SWEEP, EXACT_PARALLEL_TAPER
                    from UI.model.parallel_polygon_taper import POLYGON_PARALLEL_TAPER
                    from UI.model.sketch_sweep import MAX_MODEL_SWEEP_EDGES, RAIL_PREFIX, SOLID_PATH_CHAIN, build_sketch_sweep, sweep_model_path
                    from UI.model.sweep_model_rail import (
                        CIRCULAR_RAIL, MODEL_GUIDE_RAIL, rebuild_model_guide, validate_model_guide,
                        validate_closed_circular_rail,
                    )
                    from UI.model.sweep_guide_certificate import CERTIFIED_GUIDE_SURFACE, exact_guide_ref
                    from UI.model.sweep_curved_rail import CURVED_RAIL_SCALE, validate_spatial_rail_rotation
                    from UI.model.sweep_planar_normal_rail import validate_planar_normal_rail
                    from UI.model.sweep_interior_guide import INTERIOR_GUIDE
                    from UI.model.sweep_round_guide_path import round_guide_path_used
                    from UI.model.sweep_surface_guide import validate_independent_guide, resolve_independent_guide
                    from UI.model.sweep_surface_isopath import validate_iso_guide_path, guide_path_for_section

                    face_profile = args.get('face_profile')
                    if face_profile is not None:
                        if (not isinstance(face_profile, dict) or face_profile.get('kind') != 'face'
                                or face_profile.get('feature_id') != feature.input_id
                                or not hasattr(source, 'faces')):
                            raise ValueError('Select a stable planar model face for the Sweep section.')
                    elif not isinstance(source, ParametricSketch):
                        raise ValueError('Sweep requires a planar sketch profile.')
                    path = args.get('path', [])
                    solid_path = args.get('solid_path')
                    chain = SOLID_PATH_CHAIN in args
                    if chain and (args[SOLID_PATH_CHAIN] is not True or solid_path is None):
                        raise ValueError('Native Sweep model chain requires saved edges.')
                    if not isinstance(path, list) or any(not isinstance(ref, list) or len(ref) != 2
                            or not isinstance(ref[0], str) for ref in path):
                        raise ValueError('Select a chain of sketch segments.')
                    dependencies = {ref[0] for ref in path}
                    owned=validate_component_sweep(args) if COMPONENT_SWEEP_SCOPE in args else None
                    if owned is not None:
                        dependencies.add(owned['component'])
                    if solid_path is not None:
                        if (path or not isinstance(solid_path, list)
                                or not (3 <= len(solid_path) <= MAX_MODEL_SWEEP_EDGES + 1 if chain else len(solid_path) == 2)
                                or any(not isinstance(ref, dict) or not isinstance(ref.get('feature_id'), str)
                                       for ref in solid_path)):
                            raise ValueError('Select stable model edges and one saved start vertex for Sweep.')
                        dependencies.update(ref['feature_id'] for ref in solid_path)
                    guide = args.get('guide', [])
                    if not isinstance(guide, list) or any(not isinstance(ref, list) or len(ref) != 2 or
                            not all(isinstance(item, str) for item in ref) for ref in guide):
                        raise ValueError('Invalid sweep guide references.')
                    dependencies.update(ref[0] for ref in guide)
                    native_guide = args.get(MODEL_GUIDE_RAIL)
                    if MODEL_GUIDE_RAIL in args:
                        validate_model_guide(native_guide)
                        dependencies.update(ref['feature_id'] for ref in native_guide)
                        if guide:
                            raise ValueError('Choose one sketch guide or one native model guide.')
                    if CIRCULAR_RAIL in args and args[CIRCULAR_RAIL] is not True:
                        raise ValueError('Invalid synchronized circular guide mode.')
                    if CURVED_RAIL_SCALE in args and args[CURVED_RAIL_SCALE] is not True:
                        raise ValueError('Invalid exact curved rail mode.')
                    spatial_rotation = validate_spatial_rail_rotation(args)
                    normal_rail = validate_planar_normal_rail(args)
                    closed_rail = validate_closed_circular_rail(args)
                    support_selection = args.get('guide_surface')
                    exact_round_path = round_guide_path_used(args)
                    if INTERIOR_GUIDE in args and (args[INTERIOR_GUIDE] is not True or args.get(CERTIFIED_GUIDE_SURFACE) is not True):
                        raise ValueError('Invalid exact interior guide setting.')
                    if CERTIFIED_GUIDE_SURFACE in args:
                        if args[CERTIFIED_GUIDE_SURFACE] is not True:
                            raise ValueError('Invalid exact guide trim setting.')
                        exact_guide_ref(support_selection)
                    support_id = None
                    independent = validate_independent_guide(args)
                    iso_guide_path = validate_iso_guide_path(args)
                    if independent is not None:
                        support_id = independent['feature_id']
                        dependencies.add(support_id)
                    elif support_selection is not None:
                        if not isinstance(support_selection, dict) or support_selection.get('kind') != 'face':
                            raise ValueError('Choose a face as the sweep guide surface.')
                        support_id = support_selection.get('reference', {}).get('feature_id')
                        if not isinstance(support_id, str):
                            raise ValueError('The sweep guide surface has no source body.')
                        dependencies.add(support_id)
                    if args.get('base_id'):
                        dependencies.add(args['base_id'])
                    if feature.id in dependencies or dependencies - seen:
                        raise ValueError('Sweep dependency is missing or occurs later in the timeline.')
                    if dependencies - results.keys():
                        blocked[feature.id] = 'A sweep dependency is suppressed or blocked.'
                        continue
                    if face_profile is not None:
                        profile = source.faces()[resolve_reference(
                            face_profile, source, feature.input_id, body_names=body_names.get(feature.input_id))]
                        if profile.geom_type != cad.GeomType.PLANE:
                            raise ValueError('Sweep requires a planar face.')
                    else:
                        profile = source.profiles[sketch_profile_index(source, args)]
                    model_path = (None if solid_path is None else sweep_model_path(solid_path, chain, results, body_names))
                    support = None
                    if independent is not None:
                        support = resolve_independent_guide(support_selection, results[support_id])
                    elif support_id is not None:
                        from UI.model.operation_geometry import resolve_operation_geometry
                        _, support = resolve_operation_geometry(support_selection, results[support_id], support_id,
                                                                body_names.get(support_id))
                    if iso_guide_path is not None:
                        model_path = guide_path_for_section(support,iso_guide_path,number,profile)
                    from UI.model.sweep_scope import SCOPE, sweep_scope_indices

                    base_id = args.get('base_id')
                    base, names = results.get(base_id), body_names.get(base_id, ())
                    operation = args.get('operation', 'new_body')
                    indices = sweep_scope_indices(args[SCOPE], operation, base, names) if SCOPE in args else None
                    owned_index=None
                    if owned is not None:
                        if base_id!=FeatureGraph._solid_id(features,results,index) or indices is not None:
                            raise ValueError('The reviewed component Sweep must follow the active solid state.')
                        owned_index=reviewed_sweep_index(features[:index],results,args,base,names,feature.input_id)
                    result = build_sketch_sweep(profile, path, results, None if owned_index is not None else base,
                                               orientation=args.get('orientation', 'follow'), twist=number(args.get('twist', 0), 'angle'),
                                               guide=guide, support=support, operation='new_body' if owned_index is not None else operation,
                                               fraction=number(args.get('fraction', 1.)), model_path=model_path,
                                               taper=number(args.get('sweep_taper', 0.)),
                                               scaling=args.get('rail_scaling', 'none'), scope_indices=indices,
                                               rail_prefix=args.get(RAIL_PREFIX, False),
                                               model_guide=None if native_guide is None else
                                               rebuild_model_guide(native_guide, results, body_names),
                                               circular_rail=args.get(CIRCULAR_RAIL, False),
                                               closed_circular_rail=closed_rail,
                                               certified_surface=args.get(CERTIFIED_GUIDE_SURFACE, False),
                                               exact_parallel=args.get(EXACT_PARALLEL_SWEEP, False),
                                               exact_parallel_twist=exact_parallel_twist_used(args),
                                               synchronized_rail=synchronized_rail_mode(args),
                                               exact_parallel_taper=args.get(EXACT_PARALLEL_TAPER, False),
                                               polygon_parallel_taper=args.get(POLYGON_PARALLEL_TAPER, False),
                                               curved_rail_scale=args.get(CURVED_RAIL_SCALE, False),
                                               spatial_rail_rotation=spatial_rotation,
                                               planar_normal_rail=normal_rail,
                                               interior_guide=args.get(INTERIOR_GUIDE,False),
                                               round_guide_path=exact_round_path)
                    if owned_index is not None:
                        result=apply_owned_sweep(base,result,owned_index,operation)
                    if indices is not None or owned_index is not None:
                        reviewed_touched[feature.id] = tuple(names[index] for index in result.touched)
                        extrusion_origins = result.source_indices
                        result = result.shape
                elif feature.kind in ('extrude', 'revolve'):
                    selections = args.get('profiles', [args])
                    if not isinstance(selections, list) or not selections or not all(isinstance(item, dict) for item in selections):
                        raise ValueError('Select at least one valid sketch profile.')
                    if 'thin_tangent_chain' in args and (feature.kind != 'extrude' or 'thickness' not in args
                                                          or 'curves' not in args or args['thin_tangent_chain'] is None):
                        raise ValueError('Tangent Chain needs one or more thin sketch curves.')
                    if 'profiles' in args and any('sketch_id' in item for item in selections):
                        if feature.kind != 'extrude' or any(field in args for field in ('curves', 'profile_faces')):
                            raise ValueError('Multi-sketch profiles only apply to sketch Extrude.')
                        from UI.model.operation_geometry import multi_sketch_extrusion_profiles

                        dependencies = {item.get('sketch_id') for item in selections if isinstance(item.get('sketch_id'), str)}
                        if feature.id in dependencies or dependencies - seen:
                            raise ValueError('A selected source sketch is missing or occurs later in the timeline.')
                        if dependencies & blocked.keys():
                            blocked[feature.id] = 'A selected Extrude sketch is suppressed or blocked.'
                            continue
                        resolved = multi_sketch_extrusion_profiles(selections, feature.input_id, results)
                        profiles = [results[sketch_id].profiles[i] for sketch_id, i in resolved]
                        normal = tuple(source.plane.z_dir)
                    elif feature.kind == 'extrude' and 'curves' in args:
                        profiles, normal = thin_sketch_chains(args['curves'], feature.input_id, results,
                                                               tangent_chain=args.get('thin_tangent_chain'), wall=args.get('wall'))
                    elif 'profile_faces' in args:
                        refs = args['profile_faces']
                        lookup = GeometryReferenceBatch.for_profile(source)
                        if (not hasattr(source, 'solids') or not lookup.bodies() or not isinstance(refs, list)
                                or not refs or any(not isinstance(ref, dict) or ref.get('kind') != 'face' for ref in refs)):
                            raise ValueError('Select one or more planar faces of a solid.')
                        faces = lookup.entities('face')
                        indices = [resolve_reference(ref, source, feature.input_id,
                                                     body_names=body_names.get(feature.input_id), _lookup=lookup)
                                   for ref in refs]
                        if len(set(indices)) != len(indices):
                            raise ValueError('The same face was selected more than once.')
                        profiles = [faces[index] for index in indices]
                        normal = tuple(profiles[0].normal_at())
                    elif isinstance(source, ParametricSketch):
                        indices = [sketch_profile_index(source, selection) for selection in selections]
                        if len(set(indices)) != len(indices):
                            raise ValueError('The same profile was selected more than once.')
                        profiles = [source.profiles[index] for index in indices]
                        normal = tuple(source.plane.z_dir if 'profiles' in args or args.get('along_sketch_normal')
                                       else profiles[0].normal_at())
                    elif isinstance(source, cad.Face) and 'profiles' not in args:
                        profiles = [source]
                        normal = tuple(source.normal_at())
                    else:
                        raise ValueError('Operation requires a planar sketch profile.')
                    base_id = args.get('base_id')
                    if base_id:
                        if base_id == feature.id or base_id not in seen:
                            raise ValueError('Base body is missing or occurs later in the timeline.')
                        if base_id in blocked:
                            blocked[feature.id] = f'Base body {base_id} is suppressed or blocked.'
                            continue
                        if base_id not in results:
                            raise ValueError('Base body is unavailable.')
                    base = results.get(base_id)
                    if feature.kind == 'extrude':
                        from UI.model.component_multi_profile_extrude import OWNED_EXTRUDE_PROFILES, checked_owned_extrude_names

                        independent_profiles = OWNED_EXTRUDE_PROFILES in args
                        if independent_profiles:
                            if not isinstance(source, ParametricSketch) or any(
                                    'sketch_id' in selection for selection in selections):
                                raise ValueError('Choose named closed profiles of one component sketch.')
                            actual_keys = [source.profile_keys[sketch_profile_index(source, item)] for item in selections]
                            reviewed_pattern_names = checked_owned_extrude_names(
                                feature, features[:index], results, body_names.get(base_id), base, actual_keys)
                        extent = args.get('extent', 'distance')
                        target = None
                        if extent == 'to_object':
                            selection = args.get('target')
                            target_id = selection.get('feature_id') if selection else None
                            if target_id == feature.id or (target_id and target_id not in seen):
                                raise ValueError('Target plane is missing or occurs later in the timeline.')
                            if target_id in blocked:
                                blocked[feature.id] = f'Target plane {target_id} is suppressed or blocked.'
                                continue
                            target = extrusion_target(selection, base, base_id, body_names.get(base_id), results,
                                                      extend=args.get('target_extend', 'to_target'))
                        start = args.get('start')
                        if start:
                            start_id = start.get('feature_id')
                            if start_id == feature.id or (start_id and start_id not in seen):
                                raise ValueError('The start object is missing or occurs later in the timeline.')
                            if start_id in blocked:
                                blocked[feature.id] = f'Start object {start_id} is suppressed or blocked.'
                                continue
                            start = extrusion_target(start, base, base_id, body_names.get(base_id), results)
                        second_target = args.get('second_target')
                        if second_target:
                            second_id = second_target.get('feature_id')
                            if second_id == feature.id or (second_id and second_id not in seen):
                                raise ValueError('The opposite target is missing or comes later in the timeline.')
                            if second_id in blocked:
                                blocked[feature.id] = f'Opposite target {second_id} is suppressed or blocked.'
                                continue
                            second_target = extrusion_target(
                                second_target, base, base_id, body_names.get(base_id), results,
                                extend=args.get('second_target_extend', 'to_target'))
                        from UI.model.extrude_cut_scope import CUT_TARGETS, INTERSECT_TARGETS, saved_cut_indices

                        scopes = {}
                        for label, field in (('cut', CUT_TARGETS), ('intersect', INTERSECT_TARGETS)):
                            if field in args:
                                if args.get('operation') != label or args.get('affected') is not None:
                                    raise ValueError('The reviewed body scope does not match the Extrude operation.')
                                scopes[f'{label}_scope'] = saved_cut_indices(
                                    args[field], body_names.get(base_id), base, operation=label)
                        from UI.model.component_extrude_scope import (
                            COMPONENT_EXTRUDE_TARGET,prefix_component_target,validate_component_extrude_options,
                            validate_component_extrude_target,
                        )
                        if COMPONENT_EXTRUDE_TARGET in args:
                            record=validate_component_extrude_target(args[COMPONENT_EXTRUDE_TARGET])
                            validate_component_extrude_options(args)
                            if record['component'] not in seen:
                                raise ValueError('The reviewed Extrude component is missing or comes later in the timeline.')
                            if record['component'] not in results:
                                blocked[feature.id]='The reviewed Extrude component is suppressed or blocked.'
                                continue
                            profile_ids=[feature.input_id,*[item['sketch_id'] for item in args.get('profiles',[])
                                                          if 'sketch_id' in item]]
                            scopes['component_scope_index']=prefix_component_target(
                                features[:index],results,record,body_names.get(base_id),base,profile_ids)
                        result = build_extrusion(profiles, normal, number(args.get('distance', 0), 'length'),
                            args.get('operation', 'new_body'), base, number(args.get('offset', 0), 'length'),
                            number(args.get('taper', 0), 'angle'), bool(args.get('symmetric', False)),
                            number(args['second_distance'], 'length') if args.get('second_distance') is not None else None,
                            extent, target, bool(args.get('reverse', False)), start=start,
                            second_taper=number(args['second_taper'], 'angle') if 'second_taper' in args else None,
                            thickness=number(args['thickness'], 'length') if 'thickness' in args else None,
                            wall=args.get('wall', 'symmetric'),
                            affected=affected_bodies(args.get('affected'), base, base_id, body_names.get(base_id)),
                            second_extent=args.get('second_extent'), second_target=second_target,
                            distance_measurement=args.get('distance_measurement', 'half'),
                            target_offset=number(args.get('target_offset', 0)),
                            second_target_offset=number(args.get('second_target_offset', 0)),
                            target_extend=args.get('target_extend', 'to_target'),
                            second_target_extend=args.get('second_target_extend', 'to_target'),
                            directional_all=args.get('directional_all', False),
                            capture_scope_provenance=bool(scopes), separate_profiles=independent_profiles, **scopes)
                        if scopes:
                            reviewed_touched[feature.id] = tuple(body_names[base_id][index] for index in result.touched)
                            extrusion_origins = result.source_indices
                            result = result.shape
                    else:
                        sketch_axis = args.get('sketch_axis')
                        if 'axis_selection' in args:
                            selection = args['axis_selection']
                            if isinstance(selection, dict) and selection.get('kind') == 'sketch_curve':
                                axis_id = selection.get('feature_id')
                                if axis_id == feature.id or axis_id not in seen:
                                    raise ValueError('Axis sketch is missing or occurs later in the timeline.')
                                if axis_id in blocked:
                                    blocked[feature.id] = f'Axis sketch {axis_id} is suppressed or blocked.'
                                    continue
                            origin, axis = revolution_axis(selection, source if isinstance(source, ParametricSketch) else None,
                                                           base, base_id, body_names.get(base_id), results)
                        elif sketch_axis is None:
                            origin = [number(x) for x in args.get('axis_origin', (0, 0, 0))]
                            axis = [number(x) for x in args.get('axis_direction', (0, 1, 0))]
                        else:
                            if sketch_axis not in ('horizontal', 'vertical'):
                                raise ValueError('Select a valid sketch axis.')
                            plane = source.plane if isinstance(source, ParametricSketch) else cad.Plane(profiles[0])
                            origin = tuple(plane.origin)
                            axis = tuple(plane.x_dir if sketch_axis == 'horizontal' else plane.y_dir)
                        from UI.model.revolve_surface_limit import paired_revolve_limit_ids

                        paired = paired_revolve_limit_ids(args)
                        opposite_limit = None
                        if paired:
                            if any(identity == feature.id or identity not in seen for identity in paired):
                                raise ValueError('A finite Revolve stop is missing or occurs later in the timeline.')
                            if any(identity in blocked for identity in paired):
                                blocked[feature.id] = 'An authored finite Revolve stop is suppressed or blocked.'
                                continue
                            opposite_limit = revolution_limit(args['opposite_target'], base, base_id,
                                                              body_names.get(base_id), results)
                        limit = args.get('target')
                        if limit:
                            target_id = limit.get('feature_id')
                            if target_id == feature.id or (target_id and target_id not in seen):
                                raise ValueError('Target plane is missing or occurs later in the timeline.')
                            if target_id in blocked:
                                blocked[feature.id] = f'Target plane {target_id} is suppressed or blocked.'
                                continue
                            limit = revolution_limit(limit, base, base_id, body_names.get(base_id), results)
                        from UI.model.component_revolve_scope import COMPONENT_REVOLVE_SCOPE,prefix_revolve_index,validate_revolve_scope
                        scoped_index=None
                        if COMPONENT_REVOLVE_SCOPE in args:
                            record=validate_revolve_scope(args)
                            if record['component'] not in seen:
                                raise ValueError('The reviewed Revolve component occurs later or is missing.')
                            if record['component'] not in results:
                                blocked[feature.id]='The reviewed Revolve component is suppressed or blocked.'
                                continue
                            scoped_index=prefix_revolve_index(features[:index],results,args,base,body_names.get(base_id),[feature.input_id])
                        result = build_revolution(profiles, origin, axis, number(args.get('angle', 360), 'angle'),
                            args.get('operation', 'new_body'), base,
                            second_angle=number(args['second_angle'], 'angle') if 'second_angle' in args else None,
                            target=limit, opposite_target=opposite_limit, reverse=bool(args.get('reverse', False)),
                            affected=affected_bodies(args.get('affected'), base, base_id, body_names.get(base_id)),
                            project_axis=bool(args.get('project_axis', False)),
                            full_revolution=args.get('full_revolution', False),
                            component_scope_index=scoped_index,capture_scope_provenance=scoped_index is not None)
                        if scoped_index is not None:
                            reviewed_touched[feature.id]=tuple(body_names[base_id][i] for i in result.touched)
                            extrusion_origins=result.source_indices
                            result=result.shape
                elif feature.kind == 'form_box':
                    from UI.model.form_box import build_form_box

                    if feature.input_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('Form Box must follow the active solid model at this Timeline position.')
                    stock = tuple(source.solids()) if source is not None else ()
                    previous_names = body_names.get(feature.input_id, ())
                    if len(previous_names) != len(stock):
                        raise ValueError('The prior bodies could not be preserved by Form Box.')
                    solid = build_form_box(args)
                    result = cad.Part([*stock, solid])
                    output = tuple(result.solids())
                    if len(output) != len(stock) + 1 or any(
                            not a.is_same(b) for a, b in zip(output, (*stock, solid), strict=True)):
                        raise ValueError('Form Box could not preserve the exact previous bodies.')
                    reviewed_pattern_names = (*previous_names, f'body:{feature.id}')
                elif feature.kind == 'finish_form_box_solid':
                    from UI.model.form_box_solid_output import finish_form_box_stock

                    if feature.input_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('Finish Form Box requires its original Form Box as the active stock.')
                    original = next((step for step in features[:index] if step.id == feature.input_id), None)
                    result, reviewed_pattern_names = finish_form_box_stock(
                        original, source, body_names.get(feature.input_id, ()), feature.parameters)
                elif feature.kind == 'placed_primitive':
                    from UI.model.placed_primitive import primitive_dependencies, rebuild_placed_primitive

                    supports = primitive_dependencies(args)
                    if feature.id in supports or supports - seen:
                        raise ValueError('Placement must use an earlier work plane or solid face.')
                    if supports - results.keys():
                        blocked[feature.id] = 'The placement support is suppressed or blocked.'
                        continue
                    expected_input = FeatureGraph._solid_id(features, results, index)
                    if feature.input_id != expected_input:
                        raise ValueError('The placed primitive needs the active stock at its Timeline position.')
                    names = tuple(body_names.get(feature.input_id, ()))
                    preview = rebuild_placed_primitive(feature.id, args, source, names, results, body_names, number)
                    result, reviewed_pattern_names = preview.result, preview.body_names
                    if preview.changed_body is not None:
                        reviewed_touched[feature.id] = (preview.changed_body,)
                elif feature.kind == 'primitive':
                    result = build_primitive(args['type'], [number(x, 'length') for x in args['dimensions']],
                        [number(x, 'length') for x in args.get('position', (0, 0, 0))],
                        args.get('operation', 'new_body'), source)
                elif feature.kind == 'move':
                    if {'align_destination', 'align_mode', 'align_roll'} & args.keys() and 'align_origin' not in args:
                        raise ValueError('Align orientation and destination require a source reference.')
                    if source is None: raise ValueError('Move requires an input feature.')
                    translation = [number(x) for x in args.get('translation', (0, 0, 0))]
                    rotation = [number(x) for x in args.get('rotation', (0, 0, 0))]
                    pivot = [number(x) for x in args.get('pivot', (0, 0, 0))]
                    copying = bool(args.get('copy', False))
                    from UI.model.component_ground import guard_grounded_body_move
                    from UI.model.component_pin import guard_pinned_body_move

                    def guard_move(indices):
                        if not copying:
                            names = body_names.get(feature.input_id, ())
                            guard_pinned_body_move(features[:index], results, names, indices)
                            guard_grounded_body_move(features[:index], results, names, indices)

                    if REFERENCED_MOVE in args:
                        if set(args) - {REFERENCED_MOVE, 'body_targets', 'copy'} or type(args.get('copy', False)) is not bool:
                            raise ValueError('A referenced Move cannot combine other transformations.')
                        recipe = args[REFERENCED_MOVE]
                        support_ids = move_dependencies(recipe)
                        if feature.id in support_ids or support_ids - seen:
                            raise ValueError('The Move support must occur earlier in history.')
                        if support_ids - results.keys():
                            blocked[feature.id] = 'The Move support is suppressed or blocked.'
                            continue
                        names = body_names.get(feature.input_id, ())
                        indices = resolve_body_targets(args.get('body_targets'), list(source.solids()), names)
                        guard_move(indices)
                        translation, rotation, pivot = referenced_move_values(
                            recipe, source, feature.input_id, names, indices, results, features[:index], number, copying=copying)
                        result = move_copy_bodies(source, indices, translation, rotation, pivot, copying)
                    elif 'body_targets' in args:
                        if body_index is not None:
                            raise ValueError('Choose a single body-selection method for Move.')
                        names = body_names.get(feature.input_id, ())
                        indices = resolve_body_targets(args['body_targets'], list(source.solids()), names)
                        guard_move(indices)
                        if 'move_origin' in args or 'align_origin' in args:
                            if any(key in args for key in ('translation', 'rotation', 'pivot')):
                                raise ValueError('An anchored transform cannot include a free transform.')
                            if 'align_origin' in args:
                                if 'move_origin' in args or copying:
                                    raise ValueError('Align cannot combine point anchors or Create Copy.')
                                datum_ids = align_datum_dependencies(args)
                                if any(key == feature.id or key not in seen for key in datum_ids):
                                    raise ValueError('The Align datum must occur earlier in history.')
                                if any(key not in results for key in datum_ids):
                                    blocked[feature.id] = 'The Align datum is suppressed or blocked.'
                                    continue
                                translation, rotation, pivot = referenced_alignment(source, feature.input_id,
                                                                                   names, indices, args, results)
                            else:
                                translation = reference_translation(source, feature.input_id, names, indices, args, number)
                        result = move_copy_bodies(source, indices, translation, rotation, pivot, copying)
                    else:
                        if 'move_origin' in args or 'align_origin' in args:
                            raise ValueError('An anchored transform requires explicit body targets.')
                        names = body_names.get(feature.input_id, ())
                        if body_index is None:
                            guard_move(range(len(names)))
                        else:
                            guard_move((body_index,))
                        result = move_copy(source, translation, rotation, pivot, copying)
                elif feature.kind == 'scale' and 'referenced_scale' in args:
                    from UI.model.referenced_scale import build_referenced_scale, scale_dependencies

                    support_ids = scale_dependencies(args['referenced_scale'])
                    if feature.id in support_ids or support_ids - seen:
                        raise ValueError('The Scale support must occur earlier in history.')
                    if support_ids - results.keys():
                        blocked[feature.id] = 'The Scale support is suppressed or blocked.'
                        continue
                    result, reviewed_pattern_names = build_referenced_scale(
                        feature.id, args, source, feature.input_id, body_names.get(feature.input_id, ()),
                        results, features[:index], number)
                elif feature.kind == 'scale':
                    if source is None: raise ValueError('Scale requires an input feature.')
                    factor = [number(x) for x in args['factors']] if 'factors' in args else number(args['factor'])
                    center = [number(x) for x in args.get('center', (0, 0, 0))]
                    result = scale_model(source, factor, center, bool(args.get('copy', False)))
                elif feature.kind == 'mirror':
                    if source is None: raise ValueError('Mirror requires an input feature.')
                    selection = args.get('mirror_plane')
                    if selection is None:
                        plane = args['plane']
                    else:
                        from UI.model.mirror_plane import mirror_plane
                        if 'plane' in args or not isinstance(selection, dict):
                            raise ValueError('Choose one mirror plane.')
                        if selection.get('kind') == 'plane':
                            plane_id = selection.get('feature_id')
                            if not isinstance(plane_id, str) or plane_id == feature.id or plane_id not in seen:
                                raise ValueError('The construction plane is missing or occurs later in history.')
                            if plane_id in blocked:
                                blocked[feature.id] = f'Mirror plane {plane_id} is suppressed or blocked.'
                                continue
                        plane = mirror_plane(selection, full_source, feature.input_id,
                                             body_names.get(feature.input_id), results)
                    result = mirror_model(source, plane, number(args.get('offset', 0)), bool(args.get('copy', True)))
                elif uses_instance_slots(feature):
                    dependency_ids = body_pattern_dependencies(feature.kind, args)
                    if feature.id in dependency_ids or dependency_ids - seen:
                        raise ValueError('A pattern layout reference is missing or occurs later in history.')
                    if dependency_ids & blocked.keys():
                        blocked[feature.id] = 'A pattern layout reference is suppressed or blocked.'
                        continue
                    result, reviewed_pattern_names = build_body_pattern(
                        feature, full_source, body_names.get(feature.input_id, ()), results, number, count)
                elif feature.kind in ('path_pattern', 'path_direction_pattern'):
                    from UI.model.path_pattern import PATH_DIRECTION_PATTERN_KIND, build_path_pattern, open_path
                    if source is None:
                        raise ValueError('Pattern on Path requires solid bodies.')
                    follow = feature.kind == PATH_DIRECTION_PATTERN_KIND
                    if follow and set(args) != {'path', 'body_targets', 'count', 'reverse', 'path_distribution', 'distance'}:
                        raise ValueError('Invalid Path Direction pattern settings.')
                    path = args.get('path')
                    if (not isinstance(path, list) or not path or any(not isinstance(key, list) or len(key) != 2
                                                                     or not isinstance(key[0], str) for key in path)):
                        raise ValueError('A sketch path is required.')
                    path_ids = {key[0] for key in path}
                    if feature.id in path_ids or path_ids - seen:
                        raise ValueError('The sketch path is missing or occurs later in history.')
                    if path_ids & blocked.keys():
                        blocked[feature.id] = 'The sketch path is suppressed or blocked.'
                        continue
                    wire = open_path(path, results, args.get('reverse', False))
                    indices = resolve_body_targets(args.get('body_targets'), list(source.solids()),
                                                   body_names.get(feature.input_id, ()))
                    result = build_path_pattern(source, indices, wire, count(args['count']),
                                                args.get('path_distribution', 'full_path'), number(args.get('distance', 0)),
                                                follow=follow)
                elif feature.kind == 'rectangular_pattern':
                    if source is None: raise ValueError('Pattern requires an input feature.')
                    from UI.model.pattern_axis import pattern_direction
                    selections = [args.get('direction_x', 'X'), args.get('direction_y', 'Y')]
                    axis_ids = [selection.get('feature_id') for selection in selections
                                if isinstance(selection, dict) and selection.get('kind') == 'datum_axis']
                    if any(not isinstance(axis_id, str) or axis_id == feature.id or axis_id not in seen for axis_id in axis_ids):
                        raise ValueError('A construction axis is missing or occurs later in history.')
                    if any(axis_id in blocked for axis_id in axis_ids):
                        blocked[feature.id] = 'A rectangular pattern axis is suppressed or blocked.'
                        continue
                    directions = [pattern_direction(selection, full_source, feature.input_id,
                                                    body_names.get(feature.input_id), results) for selection in selections]
                    from UI.model.transforms import rectangular_options
                    distance_x, distance_y, options = rectangular_options(args, number)
                    result = rectangular_pattern(source, count(args['count_x']), count(args['count_y']),
                                                 distance_x, distance_y, *directions, **options)
                elif feature.kind == 'circular_pattern':
                    if source is None: raise ValueError('Pattern requires an input feature.')
                    selection = args.get('axis_selection')
                    if selection is None:
                        axis = args.get('axis', 'Z')
                        center = [number(x) for x in args.get('center', (0, 0, 0))]
                        result = circular_pattern(source, count(args['count']), number(args['angle']), axis, center)
                    else:
                        from UI.model.pattern_axis import pattern_axis
                        if 'axis' in args or 'center' in args or not isinstance(selection, dict):
                            raise ValueError('Choose one circular pattern axis.')
                        if selection.get('kind') == 'datum_axis':
                            axis_id = selection.get('feature_id')
                            if not isinstance(axis_id, str) or axis_id == feature.id or axis_id not in seen:
                                raise ValueError('The construction axis is missing or occurs later in history.')
                            if axis_id in blocked:
                                blocked[feature.id] = f'Pattern axis {axis_id} is suppressed or blocked.'
                                continue
                        axis = pattern_axis(selection, full_source, feature.input_id,
                                            body_names.get(feature.input_id), results)
                        result = circular_pattern(source, count(args['count']), number(args['angle']), axis)
                elif feature.kind in ('fillet', 'chamfer'):
                    if source is None: raise ValueError('Edge operation requires an input feature.')
                    modes = {'full_round_sets', 'full_round', 'asymmetric_fillet', 'curvature_fillet',
                             'rule_fillet', 'edge_groups', 'edges'}
                    if len(modes.intersection(args)) != 1:
                        raise ValueError('Choose exactly one edge treatment selection format.')
                    from UI.model.trihedral_corner import CHAMFER_BLEND, CORNER_SPAN, SETBACK_FILLET, setback_edge_groups

                    from UI.model.full_round_fillet import EXTENDED_ROUND, extended_full_round_used
                    from UI.model.full_round_tapered import TAPERED_FULL_ROUND, tapered_full_round_used

                    extended_round = extended_full_round_used(args)
                    tapered_round = tapered_full_round_used(args)
                    if feature.kind != 'fillet' and {EXTENDED_ROUND,TAPERED_FULL_ROUND}.intersection(args):
                        raise ValueError('Extended Full Round is only a Fillet mode.')
                    corner = args.get('corner_type', 'default')
                    span = number(args[CORNER_SPAN]) if CORNER_SPAN in args else None
                    if feature.kind == 'fillet':
                        if (corner not in ('default', SETBACK_FILLET) or span is not None and corner != SETBACK_FILLET
                                or corner == SETBACK_FILLET and not {'edges', 'edge_groups'}.intersection(args)):
                            raise ValueError('Setback corner requires regular constant-radius Fillet selection sets.')
                    elif ((corner == CHAMFER_BLEND and 'edge_groups' not in args)
                          or (span is not None and corner != CHAMFER_BLEND)):
                        raise ValueError('Blend corner requires chamfer selection sets.')
                    def selected_edges(refs):
                        if not isinstance(refs, list) or not refs or any(
                                not isinstance(ref, dict) or ref.get('kind') != 'edge' for ref in refs):
                            raise ValueError('Select one or more edges in every selection set.')
                        return [resolve_reference(ref, source, feature.input_id,
                                                  body_names=body_names.get(feature.input_id)) for ref in refs]

                    if feature.kind == 'fillet' and 'full_round_sets' in args:
                        from UI.model.full_round_fillet import rebuild_full_round_sets

                        result = rebuild_full_round_sets(source, args['full_round_sets'], feature.input_id,
                                                         body_names.get(feature.input_id), extended=extended_round, tapered=tapered_round)
                        if tapered_round:
                            identities = body_names.get(feature.input_id, ())
                            if len(identities)!=len(result.solids()):
                                raise ValueError('Tapered Full Round changed the reviewed body list.')
                            reviewed_pattern_names = identities
                    elif feature.kind == 'fillet' and 'full_round' in args:
                        from UI.model.full_round_fillet import rebuild_full_round_fillet

                        if 'full_round_cap' in args and args['full_round_cap'] is not True:
                            raise ValueError('Invalid Full Round cap method.')
                        result = rebuild_full_round_fillet(source, args['full_round'], feature.input_id,
                                                           body_names.get(feature.input_id),
                                                           use_cap=args.get('full_round_cap', False), extended=extended_round, tapered=tapered_round)
                        if tapered_round:
                            identities = body_names.get(feature.input_id, ())
                            if len(identities)!=len(result.solids()):
                                raise ValueError('Tapered Full Round changed the reviewed body list.')
                            reviewed_pattern_names = identities
                    elif feature.kind == 'fillet' and {'asymmetric_fillet', 'curvature_fillet'}.intersection(args):
                        from UI.model.asymmetric_fillet import asymmetric_fillet, curvature_fillet
                        from UI.model.rotational_profile_fillet import (
                            ASYMMETRIC_MODE, CURVATURE_MODE, rotational_profile_fillet,
                        )

                        curvature = 'curvature_fillet' in args
                        mode = profile_mode(args, curvature=curvature)
                        spec = args['curvature_fillet' if curvature else 'asymmetric_fillet']
                        keys = {'edge', 'side', 'first_setback'} | ({'tangency_weight'} if curvature else {'second_setback', 'flip'})
                        if mode:
                            keys.add(CURVATURE_MODE if curvature else ASYMMETRIC_MODE)
                        if (not isinstance(spec, dict) or set(spec) != keys
                                or not isinstance(side_ref := spec.get('side'), dict) or side_ref.get('kind') != 'face'
                                or curvature and 'asymmetric_fillet' in args
                                or not curvature and type(spec['flip']) is not bool):
                            raise ValueError('Invalid profiled Fillet settings.')
                        edge, = selected_edges([spec['edge']])
                        side = resolve_reference(side_ref, source, feature.input_id,
                                                 body_names=body_names.get(feature.input_id))
                        first = number(spec['first_setback'])
                        if curvature:
                            values = first, number(spec['tangency_weight'])
                        else:
                            second = number(spec['second_setback'])
                            values = (second, first) if spec['flip'] else (first, second)
                        if mode:
                            result = rotational_profile_fillet(source, edge, side, *values, mode, curvature=curvature)
                        else:
                            operation = curvature_fillet if curvature else asymmetric_fillet
                            result = operation(source, edge, side, *values)
                    elif feature.kind == 'fillet' and 'rule_fillet' in args:
                        from types import SimpleNamespace
                        from UI.model.rule_fillet import rebuild_rule_fillet

                        result = rebuild_rule_fillet(source, args['rule_fillet'], number(args['radius']),
                                                     feature.input_id, body_names.get(feature.input_id),
                                                     graph=SimpleNamespace(features=features[:index], results=results))
                    elif feature.kind == 'fillet' and 'edge_groups' in args:
                        from UI.model.fillet_chord import CIRCULAR_CHORD, circular_chord_used
                        from UI.model.native_chord_fillet import NATIVE_CHORD,native_chord_used
                        from UI.model.fillet_radius_law import (ARC_RADIUS_LAW, arc_radius_archive_used,NATIVE_RADIUS_LAW,native_radius_archive_used)

                        arc_radius_archive_used(args)
                        native_radius_archive_used(args)
                        circular_chord_used(args)
                        native_chord_used(args)
                        groups = args['edge_groups']
                        if not isinstance(groups, list) or not groups or any(
                                not isinstance(group, dict) for group in groups):
                            raise ValueError('A fillet needs at least one selection set.')
                        def radius_points(group):
                            points = group.get('radius_points', [])
                            if not isinstance(points, list) or any(not isinstance(point, dict) for point in points):
                                raise ValueError('Invalid fillet radius points.')
                            return [(number(point['position_percent']), number(point['radius'])) for point in points]

                        def fillet_group(group):
                            chord = 'chord_length' in group
                            if chord and 'radius' in group:
                                raise ValueError('Choose chord length or radius for the selection set.')
                            reviewed = group.get('reviewed_edges', False)
                            if type(reviewed) is not bool:
                                raise ValueError('Invalid reviewed fillet edge selection.')
                            return (selected_edges(group['edges']),
                                    number(group['chord_length' if chord else 'radius']),
                                    number(group['end_radius']) if group.get('end_radius') is not None else None,
                                    radius_points(group), chord, reviewed, group.get(NATIVE_RADIUS_LAW,group.get(ARC_RADIUS_LAW, False)),
                                    'native' if group.get(NATIVE_CHORD) else group.get(CIRCULAR_CHORD, False))

                        groups = [fillet_group(group) for group in groups]
                        if corner == SETBACK_FILLET:
                            result = setback_edge_groups(source, groups, span)
                        else:
                            generated = []
                            result = fillet_edge_groups(source, groups, generated_faces=generated)
                            if generated:
                                fillet_patch_groups[feature.id] = tuple(generated)
                    elif feature.kind == 'fillet':
                        end = number(args['end_radius']) if args.get('end_radius') is not None else None
                        indices, radius = selected_edges(args['edges']), number(args['radius'])
                        reviewed = args.get('reviewed_edges', False)
                        if type(reviewed) is not bool:
                            raise ValueError('Invalid reviewed fillet edge selection.')
                        if corner == SETBACK_FILLET:
                            result = setback_edge_groups(source, [(indices, radius, end)], span)
                        else:
                            generated = [] if end is not None else None
                            if reviewed:
                                result = fillet_edge_groups(source, [(indices, radius, end, (), False, True)],
                                                            generated_faces=generated)
                            else:
                                result = fillet_edges(source, indices, radius, end, generated_faces=generated)
                            if generated:
                                fillet_patch_groups[feature.id] = tuple(generated)
                    elif 'edge_groups' in args:
                        from UI.model.circular_chamfer import CIRCULAR_CHAMFER, circular_chamfer_used

                        circular_chamfer_used(args)

                        def chamfer_groups_from_data(groups):
                            if not isinstance(groups, list) or any(not isinstance(group, dict) for group in groups):
                                raise ValueError('Invalid chamfer selection sets.')
                            names = body_names.get(feature.input_id)
                            for group in groups:
                                picks = []
                                for pick in group['picks']:
                                    edge, = selected_edges([pick['edge']])
                                    face = pick.get('side')
                                    if face is not None:
                                        if face.get('kind') != 'face':
                                            raise ValueError('Expected chamfer reference face.')
                                        face = resolve_reference(face, source, feature.input_id, body_names=names)
                                    picks.append((edge, face))
                                reviewed = group.get('reviewed_edges', False)
                                if type(reviewed) is not bool:
                                    raise ValueError('Invalid reviewed chamfer edge selection.')
                                yield ChamferSpec(tuple(picks), group['mode'], number(group['distance']),
                                                  number(group.get('second_distance', 1)), number(group.get('angle', 45)),
                                                  bool(group.get('flip', False)), reviewed, group.get(CIRCULAR_CHAMFER, False))
                        result = chamfer_groups(source, chamfer_groups_from_data(args['edge_groups']),
                                                corner=corner, setback=span)
                    else:
                        result = chamfer_edges(source, selected_edges(args['edges']), number(args['distance']))
                elif feature.kind == 'shell' and ('target' in args or 'shell_targets' in args):
                    from UI.model.shell_operation import SHELL_TARGETS, rebuild_shell, shell_targets

                    if body_index is not None:
                        raise ValueError('Choose the target bodies in the Shell selection.')
                    names = body_names.get(feature.input_id, ())
                    if SHELL_TARGETS in args and feature.input_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('Shell needs the active solid input at this Timeline position.')
                    result = rebuild_shell(source, args, feature.input_id, names, number)
                    if SHELL_TARGETS in args:
                        reviewed_touched[feature.id] = tuple(names[i] for i, _ in
                                                             shell_targets(source, args, feature.input_id, names))
                elif feature.kind in ('shell', 'hole'):
                    if source is None: raise ValueError('Face operation requires an input feature.')
                    from UI.model.hole_operation import HOLE_BODY_SCOPE, HOLE_PLACEMENT, hole_placement_plane, hole_target_indices

                    placement = None
                    if feature.kind == 'hole' and HOLE_PLACEMENT in args:
                        selection = args[HOLE_PLACEMENT]
                        if ('face' in args or HOLE_BODY_SCOPE not in args or not isinstance(selection, dict)):
                            raise ValueError('Choose a single placement plane and the objects to cut.')
                        plane_id = selection.get('feature_id')
                        if plane_id is not None:
                            if plane_id == feature.id or plane_id not in seen:
                                raise ValueError('The Hole placement plane is missing or comes later in the timeline.')
                            if plane_id not in results:
                                blocked[feature.id] = f'Hole placement plane {plane_id} is suppressed or blocked.'
                                continue
                        placement = hole_placement_plane(selection, results)
                        indices = []
                    else:
                        refs = args['faces'] if 'faces' in args and feature.kind == 'shell' else [args.get('face')]
                        if not isinstance(refs, list) or not refs or any(
                                not isinstance(ref, dict) or ref.get('kind') != 'face' for ref in refs):
                            raise ValueError('Select one or more opening faces.')
                        indices = [resolve_reference(ref, full_source, feature.input_id,
                                                     body_names=body_names.get(feature.input_id)) for ref in refs]
                    if body_index is not None:
                        full_faces = list(full_source.faces())
                        local_faces = list(source.faces())
                        indices = [next((i for i, face in enumerate(local_faces)
                                         if face.is_same(full_faces[index])), -1) for index in indices]
                    if feature.kind == 'shell':
                        result = shell_faces(source, indices, number(args['thickness']), number(args.get('outside', 0)))
                    else:
                        centers = args.get('centers')
                        if centers is not None:
                            sketch_id = centers.get('sketch_id')
                            if sketch_id == feature.id or sketch_id not in seen:
                                raise ValueError('The hole center sketch is missing or comes later in the timeline.')
                            if sketch_id not in results:
                                blocked[feature.id] = f'Hole center sketch {sketch_id} is suppressed or blocked.'
                                continue
                        if HOLE_RIMS in args and (placement is not None or centers or args.get('position_references')):
                            raise ValueError('Choose only circular openings as Hole placement.')
                        rim_edges = resolve_hole_rim_edges(args, full_source, feature.input_id,
                                                           body_names.get(feature.input_id))
                        from UI.model.hole_round_limit import resolve_hole_limit, uses_round_hole_limit

                        target = None
                        round_limit = uses_round_hole_limit(args)
                        uses_planar_hole_options(args)
                        if selection := args.get('depth_target'):
                            target_id = selection.get('feature_id')
                            if target_id is not None:
                                if target_id == feature.id or target_id not in seen:
                                    raise ValueError('The hole depth limit is missing or comes later in the timeline.')
                                if target_id in blocked:
                                    blocked[feature.id] = f'Hole depth limit {target_id} is suppressed or blocked.'
                                    continue
                            target = resolve_hole_limit(selection, full_source, feature.input_id,
                                                        body_names.get(feature.input_id), results,
                                                        exact_round=round_limit)
                        offsets = number(args.get('offset_u', 0)), number(args.get('offset_v', 0))
                        references = args.get('position_references', [])
                        if references or CIRCULAR_HOLE_BRANCH in args:
                            if placement is not None or centers or not isinstance(references, list) or len(references) > 2 or any(
                                    not isinstance(record, dict) for record in references):
                                raise ValueError('Invalid Hole position references.')
                            circular_hole_archive_used(args)
                            edges = full_source.edges()
                            names = body_names.get(feature.input_id)
                            dimensions = [(edges[resolve_hole_reference(record.get('edge'), full_source,
                                                                        feature.input_id, names)],
                                           number(record['distance'])) for record in references]
                            offsets = hole_reference_offsets(source.faces()[indices[0]], offsets, dimensions,
                                                             branch=args.get(CIRCULAR_HOLE_BRANCH))
                        drill_point = args.get('drill_point', 'flat')
                        tip_angle = number(args.get('tip_angle', DEFAULT_HOLE_TIP_ANGLE)) if drill_point == 'angle' else DEFAULT_HOLE_TIP_ANGLE
                        clearance, taper_tap = args.get('clearance'), args.get('taper_tap')
                        if 'clearance' in args and clearance is None:
                            raise ValueError('Select a clearance standard, size and fit.')
                        if 'taper_tap' in args and taper_tap is None:
                            raise ValueError('Select an NPT taper tap size.')
                        if 'modeled_taper' in args and args['modeled_taper'] is not True:
                            raise ValueError('Invalid modeled NPT settings.')
                        diameter = 0. if clearance is not None or taper_tap is not None else number(args['diameter'])
                        taper_length = number(value) if (value := args.get('taper_length')) is not None else None
                        dimensions = (diameter, number(args['depth']), *offsets, bool(args.get('through_all', False)))
                        from UI.model.tapped_hole import TAP_SPAN, resolve_tap_span
                        from UI.model.thread_classes import validate_class_recipe

                        tap_span = resolve_tap_span(args[TAP_SPAN], number) if TAP_SPAN in args else None
                        thread_walls = []
                        options = dict(kind=args.get('hole_kind', 'simple'), head_diameter=number(args.get('head_diameter', 0)),
                                       head_depth=number(args.get('head_depth', 0)), head_angle=number(args.get('head_angle', 90)),
                                       locations=hole_locations(results, centers), flip=bool(args.get('flip', False)), target=target,
                                       designation=args.get('designation'), tolerance=args.get('tolerance'),
                                       thread_class_profile=validate_class_recipe(args, hole=True),
                                       modeled=bool(args.get('modeled', True)), left=bool(args.get('left')),
                                       drill_point=drill_point, tip_angle=tip_angle, clearance=clearance,
                                       taper_tap=taper_tap, taper_length=taper_length,
                                       modeled_taper=args.get('modeled_taper',False),
                                       tap_standard=args.get('tap_standard', 'iso_metric'), thread_walls=thread_walls,
                                       tap_span=tap_span, rim_edges=rim_edges,
                                       finite_hole_end=args.get(FINITE_HOLE_END, False),
                                       hole_end_clearance=number(args.get(HOLE_END_CLEARANCE, 0.)))
                        if HOLE_BODY_SCOPE in args:
                            from UI.model.surface_operations import _build_holes

                            if body_index is not None:
                                raise ValueError('Choose reviewed bodies instead of a legacy Hole body reference.')
                            names = body_names.get(feature.input_id)
                            scopes = hole_target_indices(args[HOLE_BODY_SCOPE], names, source)
                            if placement is None:
                                placement = source.faces()[indices[0]]
                            built_hole = _build_holes(source, placement, *dimensions, **options, scoped_indices=scopes)
                            if set(built_hole.touched) != set(scopes):
                                raise ValueError('The Hole no longer cuts all reviewed bodies. Review the objects to cut.')
                            result, extrusion_origins = built_hole.shape, built_hole.source_indices
                            reviewed_touched[feature.id] = tuple(names[i] for i in built_hole.touched)
                        else:
                            result = hole_at_face_center(source, indices[0], *dimensions, **options)
                        if thread_walls:
                            drilled_threads[feature.id] = tuple(thread_walls)
                elif feature.kind == 'plastic_screw_boss':
                    from UI.model.plastic_screw_boss import rebuild_screw_boss

                    if feature.input_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('Screw Boss must modify the active solid at this Timeline position.')
                    result = rebuild_screw_boss(source, args, feature.input_id, body_names.get(feature.input_id), number)
                elif feature.kind == 'combine':
                    from UI.model.combine_bodies import rebuild_combine
                    from UI.model.combine_body_batch import COMBINE_BODY_BATCH, rebuild_combine_batch
                    from UI.model.combine_body_groups import COMBINE_BODY_GROUPS, review_combine_groups
                    from UI.model.component_combine_multi import COMPONENT_COMBINE_MULTI, rebuild_component_combine_multi
                    from UI.model.component_combine_scope import COMPONENT_COMBINE_SCOPE, rebuild_component_combine

                    names = body_names.get(feature.input_id, ())
                    if COMPONENT_COMBINE_SCOPE in args or COMPONENT_COMBINE_MULTI in args:
                        if source is None or feature.input_id != FeatureGraph._solid_id(features, results, index):
                            raise ValueError('Component Combine must use the active body state at this Timeline position.')
                        rebuild = (rebuild_component_combine_multi if COMPONENT_COMBINE_MULTI in args
                                   else rebuild_component_combine)
                        scoped = rebuild(features[:index], results, source, names, args)
                        result, reviewed_pattern_names = scoped.shape, scoped.body_names
                        reviewed_touched[feature.id] = scoped.touched
                    elif COMBINE_BODY_BATCH in args or COMBINE_BODY_GROUPS in args:
                        if source is None or feature.input_id != FeatureGraph._solid_id(features, results, index):
                            raise ValueError('Reviewed Combine must use the active body state at this Timeline position.')
                        if COMBINE_BODY_GROUPS in args:
                            if set(args) != {COMBINE_BODY_GROUPS}:
                                raise ValueError('Grouped Combine does not mix group and top-level tool settings.')
                            batch = review_combine_groups(source, names, args[COMBINE_BODY_GROUPS])
                        else:
                            batch = rebuild_combine_batch(source, args, names)
                        result, reviewed_pattern_names = batch.shape, batch.body_names
                        reviewed_touched[feature.id] = batch.touched
                    else:
                        result = rebuild_combine(source, args, names)
                elif feature.kind in ('replace_face', 'delete_face_heal', 'move_planar_faces'):
                    from UI.model.face_edit_feature import rebuild_face_edit, replacement_dependencies

                    if feature.input_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('The face edit must use the active body state at this Timeline position.')
                    tool_ids = replacement_dependencies(args)
                    if any(tool_id == feature.id or tool_id not in seen for tool_id in tool_ids):
                        raise ValueError('The replacement surface is missing or occurs later in the timeline.')
                    unavailable = next((tool_id for tool_id in tool_ids if tool_id not in results), None)
                    if unavailable is not None:
                        blocked[feature.id] = f'Replacement surface {unavailable} is suppressed or blocked.'
                        continue
                    names = body_names.get(feature.input_id, ())
                    result, touched = rebuild_face_edit(feature.kind, args, source, feature.input_id, names, results, number)
                    reviewed_touched[feature.id] = tuple(names[i] for i in touched)
                elif feature.kind == 'boundary_fill':
                    from UI.model.boundary_fill_feature import boundary_tool_dependencies, rebuild_boundary_fill

                    if args.get('base_id') != feature.input_id or feature.input_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('Boundary Fill must use the active body state at this Timeline position.')
                    tool_ids = boundary_tool_dependencies(args)
                    if any(tool_id == feature.id or tool_id not in seen for tool_id in tool_ids):
                        raise ValueError('A Boundary Fill tool is missing or occurs later in the timeline.')
                    unavailable = next((tool_id for tool_id in tool_ids if tool_id not in results), None)
                    if unavailable is not None:
                        blocked[feature.id] = f'Boundary Fill tool {unavailable} is suppressed or blocked.'
                        continue
                    names = body_names.get(feature.input_id, ())
                    partition = rebuild_boundary_fill(source, args, feature.input_id, names, results, number)
                    result, extrusion_origins = partition.shape, partition.origins
                    if partition.affected_indices:
                        reviewed_touched[feature.id] = tuple(names[i] for i in partition.affected_indices)
                elif feature.kind == 'split_body' and 'component_split_scope' in args:
                    from UI.model.component_split_scope import rebuild_component_split, validate_component_split

                    if source is None or feature.input_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('Component Split Body must use the active body state at this Timeline position.')
                    record = validate_component_split(args)
                    tool_id = args['plane'].get('feature_id')
                    requirements = {record['component'], *([tool_id] if tool_id is not None else [])}
                    if requirements - seen:
                        raise ValueError('A reviewed component Split Body owner or plane is unavailable.')
                    if requirements - results.keys():
                        blocked[feature.id] = 'A reviewed component Split Body owner or plane is suppressed.'
                        continue
                    names = body_names.get(feature.input_id, ())
                    result, reviewed_pattern_names, reviewed_touched[feature.id] = rebuild_component_split(
                        feature, args, features[:index], results, source, names, number)
                elif feature.kind == 'split_body' and 'split_supports' in args:
                    from UI.model.split_body_mixed import mixed_split_dependencies, rebuild_mixed_split
                    from UI.model.split_body_mixed_batch import mixed_batch_used, rebuild_mixed_batch
                    from UI.model.split_body_native_partition import native_review_used, rebuild_native_split

                    if source is None or feature.input_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('A mixed Split Body must use the active source at its Timeline position.')
                    tool_ids = set(mixed_split_dependencies(args))
                    if feature.id in tool_ids or tool_ids - seen:
                        raise ValueError('A mixed splitting tool is missing or comes later in the timeline.')
                    if tool_ids - results.keys():
                        blocked[feature.id] = 'A mixed splitting tool is suppressed or blocked.'
                        continue
                    names = body_names.get(feature.input_id, ())
                    rebuild = (rebuild_native_split if native_review_used(args) else
                               rebuild_mixed_batch if mixed_batch_used(args) else rebuild_mixed_split)
                    partition, result, selected = rebuild(source, feature.input_id, names, args, results, number)
                    reviewed_pattern_names = partition.body_names(names, feature.id, selected)
                elif feature.kind == 'split_body' and 'split_planes' in args:
                    from UI.model.component_split_planes import (
                        COMPONENT_SPLIT_PLANES, rebuild_component_split_planes, validate_component_split_planes,
                    )
                    from UI.model.split_body_planes import (
                        rebuild_plane_partition, root_surface_plane_allowed, split_plane_dependencies, surface_split_tool_ids,
                    )

                    if source is None or feature.input_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('Split Body by Planes must use the active source at this Timeline position.')
                    scoped = validate_component_split_planes(args) if COMPONENT_SPLIT_PLANES in args else None
                    tool_ids = set(split_plane_dependencies(args))
                    if scoped is not None:
                        tool_ids.add(scoped['component'])
                    if feature.id in tool_ids or tool_ids - seen:
                        raise ValueError('A splitting plane is unavailable or occurs later in the timeline.')
                    if tool_ids - results.keys():
                        blocked[feature.id] = 'A splitting plane is suppressed or blocked.'
                        continue
                    names = body_names.get(feature.input_id, ())
                    surface_ids = surface_split_tool_ids(args)
                    if surface_ids and (scoped is not None or any(
                            not root_surface_plane_allowed(features[:index], key) for key in surface_ids)):
                        raise ValueError('Independent planar surface tools must belong to the root model.')
                    if scoped is not None:
                        result, reviewed_pattern_names, reviewed_touched[feature.id] = rebuild_component_split_planes(
                            feature, args, features[:index], results, source, names, number)
                    else:
                        partition = rebuild_plane_partition(source, feature.input_id, names, args, results, number)
                        result = partition.shape
                        reviewed_pattern_names = partition.body_names(names, feature.id)
                elif feature.kind == 'split_body' and 'surface_tool' in args:
                    from UI.model.split_body_surface import split_body_with_surface, split_tool_geometry
                    from UI.model.hinged_split_tool import hinged_single_tool_used

                    if (source is None or not hasattr(source, 'solids') or 'plane' in args
                            or feature.input_id != FeatureGraph._solid_id(features, results, index)):
                        raise ValueError('Split Body needs the active solid input and one surface tool.')
                    surface_tool = args['surface_tool']
                    surface_id = surface_tool.get('feature_id') if isinstance(surface_tool, dict) else None
                    if surface_id is not None:
                        if not isinstance(surface_id, str) or surface_id == feature.id or surface_id not in seen:
                            raise ValueError('The splitting surface is missing or occurs later in the timeline.')
                        if surface_id not in results:
                            blocked[feature.id] = f'Splitting surface {surface_id} is suppressed or blocked.'
                            continue
                    names = body_names.get(feature.input_id, ())
                    target = resolve_solid_body_reference(args['target'], source.solids(), names)
                    tool = split_tool_geometry(surface_tool, source, feature.input_id, names, results)
                    if 'analytic_tool' in args and args['analytic_tool'] is not True:
                        raise ValueError('Invalid stored analytic splitting tool mode.')
                    if 'toroidal_tool' in args and args['toroidal_tool'] is not True:
                        raise ValueError('Invalid stored toroidal splitting tool mode.')
                    from UI.model.generated_split_tool import GENERATED_SPLIT_TOOL, HOLED_SPLINE_SPLIT_TOOL, SPLINE_RANGE_SPLIT_TOOL
                    if any(key in args and args[key] is not True
                           for key in (GENERATED_SPLIT_TOOL, SPLINE_RANGE_SPLIT_TOOL, HOLED_SPLINE_SPLIT_TOOL)):
                        raise ValueError('Invalid stored native splitting tool mode.')
                    result = split_body_with_surface(source, target, tool, extend=args.get('extend_tool', False),
                                                     analytic_tool=args.get('analytic_tool', False),
                                                     toroidal_tool=args.get('toroidal_tool', False),
                                                     generated_tool=args.get(GENERATED_SPLIT_TOOL,False),
                                                     spline_range_tool=args.get(SPLINE_RANGE_SPLIT_TOOL, False),
                                                     holed_spline_tool=args.get(HOLED_SPLINE_SPLIT_TOOL, False),
                                                     hinged_sheet_tool=hinged_single_tool_used(args))
                elif feature.kind == 'split_body':
                    from UI.model.hinged_split_tool import hinged_single_tool_used
                    from UI.model.split_body import split_body, splitting_plane

                    hinged_single_tool_used(args)

                    if source is None or not hasattr(source, 'solids'):
                        raise ValueError('Split Body requires a solid.')
                    plane_ref = args['plane']
                    plane_id = plane_ref.get('feature_id')
                    if plane_id is not None:
                        if plane_id == feature.id or plane_id not in seen:
                            raise ValueError('The splitting plane is missing or comes later in the timeline.')
                        if plane_id not in results:
                            blocked[feature.id] = f'Splitting plane {plane_id} is suppressed or blocked.'
                            continue
                    names = body_names.get(feature.input_id, ())
                    target = resolve_solid_body_reference(args['target'], source.solids(), names)
                    plane = splitting_plane(plane_ref, number(args.get('offset', 0)), source,
                                            feature.input_id, names, results)
                    result = split_body(source, target, plane)
                elif feature.kind == 'split_face':
                    from UI.model.split_face import split_face, split_face_selections, split_face_tools
                    from UI.model.split_face_groups import SPLIT_FACE_GROUPS, group_dependencies, review_split_face_groups

                    from types import SimpleNamespace
                    from UI.model.component_split_face_scope import (
                        COMPONENT_SPLIT_FACE, certify_component_split_face, read_component_split_face,
                        review_component_split_face, split_face_recipes,
                    )

                    scoped = None
                    names = body_names.get(feature.input_id, ())
                    if COMPONENT_SPLIT_FACE in args:
                        if source is None or feature.input_id != FeatureGraph._solid_id(features, results, index):
                            raise ValueError('Component Split Face must use the active body state at this Timeline position.')
                        record, recipe = read_component_split_face(args)
                        requires = {record['component']}
                        for row in split_face_recipes(recipe):
                            if not isinstance(row, dict):
                                raise ValueError('Invalid reviewed component Split Face group.')
                            requires.update(tool['feature_id'] for tool in split_face_tools(row) if 'feature_id' in tool)
                            if isinstance(direction := row.get('split_axis'), dict) and 'feature_id' in direction:
                                requires.add(direction['feature_id'])
                        if any(not isinstance(key, str) or key == feature.id or key not in seen for key in requires):
                            raise ValueError('A scoped splitting tool is missing or comes later in the timeline.')
                        if requires - results.keys():
                            blocked[feature.id] = 'A scoped splitting tool or component owner is suppressed.'
                            continue
                        prior = features[:index]
                        prefix = SimpleNamespace(features=prior, results=results,
                                                 feature_step={step.id: step for step in prior}.get)
                        scoped, args = review_component_split_face(prefix, source, feature.input_id, names, args)
                    if SPLIT_FACE_GROUPS in args:
                        if set(args) != {SPLIT_FACE_GROUPS}:
                            raise ValueError('Grouped Split Face does not mix group and top-level tool settings.')
                        tool_ids = set(group_dependencies(args))
                        if feature.id in tool_ids or tool_ids - seen:
                            raise ValueError('A grouped splitting tool is missing or comes later in the timeline.')
                        if tool_ids - results.keys():
                            blocked[feature.id] = 'A grouped splitting tool is suppressed or blocked.'
                            continue
                        result, _ = review_split_face_groups(source, feature.input_id, body_names.get(feature.input_id),
                                                             args[SPLIT_FACE_GROUPS], results, number=number)
                    else:
                        tools = split_face_tools(args)
                        tool_ids = [tool['feature_id'] for tool in tools if 'feature_id' in tool]
                        if isinstance(axis := args.get('split_axis'), dict) and 'feature_id' in axis:
                            tool_ids.append(axis['feature_id'])
                        if any(not isinstance(tool_id, str) or tool_id == feature.id or tool_id not in seen
                               for tool_id in tool_ids):
                            raise ValueError('A splitting tool is missing or comes later in the timeline.')
                        unavailable = next((tool_id for tool_id in tool_ids if tool_id not in results), None)
                        if unavailable is not None:
                            blocked[feature.id] = f'Splitting tool {unavailable} is suppressed or blocked.'
                            continue
                        if 'analytic_closest' in args and args['analytic_closest'] is not True:
                            raise ValueError('Invalid stored analytic closest-point split mode.')
                        from UI.model.split_face_projected_edges import CLIP_AXIAL_SPLIT, CLIP_PLANAR_SPLIT, EXTENDED_ROUND_SPLIT
                        from UI.model.cone_line_projection import CONE_VECTOR_SPLIT
                        from UI.model.generated_split_projection import GENERATED_VECTOR_SPLIT,GENERATED_CLOSEST_SPLIT
                        from UI.model.spline_iso_vector import (
                            CONIC_SPLINE_CHARTS, CONIC_SPLINE_SPLIT, CURVES_SPLINE_OPENINGS_CHARTS,
                            CURVES_SPLINE_OPENINGS_SPLIT, RATIONAL_SPLINE_SPLIT, SPLINE_ISO_SPLIT,
                            WEIGHTED_SPLINE_SPLIT,
                        )
                        from UI.model.split_face_round_curves import (
                            CLOSEST_ROUND_CURVES_SPLIT, EQUATORIAL_SPLINE_SPLIT, MERIDIAN_SPLINE_SPLIT, CENTRAL_CONIC_SPHERE_SPLIT,
                        )
                        from UI.model.split_face_spherical_conic_trim import TRIMMED_CONIC_SPHERE_SPLIT
                        from UI.model.split_face_projected_edges import PLANAR_NATIVE_CONIC_SPLIT
                        from UI.model.split_face_complete_surface import COMPLETE_SURFACE_SPLIT

                        projected_options = (
                            EXTENDED_ROUND_SPLIT, CLIP_PLANAR_SPLIT, CLIP_AXIAL_SPLIT, CLOSEST_ROUND_CURVES_SPLIT,
                            GENERATED_VECTOR_SPLIT, GENERATED_CLOSEST_SPLIT, SPLINE_ISO_SPLIT, RATIONAL_SPLINE_SPLIT,
                            MERIDIAN_SPLINE_SPLIT, EQUATORIAL_SPLINE_SPLIT, WEIGHTED_SPLINE_SPLIT, CENTRAL_CONIC_SPHERE_SPLIT,
                            TRIMMED_CONIC_SPHERE_SPLIT, PLANAR_NATIVE_CONIC_SPLIT,
                        )
                        if (any(key in args and args[key] is not True
                                for key in ('split_projected_edges', 'split_reverse_vector', CONE_VECTOR_SPLIT,
                                            COMPLETE_SURFACE_SPLIT, *projected_options))
                                or any(key in args for key in projected_options) and not args.get('split_projected_edges')
                                or CONIC_SPLINE_SPLIT in args and args[CONIC_SPLINE_SPLIT] not in CONIC_SPLINE_CHARTS
                                or CURVES_SPLINE_OPENINGS_SPLIT in args
                                and args[CURVES_SPLINE_OPENINGS_SPLIT] not in CURVES_SPLINE_OPENINGS_CHARTS):
                            raise ValueError('Invalid stored projected-edge Split Face settings.')
                        result, _ = split_face(source, split_face_selections(args), tools, source_id=feature.input_id,
                                               names=body_names.get(feature.input_id), results=results,
                                               projection=args.get('split_projection', 'sketch_normal'),
                                               axis_selection=args.get('split_axis'),
                                               analytic_closest=args.get('analytic_closest', False),
                                               exact_projected=args.get('split_projected_edges', False),
                                               reverse_vector=args.get('split_reverse_vector', False),
                                               extended_projected=args.get(EXTENDED_ROUND_SPLIT, False),
                                               clip_planar=args.get(CLIP_PLANAR_SPLIT, False),
                                               clip_axial=args.get(CLIP_AXIAL_SPLIT, False), number=number,
                                               cone_lines=args.get(CONE_VECTOR_SPLIT,False),
                                               closest_round_curves=args.get(CLOSEST_ROUND_CURVES_SPLIT,False),
                                               generated_vector=args.get(GENERATED_VECTOR_SPLIT,False),
                                               generated_closest=args.get(GENERATED_CLOSEST_SPLIT,False),
                                               spline_iso_vector=args.get(SPLINE_ISO_SPLIT,False),
                                               meridian_splines=args.get(MERIDIAN_SPLINE_SPLIT, False),
                                               equatorial_splines=args.get(EQUATORIAL_SPLINE_SPLIT, False),
                                               central_conic_sphere=args.get(CENTRAL_CONIC_SPHERE_SPLIT, False),
                                               trimmed_conic_sphere=args.get(TRIMMED_CONIC_SPHERE_SPLIT, False),
                                               native_planar_conics=args.get(PLANAR_NATIVE_CONIC_SPLIT, False),
                                               complete_surface_sections=args.get(COMPLETE_SURFACE_SPLIT, False),
                                               rational_spline_vector=args.get(RATIONAL_SPLINE_SPLIT, False),
                                               weighted_spline_vector=args.get(WEIGHTED_SPLINE_SPLIT, False),
                                               conic_spline_chart=args.get(CONIC_SPLINE_SPLIT),
                                               opened_spline_chart=args.get(CURVES_SPLINE_OPENINGS_SPLIT))
                    if scoped is not None:
                        reviewed_pattern_names = names
                        reviewed_touched[feature.id] = certify_component_split_face(source, result, names, scoped)
                elif feature.kind == 'offset':
                    if source is None: raise ValueError('Offset requires an input feature.')
                    result = offset_solid(source, number(args['distance']))
                elif feature.kind == 'material_mirror':
                    from UI.model.entity_mirror import apply_material_mirror, validate_root_mirror_surface

                    if source is None or feature.input_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('Mirror must use the active body state at this Timeline position.')
                    deps = feature_dependencies(feature)
                    if feature.id in deps or deps - seen:
                        raise ValueError('A reviewed face, operation, baseline or mirror plane is missing or comes later.')
                    if deps - results.keys():
                        blocked[feature.id] = 'A mirror seed or plane is suppressed or blocked.'
                        continue
                    validate_root_mirror_surface(args, features[:index])
                    result, reviewed_pattern_names, touched = apply_material_mirror(
                        feature.id, source, feature.input_id, args, features[:index], results, body_names, number)
                    reviewed_touched[feature.id] = touched
                elif feature.kind == 'face_pattern':
                    from UI.model.native_face_pattern import face_pattern_dependencies, rebuild_face_pattern

                    if feature.input_id != FeatureGraph._solid_id(features, results, index) or body_index is not None:
                        raise ValueError('Face Pattern must use the active body state at this Timeline position.')
                    tool_ids = face_pattern_dependencies(args)
                    if any(key == feature.id or key not in seen for key in tool_ids):
                        raise ValueError('The pattern axis or path is missing or comes later in the timeline.')
                    unavailable = next((key for key in tool_ids if key not in results), None)
                    if unavailable is not None:
                        blocked[feature.id] = f'Pattern reference {unavailable} is suppressed or blocked.'
                        continue
                    names = body_names.get(feature.input_id, ())
                    result, touched = rebuild_face_pattern(source, feature.input_id, names, args, results, number, count)
                    reviewed_touched[feature.id] = (names[touched],)
                elif feature.kind == 'feature_pattern' and 'ordered_pattern' in args:
                    from UI.model.ordered_feature_pattern import ordered_dependencies, rebuild_ordered_pattern

                    if set(args) != {'ordered_pattern'} or source is None or feature.input_id != FeatureGraph._solid_id(
                            features, results, index):
                        raise ValueError('Ordered Feature Pattern must use the active body state at this Timeline position.')
                    spec = args['ordered_pattern']
                    ids = ordered_dependencies(spec)
                    if feature.id in ids or ids - seen:
                        raise ValueError('A selected operation, baseline or layout reference is missing or comes later.')
                    if ids - results.keys():
                        blocked[feature.id] = 'A selected operation, baseline or pattern reference is suppressed or blocked.'
                        continue
                    result, touched = rebuild_ordered_pattern(source, feature.input_id, spec, features[:index], results,
                                                              body_names, number, count)
                    reviewed_pattern_names = body_names[feature.input_id]
                    reviewed_touched[feature.id] = (reviewed_pattern_names[touched],)
                elif feature.kind == 'feature_pattern':
                    from UI.model.feature_pattern import pattern_feature
                    seed, before = args['seed_id'], args.get('before_id')
                    ids = {seed, before} - {None}
                    if feature.id in ids or ids - seen:
                        raise ValueError('Pattern seed is missing or comes later in the timeline.')
                    if ids - results.keys():
                        blocked[feature.id] = 'The pattern seed or its baseline is suppressed or blocked.'
                        continue
                    result = pattern_feature(source, results[seed], results.get(before), args, number, count)
                elif feature.kind == 'emboss' and 'native_emboss' in args:
                    from UI.model.native_emboss import rebuild_emboss

                    if set(args) != {'native_emboss'} or source is None or feature.input_id != FeatureGraph._solid_id(
                            features, results, index):
                        raise ValueError('Native Emboss must use the active body state at this Timeline position.')
                    deps = feature_dependencies(feature)
                    if feature.id in deps or deps - seen:
                        raise ValueError('The emboss profile or support is missing or comes later in the timeline.')
                    if deps - results.keys():
                        blocked[feature.id] = 'An emboss profile or support is suppressed or blocked.'
                        continue
                    reviewed_pattern_names = body_names[feature.input_id]
                    embossed = rebuild_emboss(source, feature.input_id, args['native_emboss'], results,
                                               reviewed_pattern_names, number)
                    result = embossed.shape
                    reviewed_touched[feature.id] = (embossed.target,)
                elif feature.kind == 'press_pull' and 'offset_face_sets' in args:
                    from UI.model.offset_face_sets import rebuild_offset_sets

                    if source is None or feature.input_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('Independent offsets need the active solid input at this Timeline position.')
                    names = body_names.get(feature.input_id, ())
                    result, touched = rebuild_offset_sets(source, args, feature.input_id, names, number)
                    reviewed_touched[feature.id] = tuple(names[i] for i in touched)
                    from UI.model.advanced_solid_offsets import ADVANCED_SOLID_OFFSETS

                    if ADVANCED_SOLID_OFFSETS in args:
                        reviewed_pattern_names = names
                elif feature.kind == 'press_pull' and 'exact_face_offset' in args:
                    from UI.model.exact_face_offset import rebuild_exact_offset

                    if source is None or feature.input_id != FeatureGraph._solid_id(features, results, index):
                        raise ValueError('Exact Offset Face needs the active solid input at this Timeline position.')
                    names = body_names.get(feature.input_id, ())
                    result, touched = rebuild_exact_offset(source, args, feature.input_id, names, number)
                    reviewed_touched[feature.id] = tuple(names[i] for i in touched)
                elif feature.kind in ('press_pull', 'draft', 'thread', 'emboss', 'rib', 'web'):
                    from UI.model.solid_details import rebuild_detail
                    dependencies = {ref[0] for ref in args.get('curves', ())}
                    dependencies.update(ref['sketch_id'] for ref in args.get('profiles', ()))
                    from UI.model.thread_stations import THREAD_STATION_KEYS, uses_thread_stations

                    if feature.kind == 'thread':
                        uses_thread_stations(args)
                    for key in ('neutral', 'pull', 'parting_tool', 'pull_axis', *THREAD_STATION_KEYS):
                        if (ref := args.get(key)) and ref.get('feature_id'):
                            dependencies.add(ref['feature_id'])
                    if feature.id in dependencies or dependencies - seen:
                        raise ValueError('An operation source is missing or comes later in the timeline.')
                    if dependencies - results.keys():
                        blocked[feature.id] = 'An operation source is suppressed or blocked.'
                        continue
                    if feature.kind in ('rib', 'web') and 'reinforcement' in args:
                        from UI.model.reinforcement import rebuild_reinforcement

                        if feature.input_id != FeatureGraph._solid_id(features, results, index):
                            raise ValueError('The reinforcement must use the active body state at this Timeline position.')
                        names = body_names.get(feature.input_id, ())
                        rib = rebuild_reinforcement(feature.kind, args, source, results, names, number)
                        result, extrusion_origins = rib.shape, rib.origins
                        if rib.target_index is not None:
                            reviewed_touched[feature.id] = (names[rib.target_index],)
                    else:
                        result = rebuild_detail(feature.kind, args, source, feature.input_id, results,
                                                body_names.get(feature.input_id), number)
                        if feature.kind == 'thread' and args.get('thread_face_set'):
                            if body_index is not None or len(result.solids()) != len(source.solids()):
                                raise ValueError('A thread set must preserve the selected body ordering.')
                else:
                    raise ValueError(f'Unsupported feature type: {feature.kind}')
                if body_index is not None:
                    result = apply_to_body(full_source, body_index, lambda _body: result)
                if feature.kind == 'planar_sketch':
                    from UI.model.sketch_dimensions import DIMENSION_NAMES, measure_dimension
                    for dimension in args.get('constraints', []):
                        if 'parameter_name' not in dimension:
                            continue
                        name = dimension['parameter_name']
                        if (not isinstance(name, str) or not name.isidentifier() or name.startswith('_')
                                or keyword.iskeyword(name) or len(name) > 64):
                            raise ValueError('Enter an identifier of up to 64 characters for the reference dimension.')
                        if not dimension.get('driven') or dimension.get('kind') not in DIMENSION_NAMES:
                            raise ValueError('Only a reference dimension can publish a measurement.')
                        if name in values or name in text_parameters:
                            raise ValueError(f'The parameter name {name} is already in use.')
                        values[name] = measure_dimension(dimension, result.constraint_status)
                        measurements.setdefault(feature.id, {})[name] = values[name]
                from UI.model.body_lineage import body_names_for_feature
                body_names[feature.id] = (reviewed_pattern_names if reviewed_pattern_names is not None else
                                          body_names_for_feature(feature, result, results, body_names, values,
                                                                 extrusion_origins=extrusion_origins, stitch_anchors=stitch_anchors))
                if active_links and (stops_solid_history(feature) or
                                     hasattr(result, 'solids') and result.solids()):
                    prior_key = FeatureGraph._solid_id(features, results, index)
                    guard_linked_geometry(active_links, results.get(prior_key), body_names.get(prior_key, ()),
                                          result, body_names[feature.id], feature=feature)
                if feature.id in exports_by_id:
                    model_dimension_values[feature.id] = {
                        alias: dimension_quantity(field, typed_scope)
                        for alias, field in exports_by_id[feature.id].items()}
            except HealStopped:
                raise
            except Exception as exc:
                failed = True
                if feature.id in replay_ids:
                    # A failed operation may already have published measurements or
                    # body metadata. No later operation may observe partial output.
                    for name in measurements.pop(feature.id, {}):
                        values.pop(name)
                    for output in (body_names, link_issues, reviewed_touched, model_dimension_values,
                                   drilled_threads, fillet_patch_groups):
                        output.pop(feature.id, None)
                    blocked[feature.id] = replay_errors[feature.id] = str(exc).strip() or type(exc).__name__
                    continue
                failure = RebuildError(f'{feature.name}: {exc}', feature.id)
                failure.proposed = features, parameters
                failure._replay_ids = replay_ids
                raise failure from exc
            finally:
                if timings is not None:
                    status = 'failed' if failed else 'blocked' if feature.id in blocked else 'computed'
                    record_feature_timing(timings, feature, started, status)
            results[feature.id] = result
            if feature.kind in (LINKED_KIND, EXTERNAL_KIND, COMPONENT_MIRROR_KIND):
                active_links.append(feature)
        return (results, blocked, replay_errors, body_names, link_issues, measurements, reviewed_touched,
                model_dimension_values, drilled_threads, fillet_patch_groups)

    def _retry_ids(self, features):
        """A rename or a pause keeps a pending operation. A new recipe must validate."""
        if not self._pending_replay:
            return frozenset()
        pending = {item.id: item for item in self._features if item.id in self._pending_replay}
        return {item.id for item in features if (old := pending.get(item.id)) is not None
                and replace(item, name=old.name, suppressed=old.suppressed) == old}

    def _evaluate(self, features, parameters, previous, replay_ids=None):
        self._validate_design_features(features)
        if replay_ids is None:
            replay_ids = (previous or self)._retry_ids(features)
        (self.results, self.blocked, self.replay_errors, self.body_names, self.link_issues,
         self.measurements, self.reviewed_touched, self.model_dimension_values,
         self.drilled_threads, self.fillet_patch_groups) = self._build(
            features, parameters, previous, replay_ids=replay_ids)
        self._features, self._parameters = features, parameters
        self._evaluation_token = object()
        # A dependency may have prevented evaluation altogether. Retain the
        # right to retry that saved operation until it actually builds.
        self._pending_replay = frozenset(self.blocked).intersection(replay_ids)

    def rebuild(self, *, previous=None):
        self._evaluate(self.features, self.parameters, previous)
        return self.results

    def _commit(self, features, parameters):
        self._evaluate(tuple(deepcopy(features)), self._parameters.with_expressions(parameters), self)

    def to_data(self):
        from UI.model.design_intent import HYBRID_DESIGN

        data = {'version': 1, 'parameters': deepcopy(dict(self._parameters)),
                'features': [dict(id=item.id, name=item.name, kind=item.kind,
                                  parameters=deepcopy(item.parameters), input_id=item.input_id,
                                  suppressed=item.suppressed) for item in self._features]}
        if self.design_intent != HYBRID_DESIGN:
            data['design_intent'] = self.design_intent
        if annotations := self._parameters.annotations:
            data['parameter_annotations'] = annotations
        if self._body_materials:
            data['body_materials'] = deepcopy(self._body_materials)
        if self._pending_replay:
            data['replay_ids'] = sorted(self._pending_replay)
        return data

    @classmethod
    def from_data(cls, data, *, previous=None):
        from UI.model.design_intent import HYBRID_DESIGN, validate_design_intent

        if not isinstance(data, dict) or data.get('version') != 1:
            raise ValueError('Unsupported feature graph format.')
        features, parameters = data.get('features'), data.get('parameters')
        if not isinstance(features, list) or len(features) > 1000 or not isinstance(parameters, dict) or len(parameters) > 1000:
            raise ValueError('Invalid feature graph.')
        items = []
        for value in features:
            if not isinstance(value, dict) or set(value) != {'id', 'name', 'kind', 'parameters', 'input_id', 'suppressed'}:
                raise ValueError('Invalid feature entry.')
            if (not isinstance(value['id'], str) or not value['id'] or len(value['id']) > 128 or
                not isinstance(value['name'], str) or not value['name'].strip() or len(value['name']) > 128 or
                not isinstance(value['kind'], str) or len(value['kind']) > 128 or
                not isinstance(value['parameters'], dict) or type(value['suppressed']) is not bool or
                (value['input_id'] is not None and not isinstance(value['input_id'], str))):
                raise ValueError('Invalid feature data.')
            items.append(Feature(**deepcopy(value)))
        materials = validate_body_materials(data.get('body_materials', {}))
        intent = validate_design_intent(data.get('design_intent', HYBRID_DESIGN))
        replay = data.get('replay_ids', [])
        if (not isinstance(replay, list) or len(replay) > len(items)
                or not all(isinstance(key, str) for key in replay) or len(set(replay)) != len(replay)
                or set(replay) - {item.id for item in items}):
            raise ValueError('Invalid history replay identifiers.')
        graph = cls(items, ParameterExpressions(parameters, data.get('parameter_annotations', {})),
                    previous=previous, design_intent=intent, _replay_ids=frozenset(replay))
        graph._body_materials = materials
        return graph

    def set_parameters(self, parameters):
        self._commit(self.features, parameters)

    def edit(self, feature_id, **changes):
        if not changes or set(changes) - {'name', 'parameters', 'input_id', 'suppressed'}:
            raise ValueError('Unsupported feature changes.')
        if not any(feature.id == feature_id for feature in self.features):
            raise ValueError('Feature does not exist.')
        if 'name' in changes and (not isinstance(changes['name'], str) or not changes['name'].strip()):
            raise ValueError('Feature name must not be empty.')
        features = tuple(replace(feature, **changes) if feature.id == feature_id else feature
                         for feature in self._features)
        if changes.keys() == {'name'}:
            self._features = features
            self._evaluation_token = object()
        else:
            self._commit(features, self.parameters)

    def with_suppression(self, feature_ids, suppressed):
        """Return one rebuilt graph, changing only the explicitly selected flags."""
        if type(suppressed) is not bool:
            raise ValueError('Suppression requires a boolean state.')
        ids = set(feature_ids)
        if not ids.issubset({feature.id for feature in self._features}):
            raise ValueError('A selected feature no longer exists.')
        features = tuple(replace(feature, suppressed=suppressed)
                         if feature.id in ids and feature.suppressed != suppressed else feature
                         for feature in self._features)
        if features == self._features:
            return self
        return FeatureGraph(features, self._parameters, previous=self)

    def deletion_order(self, feature_id):
        """Return the target and all features that depend on it, in timeline order."""
        if not any(feature.id == feature_id for feature in self._features):
            raise ValueError('The feature no longer exists.')
        removed = {feature_id}
        order = []
        for feature in self._features:
            dependencies = feature_dependencies(feature)
            if feature.id in removed or removed.intersection(dependencies):
                removed.add(feature.id)
                order.append(feature)
        return order

    def without_features(self, features):
        removed = {feature.id for feature in features}
        return FeatureGraph([feature for feature in self._features if feature.id not in removed],
                            self.parameters, previous=self)

    def body_deletion(self, index):
        source_id = self.latest_solid_id
        bodies = list(self.latest_solid.solids())
        names = self.body_names[source_id]
        name = names[index]
        if name is None:
            reference = describe_body(bodies[index])
            resolve_body_reference(reference, bodies)
            return Feature.create('Delete body', 'delete_body', {'reference': reference}, source_id), [source_id]
        related = set()
        for feature in self._features:
            args = feature.parameters
            uses_body = any(self._reference_uses_body(reference, name) for reference in geometry_references(args))
            if feature.kind == 'planar_sketch':
                uses_body |= any(link.get('body_id') == name for link in args.get('links', ()))
            if feature.kind == 'boundary_fill':
                from UI.model.boundary_fill_groups import BOUNDARY_FILL_GROUPS

                uses_body |= name in args.get('boundary_targets', ())
                uses_body |= any(tool.get('kind') == 'body' and tool.get('reference') == name
                                 for tool in args.get('boundary_tools', ()))
                uses_body |= any(name in row.get('targets',()) for row in args.get(BOUNDARY_FILL_GROUPS,())
                                 if isinstance(row,dict))
            if feature.kind in ('rib', 'web') and isinstance(options := args.get('reinforcement'), dict):
                uses_body |= options.get('target') == name
            output_names = self.body_names.get(feature.id, ())
            if output_names.count(name) == 1:
                parent_id = (args.get('base_id') if feature.kind in ('extrude', 'revolve', 'sweep', 'pipe', 'loft', 'coil', 'stitch_closed_solid', 'thicken_cylindrical_surface',
                                                                   'thicken_cylindrical_surface_symmetric', 'thicken_cylindrical_surface_cut',
                                                                   'thicken_round_surface', 'thicken_toroidal_surface', 'thicken_freeform_surface', 'thicken_polygonal_native_spline')
                             else feature.input_id)
                parent_names = self.body_names.get(parent_id, ())
                output = self.results[feature.id].solids()[output_names.index(name)]
                uses_body |= parent_names.count(name) != 1 or not output.is_same(
                    self.results[parent_id].solids()[parent_names.index(name)])
            if uses_body:
                if feature.kind in ('planar_sketch', 'datum_plane'):
                    related.update(step.id for step in self.deletion_order(feature.id))
                else:
                    related.add(feature.id)
        return Feature.create('Delete body', 'delete_body', {'body_id': name}, source_id), related

    def _reference_uses_body(self, reference, name):
        if reference.get('version') == 3:
            return reference.get('body_id') == name
        source_id = reference['feature_id']
        names = self.body_names.get(source_id, ())
        if names.count(name) != 1:
            return False
        source = self.results[source_id]
        try:
            index = resolve_reference(reference, source, source_id, body_names=names)
        except ValueError:
            return False
        kind = reference['kind']
        item = (source.faces() if kind == 'face' else source.edges())[index]
        body = source.solids()[names.index(name)]
        return any(candidate.is_same(item) for candidate in (body.faces() if kind == 'face' else body.edges()))

    def reordered_range(self, first, last, boundary):
        """Move a contiguous range in one rebuild, relative to a canonical pre-move gap."""
        features = self._features
        if (any(type(value) is not int for value in (first, last, boundary))
                or not 0 <= first <= last < len(features) or not 0 <= boundary <= len(features)):
            raise ValueError('Invalid Timeline feature range or position.')
        if first <= boundary <= last + 1:
            return self
        affected = features[min(first, boundary):max(last + 1, boundary)]
        if any(step.kind in ('component_assign', MESH_COMPONENT_POSE, *COMPONENT_PLACEMENT_KINDS, *ASSEMBLY_JOINT_KINDS) for step in affected):
            raise ValueError('Cannot move a group across a component assignment, placement or joint.')
        segment = features[first:last + 1]
        remainder = (*features[:first], *features[last + 1:])
        landing = boundary - len(segment) if boundary > last else boundary
        reordered = (*remainder[:landing], *segment, *remainder[landing:])
        old_indices = {step.id: index for index, step in enumerate(features)}
        new_indices = {step.id: index for index, step in enumerate(reordered)}
        labels = {step.id: step.name for step in features}
        for step in affected:
            for dependency in sorted(feature_dependencies(step)):
                if dependency not in old_indices or old_indices[dependency] >= old_indices[step.id]:
                    continue  # don't relabel an already unresolved legacy relationship
                if new_indices[dependency] >= new_indices[step.id]:
                    raise ValueError(f'“{step.name}” must remain after its source “{labels[dependency]}”.')
        return FeatureGraph(reordered, self._parameters, previous=self)

    def reorder(self, feature_id, position):
        features = list(self.features)
        index = next((i for i, feature in enumerate(features) if feature.id == feature_id), None)
        if index is None or type(position) is not int or not 0 <= position < len(features):
            raise ValueError('Invalid feature or position.')
        if position != index and any(item.kind in (MESH_COMPONENT_POSE, *COMPONENT_PLACEMENT_KINDS, *ASSEMBLY_JOINT_KINDS)
                                     for item in features[min(index, position):max(index, position) + 1]):
            raise ValueError('Cannot reorder across a component placement or rigid joint.')
        features.insert(position, features.pop(index))
        self._commit(features, self.parameters)
