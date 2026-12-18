"""Versioned snapshots of solid geometry and session undo/redo history."""
import io
from contextlib import contextmanager
import json
import math
import os
import tempfile
import zipfile
from pathlib import Path

import build123d as cad
from OCP.BRep import BRep_Builder
from OCP.BRepTools import BRepTools
from OCP.TopAbs import TopAbs_COMPOUND, TopAbs_COMPSOLID, TopAbs_SOLID
from OCP.TopoDS import TopoDS, TopoDS_Shape
from UI.model.derive_solid import DERIVED_KINDS
from UI.model.derive_sketch import DERIVE_SKETCH_KIND
from UI.model.timeline import validate_timeline
from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_blend import has_sketch_line_blend_manifest
from UI.model.sketch_curve_blend import has_sketch_curve_blend_manifest
from UI.model.sketch_point_curve import has_v39_sketch_constraint
from UI.model.sketch_offset_ellipse import has_v40_sketch_offset_manifest
from UI.model.sketch_corners import has_v40_sketch_corner_manifest
from UI.model.document_units import validate_units
from UI.model.surface_body import (CYLINDER_EXTEND_KIND, CYLINDER_OFFSET_KIND, POINT_PATCH_KIND, SWEEP_ARC_SURFACE_KIND, SPLIT_TRIM_SURFACE_KIND, TOLERANT_OPEN_SHELL_KIND, RESTORE_OUTER_TRIM_KIND, EXTEND_OPPOSITE_SURFACE_KIND, TWO_POINT_PATCH_KIND,
                                   has_surface_manifest)
from UI.model.project_to_surface import (CIRCULAR_CLOSEST_MODES, PARALLEL_CURVE_MODES,
                                         has_sketch_surface_projection_manifest)
from UI.model.sketch_links import has_sketch_vertex_projection_manifest
from UI.model.sketch_text_layout import has_advanced_sketch_text_manifest
from UI.model.sketch_pattern import (has_v41_sketch_pattern_manifest,
                                     has_rectangular_pattern_distribution_manifest,
                                     has_sketch_pattern_suppression_manifest)
from UI.model.closed_surface_stitch import CLOSED_STITCH_KIND
from UI.model.cylindrical_surface_thicken import (
    CYLINDRICAL_THICKEN_CUT_KIND, CYLINDRICAL_THICKEN_KIND, SYMMETRIC_CYLINDRICAL_THICKEN_KIND,
)
from UI.model.sketch_text_frame import (
    has_sketch_text_frame_alignment_manifest, has_sketch_text_frame_manifest,
)
from UI.model.appearance_palette import has_appearance_asset_manifest, has_appearance_finish_manifest
from UI.model.document_view import validate_document_view
from UI.model.face_appearance import validate_face_appearances
from UI.model.surface_analysis import has_custom_zebra_manifest, has_environment_analysis_manifest
from UI.model.sketch_fit_insert import has_sketch_fit_insert_manifest
from UI.model.sketch_fit_tangent import has_sketch_fit_end_tangent_manifest
from UI.model.sketch_fit_interior import has_interior_fit_tangent_manifest
from UI.model.sketch_fit_curvature import has_fit_curvature_manifest
from UI.model.sketch_fit_periodic import has_periodic_fit_spline_manifest
from UI.model.path_pattern import PATH_DIRECTION_PATTERN_KIND
from UI.model.body_pattern import BODY_PATTERN_KINDS, BODY_PATTERN_OPTIONS
from UI.model.canvas_image import CanvasImage, has_canvas_placement_manifest
from UI.model.construction_geometry import has_v43_construction_manifest
from UI.model.thin_tangent_chain import has_v44_thin_chain_manifest
from UI.model.extrude_cut_scope import has_v44_extrude_options
from UI.model.sketch_loft import has_v46_loft_options
from UI.model.sketch_pipe import PIPE_CLOSED_EDGE, PIPE_KIND
from UI.model.sketch_sweep import has_v45_sweep_options
from UI.model.component_graph import (AS_BUILT_JOINT_KIND, BALL_JOINT_KIND, CYLINDRICAL_JOINT_KIND, PIN_SLOT_JOINT_KIND, PLANAR_JOINT_KIND, REVOLUTE_JOINT_KIND, RIGID_GROUP_KIND, RIGID_JOINT_KIND,
                                      DETACHED_KIND, EXTERNAL_KIND, LINKED_KIND, REMOVE_KIND, REMOVE_MEMBER_KIND, SLIDER_JOINT_KIND, has_component_manifest)
from UI.model.component_placement import PLACEMENT_KIND, POSITION_SET_KIND, RIGID_POSITION_SET_KIND
from UI.model.joint_center_basis import validate_body_x
from UI.model.joint_direction import valid_direction_spec
from UI.model.rigid_joint import (JOINT_TARGET_ANGLE, JOINT_TARGET_KEYS, JOINT_TARGET_OFFSET,
                                  as_built_arguments, ball_arguments, cylindrical_arguments, pin_slot_arguments, planar_arguments, rigid_group_arguments,
                                  revolute_arguments, slider_arguments, validate_joint_target)
from UI.model.joint_origin import (JOINT_ADJUSTMENT_KEYS, JOINT_BETWEEN_FACES, JOINT_BODY_X, JOINT_CENTER_KINDS,
                                   JOINT_DIRECTION, JOINT_EDGE_INTERSECTION, JOINT_ORIGIN, JOINT_ORIGIN_KINDS,
                                   validate_joint_adjustments)
from UI.model.document_mesh import (MAX_MESHES, MAX_MESH_BYTES, MAX_TRIANGLES, MeshBody, TriangleGeometry, mesh_document,
                                    mesh_entry, mesh_group_entry, mesh_manifest)

MAX_ENTRY_BYTES = 128 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024
MAX_HISTORY = 100
MAX_GRAPH_HISTORY = 1000


def _uses_v16_data(manifest):
    return (has_component_manifest(manifest, (REVOLUTE_JOINT_KIND, POINT_PATCH_KIND))
            or has_rectangular_pattern_distribution_manifest(manifest))


def _uses_v17_data(manifest):
    return (has_component_manifest(manifest, (CLOSED_STITCH_KIND,))
            or has_sketch_pattern_suppression_manifest(manifest))


def _uses_v18_data(manifest):
    return has_component_manifest(manifest, (TOLERANT_OPEN_SHELL_KIND,))


def _uses_v20_data(manifest):
    view = manifest.get('view')
    return (has_component_manifest(manifest, (AS_BUILT_JOINT_KIND, CYLINDER_OFFSET_KIND))
            or has_sketch_vertex_projection_manifest(manifest)
            or isinstance(view, dict) and view.get('modeling_orientation') == 'Y up')


def _uses_v21_data(manifest):
    return (has_component_manifest(manifest, (CYLINDRICAL_JOINT_KIND, SPLIT_TRIM_SURFACE_KIND))
            or has_sketch_surface_projection_manifest(manifest))


def _uses_v26_data(manifest):
    return (has_component_manifest(manifest, (SYMMETRIC_CYLINDRICAL_THICKEN_KIND,))
            or has_sketch_text_frame_manifest(manifest))


def _uses_v27_data(manifest):
    return (has_component_manifest(manifest, (CYLINDRICAL_THICKEN_CUT_KIND,))
            or has_sketch_text_frame_alignment_manifest(manifest))


def _uses_v28_data(manifest):
    view = manifest.get('view')
    front = view.get('cube_front') if isinstance(view, dict) else None
    return (has_component_manifest(manifest, (CYLINDER_EXTEND_KIND,))
            or type(front) is int and front in (1, 2, 3))


def _uses_v30_data(manifest):
    return (has_sketch_fit_insert_manifest(manifest)
            or has_component_manifest(manifest, (PATH_DIRECTION_PATTERN_KIND,)))


def _snapshot_graph_records(manifest):
    graphs = [manifest.get('feature_graph')]
    history = manifest.get('graph_history')
    if isinstance(history, dict):
        for slot in ('undo', 'redo'):
            records = history.get(slot)
            if isinstance(records, list):
                graphs.extend(records)
    draft = manifest.get('sketch_draft')
    if isinstance(draft, dict):
        graphs.append(draft.get('graph'))
    return graphs


_PROJECTION_ARCHIVE_MODES = (
    (94, ('closest',)),
    (95, ('intersection',)),
    (107, ('closest_sphere',)),
    (108, ('intersection_cylinder',)),
    (109, PARALLEL_CURVE_MODES),
    (135, ('intersection_sphere',)),
    (143, CIRCULAR_CLOSEST_MODES),
)
_PROJECTION_ARCHIVE_VERSIONS = frozenset({96, *(version for version, _ in _PROJECTION_ARCHIVE_MODES)})


def _advanced_projection_archive_version(manifest):
    version = next((version for version, modes in reversed(_PROJECTION_ARCHIVE_MODES)
                    if any(has_sketch_surface_projection_manifest(manifest, mode) for mode in modes)), 0)
    if version < 96 and any(isinstance(links := args.get('links'), list)
                             and any(isinstance(link, dict) and link.get('kind') == 'component_origin'
                                     for link in links)
                             for args in _feature_records(manifest, 'planar_sketch')):
        return 96
    return version


_DRAWING_VIEWS = ('drawing_base_view', 'drawing_projected_view', 'drawing_section_view', 'drawing_detail_view')
_LEGACY_DRAWING_ARCHIVE_VERSIONS = (82, 98)


def _legacy_drawing_archive_version(manifest):
    """Recognize the two former versions of unchanged native drawing records."""
    if not has_component_manifest(manifest, _DRAWING_VIEWS):
        return 0
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(steps := graph.get('features'), list):
            continue
        parents = set()
        for step in steps:
            if (isinstance(step, dict) and step.get('kind') == 'drawing_projected_view'
                    and isinstance(parent := step.get('input_id'), str)):
                # The original writer counted suppressed records too.
                if parent in parents:
                    return 98
                parents.add(parent)
    return 82


_LEGACY_RELIEF_ARCHIVE_VERSIONS = (99, 106, 112, 113)


def _legacy_relief_archive_version(manifest):
    """Recognize the four former versions of native bend-end reliefs."""
    from UI.model.sheet_bend_relief import RELIEF_KEYS, RELIEF_MODE
    from UI.model.sheet_unfold import UNFOLD_HOLE_KIND, UNFOLD_KIND

    version = 0
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(steps := graph.get('features'), list):
            continue
        relieved, opened = set(), set()
        for step in steps:
            if not isinstance(step, dict) or not isinstance(identity := step.get('id'), str):
                continue
            args = step.get('parameters')
            kind = step.get('kind')
            if kind == 'sheet_edge_flange' and isinstance(args, dict) and RELIEF_KEYS <= args.keys():
                relieved.add(identity)
                version = max(version, 112 if args.get('base_cutouts') is True
                              else 106 if args.get(RELIEF_MODE) == 'rounded' else 99)
            parent = step.get('input_id')
            if not isinstance(parent, str):
                continue
            if kind == UNFOLD_KIND and parent in relieved:
                opened.add(identity)
            elif kind == UNFOLD_HOLE_KIND and parent in opened:
                version = 113
    return version


_GEOMETRY_ARCHIVE_LABELS = {
    110: 'modeled thread band', 111: 'mean curvature',
    115: 'perpendicular construction plane', 116: 'construction path chain',
    117: 'To Object construction path chain', 118: 'solid construction path chain',
    119: 'Move construction-point', 120: 'linear Solid Sweep',
    121: 'aligned Solid Sweep', 122: 'Solid Sweep boolean', 123: 'spherical Solid Sweep',
    124: 'closed spherical sweep', 125: 'perpendicular Solid Sweep extents',
    126: 'nested assembly',
    136: 'exact cylindrical Offset Face', 137: 'optimized feature pattern',
}


def _has_closed_rim_chord(manifest):
    from UI.model.fillet_chord import CLOSED_RIM_CHORD

    return any(args.get(CLOSED_RIM_CHORD) is True for args in _feature_records(manifest, 'fillet'))


def _has_sheet_rule_defaults(manifest):
    return any(isinstance(rule := args.get('rule'), dict) and {'bend_radius', 'k_factor'} & rule.keys()
               for args in _feature_records(manifest, 'sheet_base_flange'))


def _has_drawing_center_marks(manifest):
    return any('center_marks' in args for args in _feature_records(manifest, 'drawing_overall_dimensions'))


def _has_drawing_arc_radius(manifest):
    return any('arc' in args for args in _feature_records(manifest, 'drawing_overall_dimensions'))


def _has_oriented_contact(manifest):
    from UI.model.component_contact import CONTACT_SETTINGS_KIND, ORIENTED_SOLVER

    return any(args.get('solver') == ORIENTED_SOLVER for args in _feature_records(manifest, CONTACT_SETTINGS_KIND))


def _has_closed_solid_pipe(manifest):
    return any(PIPE_CLOSED_EDGE in args for args in _feature_records(manifest, PIPE_KIND))


def _has_closed_circle_body_pattern(manifest):
    from UI.model.body_pattern import PATH_CLOSED_CIRCLE

    return any(isinstance(options := args.get(BODY_PATTERN_OPTIONS), dict) and PATH_CLOSED_CIRCLE in options
               for kind in ('path_pattern', 'path_direction_pattern') for args in _feature_records(manifest, kind))


def _has_circular_drawing_dimension(manifest):
    return any('circular' in args for args in _feature_records(manifest, 'drawing_overall_dimensions'))


def _has_sheet_slot(manifest):
    return any('slot_length' in args or 'slot_width' in args for args in _feature_records(manifest, 'sheet_unfold_hole'))


def _native_geometry_archive_version(manifest):
    from UI.model.component_graph import PARENT_COMPONENT
    from UI.model.construction_geometry import PERPENDICULAR_PLANE_AXIS
    from UI.model.plane_along_path import PATH_CHAIN
    from UI.model.rigid_joint import INCLUDE_CHILDREN
    from UI.model.solid_details import CYLINDRICAL_FACE_OFFSET, THREAD_BAND_SCOPE
    from UI.model.solid_sweep_linear import (ALIGN_AXIS, BALL_TOOL, BOOLEAN, CLOSED_RING, LINEAR_SOLID_SWEEP,
                                            PERPENDICULAR_ENDS)
    from UI.model.surface_analysis import has_mean_curvature_manifest

    version = 111 if has_mean_curvature_manifest(manifest) else 0
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(features := graph.get('features'), list):
            continue
        for feature in features:
            if not isinstance(feature, dict) or not isinstance(args := feature.get('parameters'), dict):
                continue
            kind = feature.get('kind')
            required = 0
            if kind == 'thread' and THREAD_BAND_SCOPE in args:
                required = 110
            elif kind == 'datum_plane' and args.get('method') == PERPENDICULAR_PLANE_AXIS:
                required = 115
            elif (kind in ('datum_plane', 'datum_point')
                  and args.get('method') in ('plane_along_path', 'point_along_path') and args.get(PATH_CHAIN) is True):
                refs = args.get('references')
                required = (118 if isinstance(refs, list) and refs and isinstance(refs[0], dict)
                            and refs[0].get('kind') == 'edge' else 117 if 'object_offset' in args else 116)
            elif kind == 'move' and isinstance(target := args.get('move_destination'), dict) and target.get('kind') == 'align_datum':
                required = 119
            elif kind == LINEAR_SOLID_SWEEP:
                required = (125 if args.get(PERPENDICULAR_ENDS) is True else 124 if args.get(CLOSED_RING) is True
                            else 123 if args.get(BALL_TOOL) is True else 122 if BOOLEAN in args
                            else 121 if ALIGN_AXIS in args else 120)
            elif (kind == 'component_create' and PARENT_COMPONENT in args
                  or kind == RIGID_GROUP_KIND and INCLUDE_CHILDREN in args):
                required = 126
            elif kind == 'press_pull' and CYLINDRICAL_FACE_OFFSET in args:
                required = 136
            elif (kind == 'feature_pattern' and isinstance(spec := args.get('ordered_pattern'), dict)
                  and spec.get('mode') == 'optimized'):
                required = 137
            version = max(version, required)
    return version


def _uses_extended_joint_limits(manifest):
    from UI.model.rigid_joint import EXTENDED_MOTION_LIMITS

    kinds = (PIN_SLOT_JOINT_KIND, PLANAR_JOINT_KIND, BALL_JOINT_KIND)
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for row in graph['features']:
            if (isinstance(row, dict) and row.get('kind') in kinds and
                    isinstance(args := row.get('parameters'), dict) and EXTENDED_MOTION_LIMITS in args):
                return True
    return False


def _uses_assembly_context(manifest):
    from UI.model.assembly_context import CONTEXT_POINT_METHOD

    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for row in graph['features']:
            if (isinstance(row, dict) and row.get('kind') == 'datum_point'
                    and isinstance(args := row.get('parameters'), dict)
                    and args.get('method') == CONTEXT_POINT_METHOD):
                return True
    return False


def _uses_v49_modify(manifest):
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for row in graph['features']:
            if not isinstance(row, dict):
                continue
            if row.get('kind') == 'boundary_fill':
                return True
            args = row.get('parameters')
            if isinstance(args, dict) and (
                    row.get('kind') in ('rib', 'web') and 'reinforcement' in args
                    or row.get('kind') == 'split_body' and 'surface_tool' in args
                    or row.get('kind') == 'split_face' and ('split_projection' in args or any(
                        isinstance(tool, dict) and tool.get('kind') == 'surface' for tool in args.get('tools', ())))):
                return True
    return False


def _uses_v48_edge_treatments(manifest):
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for row in graph['features']:
            if not isinstance(row, dict) or row.get('kind') not in ('fillet', 'chamfer'):
                continue
            args = row.get('parameters')
            if not isinstance(args, dict):
                continue
            if {'reviewed_edges', 'full_round_cap', 'full_round_sets', 'asymmetric_fillet', 'curvature_fillet'}.intersection(args):
                return True
            if row.get('kind') == 'chamfer' and 'corner_type' in args:
                return True
            rule = args.get('rule_fillet')
            if isinstance(rule, dict) and {'edge_type', 'operation_sets'}.intersection(rule):
                return True
            groups = args.get('edge_groups')
            if isinstance(groups, list) and any(isinstance(group, dict)
                                                and {'chord_length', 'reviewed_edges'}.intersection(group)
                                                for group in groups):
                return True
    return False


def _uses_v47_hole_options(manifest):
    from UI.model.hole_operation import HOLE_BODY_SCOPE, HOLE_PLACEMENT

    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for row in graph['features']:
            if not isinstance(row, dict) or not isinstance(args := row.get('parameters'), dict):
                continue
            if (row.get('kind') == 'hole'
                    and {'clearance', 'taper_tap', 'taper_length', HOLE_BODY_SCOPE, HOLE_PLACEMENT}.intersection(args)):
                return True
            if row.get('kind') == 'coil':
                return True
            if row.get('kind') == 'thread' and {'thread_standard', 'thread_reverse_start'}.intersection(args):
                return True
    return False


def _uses_v62_component_properties(manifest):
    from UI.model.component_graph import COMPONENT_PROPERTIES

    return any(isinstance(row, dict) and row.get('kind') == 'component_create'
               and isinstance(args := row.get('parameters'), dict) and COMPONENT_PROPERTIES & args.keys()
               for graph in _snapshot_graph_records(manifest)
               if isinstance(graph, dict) and isinstance(graph.get('features'), list)
               for row in graph['features'])


def _uses_v60_model_dimension_links(manifest):
    from UI.model.model_dimension_links import ALIASES, BINDINGS

    return any(isinstance(row, dict) and isinstance(args := row.get('parameters'), dict)
               and (ALIASES in args or BINDINGS in args)
               for graph in _snapshot_graph_records(manifest)
               if isinstance(graph, dict) and isinstance(graph.get('features'), list)
               for row in graph['features'])


def _uses_v59_text_user_parameters(manifest):
    return any(isinstance(graph, dict) and isinstance(parameters := graph.get('parameters'), dict)
               and any(isinstance(value, dict) for value in parameters.values())
               for graph in _snapshot_graph_records(manifest))


def _uses_v58_quantity_expressions(manifest):
    from UI.model.expressions import uses_quantity_syntax

    plain_text = {'name', 'text', 'label', 'comment', 'description', 'font_family'}

    def contains(values):
        # Iterate JSON tokens without recursing into arbitrary feature payloads.
        pending = [values]
        while pending:
            value = pending.pop()
            if isinstance(value, dict):
                pending.extend(token for key, token in value.items() if key not in plain_text)
            elif isinstance(value, (list, tuple)):
                pending.extend(value)
            elif uses_quantity_syntax(value):
                return True
        return False

    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict):
            continue
        parameters = graph.get('parameters')
        if isinstance(parameters, dict) and any(uses_quantity_syntax(value) for value in parameters.values()):
            return True
        features = graph.get('features')
        if isinstance(features, list) and any(isinstance(row, dict) and contains(row.get('parameters'))
                                             for row in features):
            return True
    return False


def _uses_v57_native_emboss(manifest):
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for row in graph['features']:
            if (isinstance(row, dict) and row.get('kind') == 'emboss'
                    and isinstance(args := row.get('parameters'), dict) and 'native_emboss' in args):
                return True
    return False


def _uses_v56_mirror(manifest):
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for row in graph['features']:
            if not isinstance(row, dict):
                continue
            if row.get('kind') in ('construction_mirror', 'material_mirror'):
                return True
            if (row.get('kind') in ('datum_plane', 'datum_axis', 'datum_point')
                    and isinstance(args := row.get('parameters'), dict)
                    and args.get('method') == 'construction_mirror_instance'):
                return True
    return False


def _uses_v55_construction_pattern(manifest):
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for row in graph['features']:
            if not isinstance(row, dict):
                continue
            if row.get('kind') == 'construction_pattern':
                return True
            if (row.get('kind') in ('datum_plane', 'datum_axis', 'datum_point')
                    and isinstance(args := row.get('parameters'), dict)
                    and args.get('method') == 'construction_pattern_instance'):
                return True
    return False


def _uses_v54_feature_pattern(manifest):
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for row in graph['features']:
            if isinstance(row, dict) and row.get('kind') == 'feature_pattern':
                if isinstance(args := row.get('parameters'), dict) and 'ordered_pattern' in args:
                    return True
    return False


def _uses_v53_body_pattern(manifest):
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for row in graph['features']:
            if isinstance(row, dict) and row.get('kind') in BODY_PATTERN_KINDS:
                if isinstance(args := row.get('parameters'), dict) and BODY_PATTERN_OPTIONS in args:
                    return True
    return False


def _uses_v51_align(manifest):
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for row in graph['features']:
            if not isinstance(row, dict) or row.get('kind') != 'move':
                continue
            args = row.get('parameters')
            if isinstance(args, dict):
                destination = args.get('align_destination')
                if ({'align_mode', 'align_roll'} & args.keys() or isinstance(destination, dict)
                        and destination.get('kind') in ('align_world', 'align_datum')):
                    return True
    return False


def _uses_v31_data(manifest):
    if has_sketch_fit_end_tangent_manifest(manifest):
        return True
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for item in graph['features']:
            if not isinstance(item, dict) or item.get('kind') != 'move':
                continue
            params = item.get('parameters')
            if isinstance(params, dict) and any(isinstance(params.get(key), dict)
                                               and params[key].get('kind') == 'edge'
                                               for key in ('align_origin', 'align_destination')):
                return True
    return False


def _uses_arc_tangent_dimension(manifest):
    from UI.model.constraints import ARC_TANGENT_DIMENSIONS
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for item in graph['features']:
            if not isinstance(item, dict) or item.get('kind') != 'planar_sketch':
                continue
            params = item.get('parameters')
            entries = params.get('constraints') if isinstance(params, dict) else None
            if isinstance(entries, list) and any(
                    isinstance(entry, dict) and isinstance(entry.get('kind'), str)
                    and entry['kind'] in ARC_TANGENT_DIMENSIONS for entry in entries):
                return True
    return False


def _write_shape(shape):
    stream = io.BytesIO()
    if not cad.export_brep(shape, stream):
        raise ValueError('Unable to serialize solid geometry.')
    return stream.getvalue()


def _read_shape(data):
    raw = TopoDS_Shape()
    BRepTools.Read_s(raw, io.BytesIO(data), BRep_Builder())
    if raw.IsNull():
        raise ValueError('Invalid solid geometry in snapshot.')
    kind = raw.ShapeType()
    if kind == TopAbs_SOLID:
        shape = cad.Solid(TopoDS.Solid_s(raw))
    elif kind == TopAbs_COMPOUND:
        shape = cad.Compound(TopoDS.Compound_s(raw))
    elif kind == TopAbs_COMPSOLID:
        shape = cad.Compound(list(cad.Compound(raw).solids()))
    else:
        raise ValueError('Snapshot geometry is not a solid or compound.')
    if not shape.is_valid or not shape.solids():
        raise ValueError('Snapshot contains invalid or empty solid geometry.')
    return shape


def _joint_frame_capabilities(manifest):
    from UI.model.motion_link import read_motion_link
    from UI.model.rigid_joint import MOTION_LINK_KIND

    graphs = [manifest.get('feature_graph')]
    history = manifest.get('graph_history')
    if isinstance(history, dict):
        for key in ('undo', 'redo'):
            if isinstance(history.get(key), list):
                graphs.extend(history[key])
    draft = manifest.get('sketch_draft')
    if isinstance(draft, dict):
        graphs.append(draft.get('graph'))
    adjustments = direction = body_lock = multiple_rigid = target_adjustment = False
    for graph in graphs:
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        joint_count = 0
        for feature in graph['features']:
            if isinstance(feature, dict) and feature.get('kind') == MOTION_LINK_KIND:
                read_motion_link(feature.get('parameters'))
            if isinstance(feature, dict) and feature.get('kind') == REVOLUTE_JOINT_KIND:
                revolute_arguments(feature.get('parameters'))
            if isinstance(feature, dict) and feature.get('kind') == SLIDER_JOINT_KIND:
                slider_arguments(feature.get('parameters'))
            if isinstance(feature, dict) and feature.get('kind') == AS_BUILT_JOINT_KIND:
                as_built_arguments(feature.get('parameters'))
            if isinstance(feature, dict) and feature.get('kind') == CYLINDRICAL_JOINT_KIND:
                cylindrical_arguments(feature.get('parameters'))
            if isinstance(feature, dict) and feature.get('kind') == PIN_SLOT_JOINT_KIND:
                pin_slot_arguments(feature.get('parameters'))
            if isinstance(feature, dict) and feature.get('kind') == RIGID_GROUP_KIND:
                rigid_group_arguments(feature.get('parameters'))
            if isinstance(feature, dict) and feature.get('kind') == BALL_JOINT_KIND:
                ball_arguments(feature.get('parameters'))
            if isinstance(feature, dict) and feature.get('kind') == PLANAR_JOINT_KIND:
                planar_arguments(feature.get('parameters'))
            if isinstance(feature, dict) and feature.get('kind') == RIGID_JOINT_KIND:
                joint_count += 1
                args = feature.get('parameters')
                if isinstance(args, dict) and JOINT_TARGET_KEYS.intersection(args):
                    validate_joint_target(args.get('mode', 'aligned'), args.get(JOINT_TARGET_OFFSET, (0., 0., 0.)),
                                          args.get(JOINT_TARGET_ANGLE, 0.))
                    target_adjustment = True
            if not isinstance(feature, dict) or feature.get('kind') not in JOINT_ORIGIN_KINDS:
                continue
            parameters = feature.get('parameters')
            if not isinstance(parameters, dict):
                continue
            if JOINT_ADJUSTMENT_KEYS.intersection(parameters):
                validate_joint_adjustments(parameters)
                adjustments = True
            if JOINT_DIRECTION in parameters:
                valid_direction_spec(parameters[JOINT_DIRECTION], feature.get('input_id'))
                direction = True
            if JOINT_BODY_X in parameters:
                if feature['kind'] not in JOINT_CENTER_KINDS or JOINT_DIRECTION in parameters:
                    raise ValueError('Invalid body-attached Joint Origin.')
                validate_body_x(parameters[JOINT_BODY_X])
                body_lock = True
        multiple_rigid = multiple_rigid or joint_count > 1
    return adjustments, direction, body_lock, multiple_rigid, target_adjustment


def save_snapshot(path, current, undo, redo, planes=None, timeline=None, feature_graph=None, graph_history=None,
                  visibility=None, *, units='mm', sketch_draft=None, view=None, meshes=(), canvas_image=None):
    meshes = mesh_document(meshes)
    if current is None:
        if not meshes and canvas_image is None and feature_graph is None and sketch_draft is None and not any(
                shape is not None for shape in (*undo, *redo)):
            raise ValueError('Create a solid before saving a model snapshot.')
    elif not current.solids():
        raise ValueError('The current model does not contain a solid.')
    if len(undo) > MAX_HISTORY or len(redo) > MAX_HISTORY:
        raise ValueError('The model history is too large to save.')
    path = Path(path)
    plane_data = validate_planes(planes or [])
    timeline_data = validate_timeline(timeline, len(undo), len(redo))
    manifest = {'format': 'FluentCAD-solid-snapshot', 'version': 1,
                'undo': [x is not None for x in undo], 'redo': [x is not None for x in redo],
                'planes': plane_data, 'timeline': timeline_data, 'units': validate_units(units)}
    if meshes:
        # Older versions must not silently open and resave a mesh document
        # as geometry-free (or drop the mesh part of a mixed document).
        manifest['version'] = 2
        manifest['meshes'] = [mesh.metadata() for mesh in meshes]
    if canvas_image is not None:
        if not isinstance(canvas_image, CanvasImage):
            raise ValueError('Invalid embedded canvas image.')
        canvas_image.validate_png()
        # Older readers don't understand canvases and must not resave mixed
        # documents after silently dropping the source image.
        manifest['version'] = 3
        manifest['canvas_image'] = canvas_image.serialize()
    if visibility is not None:
        manifest['visibility'] = validate_visibility(visibility)
    if view is not None:
        manifest['view'] = validate_document_view(view)
    if current is None:
        manifest['has_current'] = False
    if feature_graph is not None:
        graph_data = feature_graph.to_data()
        rebuilt_graph = FeatureGraph.from_data(graph_data, previous=feature_graph)
        if current is None:
            if rebuilt_graph.latest_solid is not None or undo or redo:
                raise ValueError('Inconsistent parametric document without a solid.')
        manifest['feature_graph'] = graph_data
        manifest['graph_history'] = validate_graph_history(graph_history)
    if sketch_draft is not None:
        graph, sketch_id, is_new = validate_sketch_draft(sketch_draft, previous=feature_graph)
        manifest['sketch_draft'] = {'graph': graph.to_data(), 'sketch_id': sketch_id, 'is_new': is_new}
    if has_component_manifest(manifest):
        manifest['version'] = 4
    if has_surface_manifest(manifest):
        manifest['version'] = 5
    if has_component_manifest(manifest, (PLACEMENT_KIND,)):
        manifest['version'] = 6
    if has_component_manifest(manifest, (JOINT_ORIGIN,)):
        manifest['version'] = 7
    if has_component_manifest(manifest, (JOINT_BETWEEN_FACES,)):
        manifest['version'] = 8
    if has_component_manifest(manifest, (JOINT_EDGE_INTERSECTION,)):
        manifest['version'] = 9
    caps = _joint_frame_capabilities(manifest)
    has_joint_adjustments, has_joint_direction, has_body_lock, has_multiple_rigid, has_target_adjustment = caps
    if has_joint_adjustments:
        manifest['version'] = 10
    if has_component_manifest(manifest, JOINT_CENTER_KINDS):
        manifest['version'] = 11
    if has_joint_direction:
        manifest['version'] = 12
    if has_body_lock or has_component_manifest(manifest, (RIGID_JOINT_KIND,)):
        manifest['version'] = 13
    if has_multiple_rigid:
        manifest['version'] = 14
    if has_target_adjustment or has_sketch_line_blend_manifest(manifest):
        manifest['version'] = 15
    if _uses_v16_data(manifest):
        manifest['version'] = 16
    if _uses_v17_data(manifest):
        manifest['version'] = 17
    if _uses_v18_data(manifest):
        manifest['version'] = 18
    if has_component_manifest(manifest, (SLIDER_JOINT_KIND, SWEEP_ARC_SURFACE_KIND)):
        manifest['version'] = 19
    if _uses_v20_data(manifest):
        manifest['version'] = 20
    if _uses_v21_data(manifest):
        manifest['version'] = 21
    if has_component_manifest(manifest, (PIN_SLOT_JOINT_KIND, RESTORE_OUTER_TRIM_KIND)):
        manifest['version'] = 22
    if has_component_manifest(manifest, (PLANAR_JOINT_KIND, EXTEND_OPPOSITE_SURFACE_KIND)):
        manifest['version'] = 23
    if has_component_manifest(manifest, (BALL_JOINT_KIND, TWO_POINT_PATCH_KIND)):
        manifest['version'] = 24
    if has_component_manifest(manifest, (RIGID_GROUP_KIND, CYLINDRICAL_THICKEN_KIND)):
        manifest['version'] = 25
    if _uses_v26_data(manifest):
        manifest['version'] = 26
    if _uses_v27_data(manifest):
        manifest['version'] = 27
    if _uses_v28_data(manifest):
        manifest['version'] = 28
    if has_custom_zebra_manifest(manifest):
        manifest['version'] = 29
    if _uses_v30_data(manifest):
        manifest['version'] = 30
    if _uses_v31_data(manifest):
        manifest['version'] = 31
    if has_component_manifest(manifest, ('sheet_base_flange',)):
        manifest['version'] = 32
    if has_component_manifest(manifest, ('plastic_screw_boss',)):
        manifest['version'] = 33
    if has_component_manifest(manifest, ('sheet_edge_flange',)):
        manifest['version'] = 34
    if has_component_manifest(manifest, ('sheet_flat_pattern',)):
        manifest['version'] = 35
    if any(mesh.face_groups for mesh in meshes):
        manifest['version'] = 36
    if _uses_arc_tangent_dimension(manifest):
        manifest['version'] = 37
    if (has_periodic_fit_spline_manifest(manifest) or has_interior_fit_tangent_manifest(manifest)
            or has_fit_curvature_manifest(manifest)):
        manifest['version'] = 38
    if has_sketch_curve_blend_manifest(manifest) or has_v39_sketch_constraint(manifest):
        manifest['version'] = 39
    if has_v40_sketch_offset_manifest(manifest) or has_v40_sketch_corner_manifest(manifest):
        manifest['version'] = 40
    if has_v41_sketch_pattern_manifest(manifest):
        manifest['version'] = 41
    if has_advanced_sketch_text_manifest(manifest) or has_canvas_placement_manifest(manifest):
        manifest['version'] = 42
    if has_v43_construction_manifest(manifest):
        manifest['version'] = 43
    if has_v44_thin_chain_manifest(manifest) or has_v44_extrude_options(manifest):
        manifest['version'] = 44
    if has_component_manifest(manifest, (PIPE_KIND,)) or has_v45_sweep_options(manifest):
        manifest['version'] = 45
    if has_v46_loft_options(manifest):
        manifest['version'] = 46
    if _uses_v47_hole_options(manifest):
        manifest['version'] = 47
    if _uses_v48_edge_treatments(manifest):
        manifest['version'] = 48
    if _uses_v49_modify(manifest):
        manifest['version'] = 49
    if has_component_manifest(manifest, ('replace_face', 'delete_face_heal', 'move_planar_faces')):
        manifest['version'] = 50
    if _uses_v51_align(manifest):
        manifest['version'] = 51
    if has_component_manifest(manifest, ('face_pattern',)):
        manifest['version'] = 52
    if _uses_v53_body_pattern(manifest):
        manifest['version'] = 53
    if _uses_v54_feature_pattern(manifest):
        manifest['version'] = 54
    if _uses_v55_construction_pattern(manifest):
        manifest['version'] = 55
    if _uses_v56_mirror(manifest):
        manifest['version'] = 56
    if _uses_v57_native_emboss(manifest):
        manifest['version'] = 57
    if _uses_v58_quantity_expressions(manifest):
        manifest['version'] = 58
    if _uses_v59_text_user_parameters(manifest):
        manifest['version'] = 59
    if _uses_v60_model_dimension_links(manifest):
        manifest['version'] = 60
    if has_component_manifest(manifest, ('base_feature',)):
        manifest['version'] = 61
    if _uses_v62_component_properties(manifest):
        manifest['version'] = 62
    if has_component_manifest(manifest, (REMOVE_KIND,)):
        manifest['version'] = 63
    if has_component_manifest(manifest, (LINKED_KIND, REMOVE_MEMBER_KIND)):
        manifest['version'] = 64
    if has_component_manifest(manifest, (EXTERNAL_KIND,)):
        manifest['version'] = 65
    if has_component_manifest(manifest, (DETACHED_KIND,)):
        manifest['version'] = 66
    if has_component_manifest(manifest, DERIVED_KINDS):
        manifest['version'] = 67
    if has_component_manifest(manifest, (DERIVE_SKETCH_KIND,)):
        manifest['version'] = 68
    if _uses_assembly_context(manifest):
        manifest['version'] = 69
    if _uses_extended_joint_limits(manifest):
        manifest['version'] = 70
    if _uses_joint_symbols(manifest):
        manifest['version'] = 71
    if _uses_scalar_motion_links(manifest):
        manifest['version'] = 72
    if has_component_manifest(manifest, (POSITION_SET_KIND,)):
        manifest['version'] = 73
    if has_component_manifest(manifest, (RIGID_POSITION_SET_KIND,)):
        manifest['version'] = 74
    if has_environment_analysis_manifest(manifest):
        manifest['version'] = 75
    if manifest.get('view', {}).get('face_appearances'):
        manifest['version'] = 76
    if has_appearance_asset_manifest(manifest):
        manifest['version'] = 77
    if has_appearance_finish_manifest(manifest):
        manifest['version'] = 78
    if _has_face_pattern_manifest(manifest):
        manifest['version'] = 79
    if _has_component_axis_translation(manifest):
        manifest['version'] = 97
    if _uses_v100_data(manifest):
        manifest['version'] = 100
    if has_component_manifest(manifest, ('component_contact_settings',)):
        manifest['version'] = 102
    if stitch_version := _closed_stitch_archive_version(manifest):
        manifest['version'] = stitch_version
    if has_component_manifest(manifest, _DRAWING_VIEWS):
        manifest['version'] = 144
    if has_component_manifest(manifest, ('sheet_unfold', 'sheet_unfold_hole', 'sheet_refold')):
        manifest['version'] = 145
    if _has_bend_end_relief(manifest):
        manifest['version'] = 146
    if _has_existing_sheet_cutouts(manifest):
        manifest['version'] = 147
    if _has_sheet_hem(manifest):
        manifest['version'] = 148
    if has_component_manifest(manifest, ('component_ground_to_parent', 'component_pose_pin')):
        manifest['version'] = 149
    if has_component_manifest(manifest, ('bezier_surface', 'patch_rectangular_bezier_rail')):
        manifest['version'] = 150
    if has_component_manifest(manifest, ('form_plane', 'form_box')):
        manifest['version'] = 151
    if _has_sheet_plane_extent(manifest):
        manifest['version'] = 152
    if _has_sheet_face_height(manifest):
        manifest['version'] = 153
    if has_component_manifest(manifest, ('form_bridge',)):
        manifest['version'] = 154
    if has_component_manifest(manifest, ('local_component_mirror',)):
        manifest['version'] = 155
    if _has_linked_pattern_geometry(manifest):
        manifest['version'] = 156
    if has_component_manifest(manifest, ('drawing_overall_dimensions',)):
        manifest['version'] = 157
    if _has_sheet_slot(manifest):
        manifest['version'] = 158
    if _has_circular_drawing_dimension(manifest):
        manifest['version'] = 159
    if _has_closed_circle_body_pattern(manifest):
        manifest['version'] = 160
    if has_component_manifest(manifest, ('offset_conical_surface',)):
        manifest['version'] = 161
    if _has_closed_solid_pipe(manifest):
        manifest['version'] = 162
    if _has_oriented_contact(manifest):
        manifest['version'] = 163
    if _has_drawing_arc_radius(manifest):
        manifest['version'] = 164
    if _has_closed_rim_chord(manifest):
        manifest['version'] = 165
    if _has_drawing_center_marks(manifest):
        manifest['version'] = 166
    if _has_sheet_rule_defaults(manifest):
        manifest['version'] = 167
    if has_component_manifest(manifest, ('sheet_line_bend',)):
        manifest['version'] = 168
    manifest['version'] = max(manifest['version'], _advanced_projection_archive_version(manifest),
                              _native_geometry_archive_version(manifest))
    payload = json.dumps(manifest)
    if len(payload.encode('utf-8')) > MAX_ENTRY_BYTES:
        raise ValueError('The model and its parametric history exceed the snapshot size limit.')
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(prefix='.fluentcad-', suffix='.tmp', dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
        with zipfile.ZipFile(temporary, 'w', zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('manifest.json', payload)
            if current is not None:
                archive.writestr('current.brep', _write_shape(current))
            for mesh in meshes:
                archive.writestr(mesh.entry, mesh.geometry.pack())
                if mesh.face_groups:
                    archive.writestr(mesh_group_entry(mesh.identity), mesh.face_groups)
            for name, shapes in [('undo', undo), ('redo', redo)]:
                for i, shape in enumerate(shapes):
                    if shape is not None:
                        archive.writestr(f'{name}/{i}.brep', _write_shape(shape))
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def validate_display_name(name):
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 128 or any(ord(ch) < 32 for ch in name):
        raise ValueError('Enter a name of 1 to 128 characters.')
    return name.strip()


def validate_planes(planes):
    if not isinstance(planes, list) or len(planes) > 1000:
        raise ValueError('Invalid construction planes in snapshot.')
    result = []
    identities = set()
    for plane in planes:
        if not isinstance(plane, dict) or plane.get('base') not in ('XY', 'XZ', 'YZ', 'face'):
            raise ValueError('Invalid construction plane in snapshot.')
        offset = plane.get('offset')
        if type(offset) not in (int, float) or not math.isfinite(offset) or abs(offset) > 1000000:
            raise ValueError('Invalid construction plane offset in snapshot.')
        item = {'base': plane['base'], 'offset': float(offset)}
        if 'id' in plane:
            identity = plane['id']
            if (not isinstance(identity, str) or len(identity) != 16
                    or any(char not in '0123456789abcdef' for char in identity) or identity in identities):
                raise ValueError('Invalid construction plane identity.')
            identities.add(identity)
            item['id'] = identity
        if 'label' in plane:
            item['label'] = validate_display_name(plane['label'])
        if plane['base'] == 'face':
            for key in ('origin', 'normal'):
                vector = plane.get(key)
                if (not isinstance(vector, (list, tuple)) or len(vector) != 3 or
                        any(type(value) not in (int, float) or not math.isfinite(value) for value in vector)):
                    raise ValueError('Invalid construction plane coordinates in snapshot.')
                item[key] = [float(value) for value in vector]
            if sum(value * value for value in item['normal']) < 1e-18:
                raise ValueError('Invalid construction plane normal in snapshot.')
        result.append(item)
    return result


def validate_graph_history(history):
    if history is None:
        return {'undo': [], 'redo': []}
    if not isinstance(history, dict) or set(history) != {'undo', 'redo'}:
        raise ValueError('Invalid parametric history.')
    result = {}
    for key in ('undo', 'redo'):
        values = history[key]
        if not isinstance(values, list) or len(values) > MAX_GRAPH_HISTORY:
            raise ValueError('Invalid parametric history length.')
        result[key] = []
        graph = None
        for value in values:
            graph = FeatureGraph.from_data(value, previous=graph)
            result[key].append(graph.to_data())
    return result


def validate_sketch_draft(draft, *, previous=None):
    if (not isinstance(draft, dict) or set(draft) != {'graph', 'sketch_id', 'is_new'}
            or not isinstance(draft['sketch_id'], str) or type(draft['is_new']) is not bool):
        raise ValueError('Invalid sketch draft.')
    graph = FeatureGraph.from_data(draft['graph'], previous=previous)
    feature = next((item for item in graph.features if item.id == draft['sketch_id']), None)
    if feature is None or feature.kind != 'planar_sketch' or feature.id not in graph.results:
        raise ValueError('The recovered sketch draft is unavailable.')
    return graph, feature.id, draft['is_new']


def _uses_scalar_motion_links(manifest):
    from UI.model.rigid_joint import MOTION_LINK_KIND, SCALAR_MOTION_KINDS

    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        kinds = [row.get('kind') for row in graph['features'] if isinstance(row, dict)]
        if MOTION_LINK_KIND in kinds or sum(kind in SCALAR_MOTION_KINDS for kind in kinds if isinstance(kind, str)) > 1:
            return True
    return False


def _uses_joint_symbols(manifest):
    visibility = manifest.get('visibility')
    return isinstance(visibility, dict) and 'visible_joint_symbols' in visibility


def validate_visibility(value):
    if value is None:
        return {'hidden_bodies': [], 'visible_planes': [], 'visible_sketch': None, 'hidden_body_refs': []}
    required = {'hidden_bodies', 'visible_planes', 'visible_sketch'}
    optional = {'visible_sketches', 'hidden_body_refs', 'hidden_body_ids', 'body_labels', 'origin_labels',
                'visible_datum_planes', 'visible_origin_planes', 'hidden_components', 'visible_joint_symbols'}
    if not isinstance(value, dict) or not required <= set(value) or set(value) - required - optional:
        raise ValueError('Invalid visibility settings.')
    for key in ('hidden_bodies', 'visible_planes'):
        if not isinstance(value[key], list) or len(value[key]) > 1000 or any(type(x) is not int or x < 0 or x > 999 for x in value[key]):
            raise ValueError('Invalid visibility settings.')
    sketch = value['visible_sketch']
    if sketch is not None and (not isinstance(sketch, str) or len(sketch) > 128):
        raise ValueError('Invalid visibility settings.')
    from UI.model.body_visibility import validate_body_reference
    refs = value.get('hidden_body_refs', [])
    if not isinstance(refs, list) or len(refs) > 1000:
        raise ValueError('Invalid visibility settings.')
    result = {'hidden_bodies': sorted(set(value['hidden_bodies'])),
              'visible_planes': sorted(set(value['visible_planes'])), 'visible_sketch': sketch}
    for key in ('visible_sketches', 'visible_datum_planes', 'hidden_components', 'visible_joint_symbols'):
        if key in value:
            ids = value[key]
            if (not isinstance(ids, list) or len(ids) > 1000
                    or any(not isinstance(item, str) or not 1 <= len(item) <= 128 for item in ids)):
                raise ValueError('Invalid visibility settings.')
            if ids or key != 'visible_joint_symbols':
                result[key] = list(dict.fromkeys(ids))
    if 'hidden_body_refs' in value:
        result['hidden_body_refs'] = [validate_body_reference(ref) for ref in refs]
    if 'hidden_body_ids' in value:
        ids = value['hidden_body_ids']
        if not isinstance(ids, list) or len(ids) > 1000 or any(not isinstance(item, str) or not item or len(item) > 4096 for item in ids):
            raise ValueError('Invalid visibility settings.')
        result['hidden_body_ids'] = list(dict.fromkeys(ids))
    if 'body_labels' in value:
        labels = value['body_labels']
        if not isinstance(labels, list) or len(labels) > 1000:
            raise ValueError('Invalid body names.')
        result['body_labels'] = []
        for entry in labels:
            if not isinstance(entry, dict) or set(entry) not in ({'name', 'id'}, {'name', 'reference'}):
                raise ValueError('Invalid body name.')
            name = validate_display_name(entry['name'])
            if 'id' in entry:
                identity = entry['id']
                if not isinstance(identity, str) or not 1 <= len(identity) <= 4096:
                    raise ValueError('Invalid body identity.')
                result['body_labels'].append({'id': identity, 'name': name})
            else:
                result['body_labels'].append({'reference': validate_body_reference(entry['reference']), 'name': name})
    if 'origin_labels' in value:
        labels = value['origin_labels']
        if not isinstance(labels, dict) or set(labels) - {'XY', 'XZ', 'YZ'}:
            raise ValueError('Invalid origin plane names.')
        result['origin_labels'] = {axis: validate_display_name(name) for axis, name in labels.items()}
    if 'visible_origin_planes' in value:
        axes = value['visible_origin_planes']
        if not isinstance(axes, list) or len(axes) > 3 or any(axis not in ('XY', 'XZ', 'YZ') for axis in axes):
            raise ValueError('Invalid origin plane visibility.')
        result['visible_origin_planes'] = list(dict.fromkeys(axes))
    return result


def _has_face_pattern_manifest(manifest):
    view = manifest.get('view')
    entries = view.get('face_appearances') if isinstance(view, dict) else None
    return isinstance(entries, list) and any(isinstance(entry, dict) and 'pattern' in entry for entry in entries)


def _has_bend_end_relief(manifest):
    from UI.model.sheet_bend_relief import RELIEF_KEYS, RELIEF_MODE

    keys = RELIEF_KEYS | {RELIEF_MODE}
    return any(not keys.isdisjoint(args) for args in _sheet_edge_flange_records(manifest))


def _has_sheet_face_height(manifest):
    return any('height_datum' in args for args in _sheet_edge_flange_records(manifest))


def _has_sheet_plane_extent(manifest):
    return any('target_plane_id' in args for args in _sheet_edge_flange_records(manifest))


def _has_sheet_hem(manifest):
    return any(args.get('open_hem') is True for args in _sheet_edge_flange_records(manifest))


def _has_existing_sheet_cutouts(manifest):
    return any(args.get('base_cutouts') is True for args in _sheet_edge_flange_records(manifest))


def _has_component_axis_translation(manifest):
    return any(args.get('space') == 'component' for args in _feature_records(manifest, PLACEMENT_KIND))


def _uses_v100_data(manifest):
    view = manifest.get('view')
    if isinstance(view, dict):
        fields = {'ground_plane', 'ground_shadow', 'ground_reflection'}.intersection(view)
        if any(view[key] is not True for key in fields):
            raise ValueError('Invalid viewport ground plane or shadow data version in snapshot.')
        hidden = view.get('hidden_categories', ())
        if fields or isinstance(hidden, list) and 'joint_origin' in hidden:
            return True
    return any('rotation' in args for args in _feature_records(manifest, LINKED_KIND))


def _has_linked_pattern_geometry(manifest):
    from UI.model.component_axis_pattern import COMPONENT_AXIS_PATTERN
    from UI.model.component_path_pattern import COMPONENT_PATH

    return any({COMPONENT_AXIS_PATTERN, COMPONENT_PATH} & args.keys()
               for args in _feature_records(manifest, LINKED_KIND))


def _sheet_edge_flange_records(manifest):
    return _feature_records(manifest, 'sheet_edge_flange')


def _feature_records(manifest, kind):
    for graph in _snapshot_graph_records(manifest):
        if isinstance(graph, dict) and isinstance(graph.get('features'), list):
            for step in graph['features']:
                if (isinstance(step, dict) and step.get('kind') == kind
                        and isinstance(args := step.get('parameters'), dict)):
                    yield args


def _closed_stitch_archive_version(manifest):
    graphs = [manifest.get('feature_graph')]
    history = manifest.get('graph_history')
    if isinstance(history, dict):
        for branch in ('undo', 'redo'):
            value = history.get(branch)
            if isinstance(value, list):
                graphs.extend(value)
    mode_versions = {'convex_planar': 141, 'capped_rotational': 142}
    result = 0
    for graph in graphs:
        if not isinstance(graph, dict) or not isinstance(rows := graph.get('features'), list):
            continue
        for row in rows:
            if (isinstance(row, dict) and row.get('kind') == 'stitch_closed_solid'
                    and isinstance(args := row.get('parameters'), dict) and 'mode' in args):
                mode = args['mode']
                if not isinstance(mode, str) or mode not in mode_versions:
                    raise ValueError('Unknown closed Stitch mode.')
                result = max(result, mode_versions[mode])
    return result


@contextmanager
def _snapshot_archive(path):
    try:
        with zipfile.ZipFile(path, 'r') as archive:
            entries = archive.infolist()
            if (len(entries) > 2 * MAX_HISTORY + 2 + 2 * MAX_MESHES or
                    sum(entry.file_size for entry in entries) > MAX_TOTAL_BYTES or
                    len({entry.filename for entry in entries}) != len(entries)):
                raise ValueError('Snapshot archive is too large or contains duplicate entries.')

            def read(name):
                info = archive.getinfo(name)
                if info.file_size > MAX_ENTRY_BYTES:
                    raise ValueError('Snapshot entry is too large.')
                return archive.read(info)

            manifest = json.loads(read('manifest.json'))
            if (not isinstance(manifest, dict) or manifest.get('format') != 'FluentCAD-solid-snapshot'
                    or type(manifest.get('version')) is not int or manifest['version'] not in (*range(1, 80), *_PROJECTION_ARCHIVE_VERSIONS, *_GEOMETRY_ARCHIVE_LABELS, *_LEGACY_DRAWING_ARCHIVE_VERSIONS, *_LEGACY_RELIEF_ARCHIVE_VERSIONS, 97, 100, 102, *range(141, 169))):
                raise ValueError('Unsupported model snapshot format or version.')
            version = manifest['version']
            view = manifest.get('view')
            projection_version = _advanced_projection_archive_version(manifest)
            if version < projection_version or version in _PROJECTION_ARCHIVE_VERSIONS and version != projection_version:
                label = {94: 'cylindrical Closest Point', 95: 'planar Intersection Curve', 96: 'component origin',
                         107: 'spherical Closest Point', 108: 'cylindrical Intersection Curve',
                         109: 'curved planar projection', 135: 'spherical Intersection Curve',
                         143: 'circular Closest Point'}.get(projection_version, 'advanced projection')
                raise ValueError(f'Invalid {label} data version in snapshot.')
            geometry_version = _native_geometry_archive_version(manifest)
            if version < geometry_version or version in _GEOMETRY_ARCHIVE_LABELS and version != geometry_version:
                label = _GEOMETRY_ARCHIVE_LABELS.get(geometry_version or version, 'native geometry')
                raise ValueError(f'Invalid {label} data version in snapshot.')
            if (version == 168) != has_component_manifest(manifest, ('sheet_line_bend',)):
                raise ValueError('Invalid sketch-line bend version in snapshot.')
            if version <= 167 and (version == 167) != _has_sheet_rule_defaults(manifest):
                raise ValueError('Invalid sheet metal rule defaults version in snapshot.')
            if version <= 166 and (version == 166) != _has_drawing_center_marks(manifest):
                raise ValueError('Invalid drawing center mark data version in snapshot.')
            if version <= 165 and (version == 165) != _has_closed_rim_chord(manifest):
                raise ValueError('Invalid closed-rim chord Fillet version in snapshot.')
            if version <= 164 and (version == 164) != _has_drawing_arc_radius(manifest):
                raise ValueError('Invalid drawing arc radius version in snapshot.')
            if version <= 163 and (version == 163) != _has_oriented_contact(manifest):
                raise ValueError('Invalid oriented box contact version in snapshot.')
            if version <= 162 and (version == 162) != _has_closed_solid_pipe(manifest):
                raise ValueError('Invalid closed solid Pipe version in snapshot.')
            if version <= 161 and (version == 161) != has_component_manifest(manifest, ('offset_conical_surface',)):
                raise ValueError('Invalid conical surface offset version in snapshot.')
            if version <= 160 and (version == 160) != _has_closed_circle_body_pattern(manifest):
                raise ValueError('Invalid closed body path pattern version in snapshot.')
            if version <= 159 and (version == 159) != _has_circular_drawing_dimension(manifest):
                raise ValueError('Invalid circular drawing dimension version in snapshot.')
            if version <= 158 and (version == 158) != _has_sheet_slot(manifest):
                raise ValueError('Invalid slotted sheet cutout version in snapshot.')
            if version <= 157 and (version == 157) != has_component_manifest(manifest, ('drawing_overall_dimensions',)):
                raise ValueError('Invalid drawing dimensions version in snapshot.')
            if version <= 156 and (version == 156) != _has_linked_pattern_geometry(manifest):
                raise ValueError('Invalid linked component pattern version in snapshot.')
            if version <= 155 and (version == 155) != has_component_manifest(manifest, ('local_component_mirror',)):
                raise ValueError('Invalid associative component mirror version in snapshot.')
            if version <= 154 and (version == 154) != has_component_manifest(manifest, ('form_bridge',)):
                raise ValueError('Invalid Form Bridge data version in snapshot.')
            if version <= 153 and (version == 153) != _has_sheet_face_height(manifest):
                raise ValueError('Invalid sheet flange face height version in snapshot.')
            if version <= 152 and (version == 152) != _has_sheet_plane_extent(manifest):
                raise ValueError('Invalid sheet flange plane extent version in snapshot.')
            if version <= 151 and (version == 151) != has_component_manifest(manifest, ('form_plane', 'form_box')):
                raise ValueError('Invalid Form surface or solid data version in snapshot.')
            if version <= 150 and (version == 150) != has_component_manifest(manifest, ('bezier_surface', 'patch_rectangular_bezier_rail')):
                raise ValueError('Invalid Bézier surface data version in snapshot.')
            if version <= 149 and (version == 149) != has_component_manifest(manifest, ('component_ground_to_parent', 'component_pose_pin')):
                raise ValueError('Invalid component lock data version in snapshot.')
            if version <= 148 and (version == 148) != _has_sheet_hem(manifest):
                raise ValueError('Invalid sheet hem data version in snapshot.')
            legacy_relief = version in _LEGACY_RELIEF_ARCHIVE_VERSIONS
            if legacy_relief:
                if _legacy_relief_archive_version(manifest) != version:
                    raise ValueError('Invalid legacy bend-end relief data version in snapshot.')
                if version < 112 and _has_existing_sheet_cutouts(manifest):
                    raise ValueError('Invalid legacy bend-end relief with existing cutouts.')
            else:
                if version <= 147 and (version == 147) != _has_existing_sheet_cutouts(manifest):
                    raise ValueError('Invalid existing sheet cutouts data version in snapshot.')
                if version <= 146 and (version == 146) != _has_bend_end_relief(manifest):
                    raise ValueError('Invalid bend-end relief data version in snapshot.')
                if version <= 145 and (version == 145) != has_component_manifest(
                        manifest, ('sheet_unfold', 'sheet_unfold_hole', 'sheet_refold')):
                    raise ValueError('Invalid sheet unfold history version in snapshot.')
            if version in _LEGACY_DRAWING_ARCHIVE_VERSIONS:
                if _legacy_drawing_archive_version(manifest) != version:
                    raise ValueError('Invalid legacy orthographic drawing data version in snapshot.')
            elif not legacy_relief and version <= 144 and (version == 144) != has_component_manifest(manifest, _DRAWING_VIEWS):
                raise ValueError('Invalid orthographic drawing data version in snapshot.')
            if version <= 142 and _closed_stitch_archive_version(manifest) != (version if version in (141, 142) else 0):
                raise ValueError('Invalid advanced Closed Stitch data version in snapshot.')
            if version <= 102 and (version == 102) != has_component_manifest(manifest, ('component_contact_settings',)):
                raise ValueError('Invalid component contact settings data version in snapshot.')
            if version <= 97 and (version == 97) != _has_component_axis_translation(manifest):
                raise ValueError('Invalid component-axis translation data version in snapshot.')
            uses_v100_data = _uses_v100_data(manifest)
            if version <= 100 and (version == 100) != uses_v100_data:
                raise ValueError('Invalid viewport ground plane, shadow or Joint Origins data version, or rotated component data version in snapshot.')
            if version <= 79 and (version == 79) != _has_face_pattern_manifest(manifest):
                raise ValueError('Invalid face pattern data version in snapshot.')
            if version < 79 and (version == 78) != has_appearance_finish_manifest(manifest):
                raise ValueError('Invalid appearance finish data version in snapshot.')
            if version < 78 and (version == 77) != has_appearance_asset_manifest(manifest):
                raise ValueError('Invalid appearance swatch data version in snapshot.')
            if version >= 77:
                validate_document_view(view)
            has_face_appearances = isinstance(view, dict) and 'face_appearances' in view
            if ((version < 77 and (version == 76) != has_face_appearances)
                    or (has_face_appearances and not validate_face_appearances(view['face_appearances']))):
                raise ValueError('Invalid face appearance data version in snapshot.')
            if version < 76 and (version == 75) != has_environment_analysis_manifest(manifest):
                raise ValueError('Invalid Environment Map Analysis data version in snapshot.')
            if version < 75 and (version == 74) != has_component_manifest(manifest, (RIGID_POSITION_SET_KIND,)):
                raise ValueError('Invalid rigid component position data version in snapshot.')
            if version < 74 and (version == 73) != has_component_manifest(manifest, (POSITION_SET_KIND,)):
                raise ValueError('Invalid component position set version in snapshot.')
            if version < 73 and (version == 72) != _uses_scalar_motion_links(manifest):
                raise ValueError('Invalid Motion Link or dual scalar joint version in snapshot.')
            if version < 72 and (version == 71) != _uses_joint_symbols(manifest):
                raise ValueError('Invalid joint visibility version in snapshot.')
            if _uses_joint_symbols(manifest) and not validate_visibility(manifest['visibility']).get('visible_joint_symbols'):
                raise ValueError('The joint visibility list must not be empty.')
            if version < 71 and (version == 70) != _uses_extended_joint_limits(manifest):
                raise ValueError('Invalid independent joint motion limits version in snapshot.')
            if version < 70 and (version == 69) != _uses_assembly_context(manifest):
                raise ValueError('Invalid assembly context version in snapshot.')
            if version < 69 and (version == 68) != has_component_manifest(manifest, (DERIVE_SKETCH_KIND,)):
                raise ValueError('Invalid derived sketch version in snapshot.')
            if version < 68 and (version == 67) != has_component_manifest(manifest, DERIVED_KINDS):
                raise ValueError('Invalid derived solid version in snapshot.')
            if version < 67 and (version == 66) != has_component_manifest(manifest, (DETACHED_KIND,)):
                raise ValueError('Invalid detached local component version in snapshot.')
            if version < 66 and (version == 65) != has_component_manifest(manifest, (EXTERNAL_KIND,)):
                raise ValueError('Invalid external component version in snapshot.')
            if version < 65 and (version == 64) != has_component_manifest(manifest, (LINKED_KIND, REMOVE_MEMBER_KIND)):
                raise ValueError('Invalid linked component version or individual Remove version in snapshot.')
            if version < 64 and (version == 63) != has_component_manifest(manifest, (REMOVE_KIND,)):
                raise ValueError('Invalid Timeline Remove version in snapshot.')
            if version < 63 and (version == 62) != _uses_v62_component_properties(manifest):
                raise ValueError('Invalid component properties version in snapshot.')
            if version < 62 and (version == 61) != has_component_manifest(manifest, ('base_feature',)):
                raise ValueError('Invalid Base Feature version in snapshot.')
            if version < 61 and (version == 60) != _uses_v60_model_dimension_links(manifest):
                raise ValueError('Invalid model dimension link version in snapshot.')
            if version < 60 and (version == 59) != _uses_v59_text_user_parameters(manifest):
                raise ValueError('Invalid text user parameter version in snapshot.')
            if version < 59 and (version == 58) != _uses_v58_quantity_expressions(manifest):
                raise ValueError('Invalid quantity expression version in snapshot.')
            if version < 58 and (version == 57) != _uses_v57_native_emboss(manifest):
                raise ValueError('Invalid native Emboss data version in snapshot.')
            if version < 57 and (version == 56) != _uses_v56_mirror(manifest):
                raise ValueError('Invalid native Mirror data version in snapshot.')
            if version < 56 and (version == 55) != _uses_v55_construction_pattern(manifest):
                raise ValueError('Invalid Construction Pattern data version in snapshot.')
            if version < 55 and (version == 54) != _uses_v54_feature_pattern(manifest):
                raise ValueError('Invalid ordered Feature Pattern data version in snapshot.')
            if version < 54 and (version == 53) != _uses_v53_body_pattern(manifest):
                raise ValueError('Invalid independent body pattern slot data version in snapshot.')
            if version < 53 and (version == 52) != has_component_manifest(manifest, ('face_pattern',)):
                raise ValueError('Invalid native Face Pattern data version in snapshot.')
            if version < 52 and (version == 51) != _uses_v51_align(manifest):
                raise ValueError('Invalid spatial Align data version in snapshot.')
            if version < 51 and (version == 50) != has_component_manifest(manifest, ('replace_face', 'delete_face_heal', 'move_planar_faces')):
                raise ValueError('Invalid face replacement or healing data version (including Move Faces) in snapshot.')
            if version < 50 and (version == 49) != _uses_v49_modify(manifest):
                raise ValueError('Invalid Boundary Fill data version, Rib/Web reinforcement or surface Split Body version in snapshot.')
            if version < 49 and (version == 48) != _uses_v48_edge_treatments(manifest):
                raise ValueError('Invalid solid edge treatment data version in snapshot.')
            if version < 48 and (version == 47) != _uses_v47_hole_options(manifest):
                raise ValueError('Invalid parametric Hole data version in snapshot.')
            if version < 47 and (version == 46) != has_v46_loft_options(manifest):
                raise ValueError('Invalid parametric Loft data version in snapshot.')
            if version < 46 and (version == 45) != (has_component_manifest(manifest, (PIPE_KIND,)) or has_v45_sweep_options(manifest)):
                raise ValueError('Invalid parametric Pipe or Sweep data version in snapshot.')
            if version < 45 and (version == 44) != (has_v44_thin_chain_manifest(manifest) or has_v44_extrude_options(manifest)):
                raise ValueError('Invalid reviewed Thin Extrude tangent-chain data version or new Extrude profile/extent/scope version in snapshot.')
            if version < 44 and (version == 43) != has_v43_construction_manifest(manifest):
                raise ValueError('Invalid associative construction data version in snapshot.')
            if version < 43 and (version == 42) != (has_advanced_sketch_text_manifest(manifest)
                                                     or has_canvas_placement_manifest(manifest)):
                raise ValueError('Invalid advanced sketch text or canvas face data version in snapshot.')
            if version < 42 and (version == 41) != has_v41_sketch_pattern_manifest(manifest):
                raise ValueError('Invalid circular sketch pattern spacing or suppression, or second rectangular direction/default sketch axes data version in snapshot.')
            if version < 41 and (version == 40) != (has_v40_sketch_offset_manifest(manifest)
                                                     or has_v40_sketch_corner_manifest(manifest)):
                raise ValueError('Invalid exact elliptical offset data version, new profile or spline offset data, or advanced sketch chamfer and fillet data version in snapshot.')
            if version < 40 and (version == 39) != (has_sketch_curve_blend_manifest(manifest) or has_v39_sketch_constraint(manifest)):
                raise ValueError('Invalid G1/G2 sketch Blend or sliding spline attachment/continuity data version in snapshot.')
            if version < 39 and (version == 38) != (has_periodic_fit_spline_manifest(manifest)
                                   or has_interior_fit_tangent_manifest(manifest) or has_fit_curvature_manifest(manifest)):
                raise ValueError('Invalid periodic fit spline, interior tangent or curvature data version in snapshot.')
            if version < 38 and (version == 37) != _uses_arc_tangent_dimension(manifest):
                raise ValueError('Invalid arc tangent dimension data version in snapshot.')
            if version in (1, 2) and (version == 2) != ('meshes' in manifest):
                raise ValueError('Invalid mesh data version in snapshot.')
            has_canvas = 'canvas_image' in manifest
            if ((version == 3 and not has_canvas) or (version in (1, 2) and has_canvas)
                    or (has_canvas and not isinstance(manifest['canvas_image'], dict))):
                raise ValueError('Invalid canvas data version in snapshot.')
            if version < 5 and (version == 4) != has_component_manifest(manifest):
                raise ValueError('Invalid component data version in snapshot.')
            if version < 6 and (version == 5) != has_surface_manifest(manifest):
                raise ValueError('Invalid surface body data version in snapshot.')
            if version < 7 and (version == 6) != has_component_manifest(manifest, (PLACEMENT_KIND,)):
                raise ValueError('Invalid component placement data version in snapshot.')
            if version < 8 and (version == 7) != has_component_manifest(manifest, (JOINT_ORIGIN,)):
                raise ValueError('Invalid joint origin data version in snapshot.')
            if version < 9 and (version == 8) != has_component_manifest(manifest, (JOINT_BETWEEN_FACES,)):
                raise ValueError('Invalid Between Faces Joint Origin data version in snapshot.')
            if version < 10 and (version == 9) != has_component_manifest(manifest, (JOINT_EDGE_INTERSECTION,)):
                raise ValueError('Invalid Edge Intersection Joint Origin data version in snapshot.')
            caps = _joint_frame_capabilities(manifest)
            has_joint_adjustments, has_joint_direction, has_body_lock, has_multiple_rigid, has_target_adjustment = caps
            if version < 11 and (version == 10) != has_joint_adjustments:
                raise ValueError('Invalid local Joint Origin adjustments data version in snapshot.')
            if version < 12 and (version == 11) != has_component_manifest(manifest, JOINT_CENTER_KINDS):
                raise ValueError('Invalid Circular or Planar Face Center Joint Origin data version in snapshot.')
            if version < 13 and (version == 12) != has_joint_direction:
                raise ValueError('Invalid Joint Origin X Direction data version in snapshot.')
            if version < 14 and (version == 13) != (has_body_lock or has_component_manifest(manifest, (RIGID_JOINT_KIND,))):
                raise ValueError('Invalid aligned Rigid Joint data version in snapshot.')
            if version < 15 and (version == 14) != has_multiple_rigid:
                raise ValueError('Invalid multiple independent rigid joints data version in snapshot.')
            has_blend = has_sketch_line_blend_manifest(manifest)
            if version < 16 and (version == 15) != (has_target_adjustment or has_blend):
                raise ValueError('Invalid rigid-joint target adjustment data version or sketch Blend data version in snapshot.')
            if version < 17 and (version == 16) != _uses_v16_data(manifest):
                raise ValueError('Invalid Revolute Joint data version, Sketch Pattern distribution or Point Patch data version in snapshot.')
            if version < 18 and (version == 17) != _uses_v17_data(manifest):
                raise ValueError('Invalid Sketch Pattern suppression or Closed Stitch data version in snapshot.')
            if version < 19 and (version == 18) != _uses_v18_data(manifest):
                raise ValueError('Invalid tolerant Stitch data version in snapshot.')
            if version < 20 and (version == 19) != has_component_manifest(manifest, (SLIDER_JOINT_KIND, SWEEP_ARC_SURFACE_KIND)):
                raise ValueError('Invalid Slider Joint data version or arc Sweep data version in snapshot.')
            if version < 21 and (version == 20) != _uses_v20_data(manifest):
                raise ValueError('Invalid As-Built Rigid Joint data version, vertex Projection, cylindrical Offset or Y-up view data version in snapshot.')
            if version < 22 and (version == 21) != _uses_v21_data(manifest):
                raise ValueError('Invalid Cylindrical Joint data version, surface Projection or Split Trim data version in snapshot.')
            if version < 23 and (version == 22) != has_component_manifest(manifest, (PIN_SLOT_JOINT_KIND, RESTORE_OUTER_TRIM_KIND)):
                raise ValueError('Invalid Pin-Slot Joint data version or Restore Outer Trim data version in snapshot.')
            if version < 24 and (version == 23) != has_component_manifest(manifest, (PLANAR_JOINT_KIND, EXTEND_OPPOSITE_SURFACE_KIND)):
                raise ValueError('Invalid Planar Joint data version or Opposite Extend data version in snapshot.')
            if version < 25 and (version == 24) != has_component_manifest(manifest, (BALL_JOINT_KIND, TWO_POINT_PATCH_KIND)):
                raise ValueError('Invalid Ball Joint data version or Two-Point Patch data version in snapshot.')
            if version < 26 and (version == 25) != has_component_manifest(manifest, (RIGID_GROUP_KIND, CYLINDRICAL_THICKEN_KIND)):
                raise ValueError('Invalid Rigid Group data version or cylindrical Thicken data version in snapshot.')
            if version < 27 and (version == 26) != _uses_v26_data(manifest):
                raise ValueError('Invalid Text Frame or symmetric cylindrical Thicken data version in snapshot.')
            if version < 28 and (version == 27) != _uses_v27_data(manifest):
                raise ValueError('Invalid Text Frame alignment or cylindrical Thicken Cut data version in snapshot.')
            if version < 29 and (version == 28) != _uses_v28_data(manifest):
                raise ValueError('Invalid ViewCube Front or cylindrical Extend data version in snapshot.')
            if version < 30 and (version == 29) != has_custom_zebra_manifest(manifest):
                raise ValueError('Invalid custom Zebra Angle data version in snapshot.')
            if version < 31 and (version == 30) != _uses_v30_data(manifest):
                raise ValueError('Invalid inserted spline point or Path Direction data version in snapshot.')
            if version < 32 and (version == 31) != _uses_v31_data(manifest):
                raise ValueError('Invalid spline end tangent or straight-edge Align data version in snapshot.')
            if version < 33 and (version == 32) != has_component_manifest(manifest, ('sheet_base_flange',)):
                raise ValueError('Invalid Sheet Metal Base Flange data version in snapshot.')
            if version < 34 and (version == 33) != has_component_manifest(manifest, ('plastic_screw_boss',)):
                raise ValueError('Invalid Screw Boss data version in snapshot.')
            if version < 35 and (version == 34) != has_component_manifest(manifest, ('sheet_edge_flange',)):
                raise ValueError('Invalid Sheet Metal Edge Flange data version in snapshot.')
            if version < 36 and (version == 35) != has_component_manifest(manifest, ('sheet_flat_pattern',)):
                raise ValueError('Invalid Sheet Metal Flat Pattern data version in snapshot.')
            meshes = mesh_manifest(manifest.get('meshes', []))
            mesh_entries = {mesh_entry(entry['id']) for entry in meshes}
            group_entries = {mesh_group_entry(entry['id']) for entry in meshes if entry.get('has_face_groups')}
            actual_mesh_entries = {entry.filename for entry in entries if entry.filename.startswith(('meshes/', 'mesh-groups/'))}
            declared = mesh_entries | group_entries
            if version < 37 and (version == 36) != bool(group_entries):
                raise ValueError('Invalid mesh face group data version in snapshot.')
            if (declared != actual_mesh_entries
                    or sum(archive.getinfo(name).file_size for name in declared) > MAX_MESH_BYTES + 8 * MAX_MESHES
                    or any(not 4 <= archive.getinfo(name).file_size <= 4 * MAX_TRIANGLES
                           or archive.getinfo(name).file_size % 4 for name in group_entries)):
                raise ValueError('Invalid or oversized embedded mesh geometry.')
            yield manifest, read, archive
    except (zipfile.BadZipFile, KeyError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError('Invalid or damaged model snapshot.') from exc


def _snapshot_current(manifest, read, archive):
    has_current = manifest.get('has_current', True)
    if type(has_current) is not bool or has_current != ('current.brep' in archive.namelist()):
        raise ValueError('Invalid current geometry in model snapshot.')
    return _read_shape(read('current.brep')) if has_current else None


def load_slicer_snapshot(path, *, include_appearance):
    """Read only the current geometry and the requested slicer metadata."""
    with _snapshot_archive(path) as (manifest, read, archive):
        current = _snapshot_current(manifest, read, archive)
        if current is None or not include_appearance:
            return current, [], [], None
        view = validate_document_view(manifest.get('view'))
        appearances = view.get('body_appearances', [])
        visibility = validate_visibility(manifest.get('visibility'))
        labels = visibility.get('body_labels', [])
        graph = None
        if manifest.get('feature_graph') is not None and (
            any(isinstance(entry['body'], str) for entry in appearances)
            or any('id' in entry for entry in labels)
        ):
            graph = FeatureGraph.from_data(manifest['feature_graph'])
        return current, appearances, labels, graph


def load_snapshot(path, include_planes=False, include_timeline=False, include_feature_graph=False,
                  include_graph_history=False, include_visibility=False, *, include_units=False,
                  include_sketch_draft=False, include_view=False, include_meshes=False, include_canvas_image=False):
    with _snapshot_archive(path) as (manifest, read, archive):
        plane_data = validate_planes(manifest.get('planes', []))
        current = _snapshot_current(manifest, read, archive)
        has_current = current is not None
        histories = []
        for name in ('undo', 'redo'):
            flags = manifest.get(name)
            if not isinstance(flags, list) or len(flags) > MAX_HISTORY or not all(type(x) is bool for x in flags):
                raise ValueError('Invalid model history.')
            histories.append([_read_shape(read(f'{name}/{i}.brep')) if present else None
                              for i, present in enumerate(flags)])
        timeline_data = validate_timeline(manifest.get('timeline'), len(histories[0]), len(histories[1]))
        graph = None
        graph_data = manifest.get('feature_graph')
        if graph_data is not None and (include_feature_graph or not has_current):
            graph = FeatureGraph.from_data(graph_data)
        draft = manifest.get('sketch_draft')
        if draft is not None and (include_sketch_draft or not has_current and graph is None):
            draft = validate_sketch_draft(draft, previous=graph)
        canvas = CanvasImage.load(manifest.get('canvas_image')) if include_canvas_image or not has_current else None
        if not has_current:
            if graph is not None and (graph.latest_solid is not None or any(histories)):
                raise ValueError('Inconsistent parametric document without a solid.')
            if (graph is None and draft is None and canvas is None and not manifest.get('meshes')
                    and not any(shape is not None for history in histories for shape in history)):
                raise ValueError('A snapshot without a solid must contain model history.')
        result = (current, histories[0], histories[1])
        if include_planes:
            result += (plane_data,)
        if include_timeline:
            result += (timeline_data,)
        if include_feature_graph:
            result += (graph,)
        if include_graph_history:
            result += (validate_graph_history(manifest.get('graph_history')),)
        if include_visibility:
            result += (validate_visibility(manifest['visibility']) if 'visibility' in manifest else None,)
        if include_units:
            result += (validate_units(manifest.get('units', 'mm')),)
        if include_sketch_draft:
            result += (draft,)
        if include_view:
            result += (validate_document_view(manifest.get('view')),)
        if include_meshes:
            result += (mesh_document(MeshBody(item['id'], item['name'],
                                             TriangleGeometry.unpack(read(mesh_entry(item['id']))), item['visible'],
                                             read(mesh_group_entry(item['id'])) if item.get('has_face_groups') else b'')
                                     for item in manifest.get('meshes', [])),)
        if include_canvas_image:
            result += (canvas,)
        return result
