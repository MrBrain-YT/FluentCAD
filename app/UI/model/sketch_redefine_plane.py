"""Move a native sketch to an earlier datum while preserving local coordinates."""
from contextvars import ContextVar
from dataclasses import dataclass, replace
import json
import math

import build123d as cad
import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies, sketch_profile_index
from UI.model.sketch_origin_support import ORIGIN_NORMALS, origin_support_parameters

_TOLERANCE = 2.e-7
_MAX_REDEFINE_SUPPORT_FACES = 96
_MAX_ADVANCE_STEPS = 64
_MAX_PAIRED_DATUM_ADVANCE_STEPS = 8
_AXES = ('x_dir', 'y_dir', 'z_dir')
_NATIVE_TYPES = {'line', 'arc', 'circle', 'ellipse', 'spline', 'fit_spline', 'nurbs', 'periodic_nurbs'}


@dataclass(frozen=True)
class PlaneChoice:
    identifier: str
    name: str
    position: int
    shift: tuple
    rotation: float = 0.
    in_plane_shift: bool = False


@dataclass(frozen=True)
class AdvancedDatum:
    datum_id: str
    name: str
    old_position: int
    new_position: int
    affected_ids: tuple
    stationary_datum_ids: tuple = ()
    stationary_pipe_ids: tuple = ()


@dataclass(frozen=True)
class PlaneOriginChoice:
    name: str
    rotation: float
    in_plane_shift: bool

    @property
    def key(self):
        return f'origin:{self.name}'


@dataclass(frozen=True)
class PlaneFaceChoice:
    source_id: str
    source_name: str
    index: int
    rotation: float
    in_plane_shift: bool = False

    @property
    def key(self):
        return f'face:{self.source_id}:{self.index}'


@dataclass(frozen=True)
class PlaneSurfaceChoice:
    source_id: str
    source_name: str
    position: int
    rotation: float
    in_plane_shift: bool

    @property
    def key(self):
        return f'surface:{self.source_id}'


@dataclass(frozen=True)
class SketchRedefinition:
    graph: FeatureGraph
    shift: tuple
    extrusions: tuple
    rotation: float = 0.
    tilt: float = 0.
    fixed_curves: tuple = ()
    reprojected_links: tuple = ()
    resized_extrusions: tuple = ()
    retained_moves: tuple = ()
    moved_inline_curves: tuple = ()
    sweeps: tuple = ()
    revolutions: tuple = ()
    pipes: tuple = ()
    rigid_consumer_ids: tuple = ()
    support_face: PlaneFaceChoice | None = None
    origin_plane: str | None = None
    in_plane_shift: bool = False
    advanced_datum: AdvancedDatum | None = None
    reprojected_origin_guides: int = 0
    local_booleans: tuple = ()
    support_surface: PlaneSurfaceChoice | None = None
    surface_extrusion_ids: tuple = ()
    advanced_surface: AdvancedDatum | None = None
    owned_consumer_bodies: tuple[tuple[str, int], ...] = ()
    fixed_live_curves: tuple = ()
    fixed_pipes: tuple = ()
    fixed_pipe_move_ids: tuple[str, ...] = ()
    fixed_live_points: tuple = ()
    fixed_detached_points: tuple = ()
    fixed_planar_projection_points: tuple = ()
    fixed_cylindrical_projection_points: tuple = ()
    fixed_conical_projection_points: tuple = ()
    fixed_spherical_projection_points: tuple = ()
    fixed_toroidal_projection_points: tuple = ()
    fixed_bezier_projection_points: tuple = ()
    fixed_bspline_projection_points: tuple = ()
    fixed_numerical_projection_points: tuple = ()
    verified_extrusion_ids: tuple = ()
    face_extrusion_ids: tuple = ()
    restored_lost_support: bool = False
    recovered_ids: tuple = ()
    recovered_link_ids: tuple = ()
    native_chain_ids: tuple = ()
    rebound_native_references: int = 0


class SketchFrameChange:
    def __init__(self, source, target):
        self.source = source
        self.target = target
        self.shift = target.origin - source.origin
        self.parallel = all((getattr(source, axis) - getattr(target, axis)).length <= 1.e-9 for axis in _AXES)
        self.location = target.location * source.location.inverse() if not self.parallel else None
        trace = sum(getattr(source, axis).dot(getattr(target, axis)) for axis in _AXES)
        self.in_plane_shift = (self.parallel and self.shift.length > _TOLERANCE
                               and abs(self.shift.dot(source.z_dir)) <= _TOLERANCE)
        self.rotation = 0. if self.parallel else math.degrees(math.acos(max(-1., min(1., (trace - 1.) / 2.))))
        self.tilt = 0. if self.parallel else math.degrees(math.acos(
            max(-1., min(1., source.z_dir.dot(target.z_dir)))))

    def point(self, world):
        return world + self.shift if self.parallel else self.target.from_local_coords(self.source.to_local_coords(world))

    def shape(self, shape):
        return shape.translate(self.shift) if self.parallel else shape.moved(self.location)


def _stationary_point_kind(link):
    from UI.model.sketch_planar_point_projection import PLANAR_POINT_MODES, PLANAR_POINT_VECTOR_MODES
    from UI.model.sketch_planar_vertex_projection import PLANAR_VERTEX_CLOSEST
    from UI.model.sketch_rational_ray_recipes import RAY_RECIPE_BY_MODE
    from UI.model.sketch_round_point_recipe import ROUND_POINT_RECIPE_BY_MODE
    from UI.model.sketch_round_vertex_projection import CURVED_VERTEX_CLOSEST_MODES, curved_vertex_link_family
    from UI.model.sketch_tilted_ellipse_cone import TILTED_CONE_CORNER_POINT_MODES
    from UI.model.sketch_generic_trimmed_closest import GENERIC_NUMERICAL_POINT_MODES

    if link.get('operation') != 'project_surface' or not {'id', 'target_face'} <= link.keys():
        return None
    mode = link.get('direction_mode')
    if mode in GENERIC_NUMERICAL_POINT_MODES:
        return 'numerical_projection'
    if mode in TILTED_CONE_CORNER_POINT_MODES and 'curve' in link:
        return 'conical_corner'
    if ray := RAY_RECIPE_BY_MODE.get(mode):
        return f'{ray.family}_projection'
    if mode in (*PLANAR_POINT_MODES, *PLANAR_POINT_VECTOR_MODES, PLANAR_VERTEX_CLOSEST):
        return 'planar_projection'
    if mode in CURVED_VERTEX_CLOSEST_MODES:
        recipe = curved_vertex_link_family(link).recipe
    else:
        recipe = ROUND_POINT_RECIPE_BY_MODE.get(mode)
    if recipe is not None:
        return {
            cad.GeomType.CYLINDER: 'cylindrical_projection',
            cad.GeomType.CONE: 'conical_projection',
            cad.GeomType.SPHERE: 'spherical_projection',
            cad.GeomType.TORUS: 'toroidal_projection',
            cad.GeomType.BEZIER: 'bezier_projection',
            cad.GeomType.BSPLINE: 'bspline_projection',
        }.get(recipe.face_kind)
    return None


def _live_stationary_point(link):
    return _stationary_point_kind(link) is not None


def _live_stationary_single_curve(mode):
    from UI.model.sketch_cylinder_spatial_spline import CYLINDER_SPATIAL_SPLINE_INTERIOR_MODES
    from UI.model.sketch_spline_cylinder_side import SPLINE_CYLINDER_GENERATOR_MODES
    from UI.model.sketch_spline_cylinder_rim import SPLINE_CYLINDER_RIM_MODES
    from UI.model.sketch_tilted_ellipse_cone import (
        TILTED_ELLIPSE_CONE_INTERIOR_MODES, TILTED_ELLIPSE_CONE_SECTOR_CLOSEST,
        TILTED_ELLIPSE_CONE_RIM_MODES, TILTED_ELLIPSE_CONE_SECTOR_START_RIM,
        TILTED_ELLIPSE_CONE_SECTOR_END_RIM, TILTED_ELLIPSE_CONE_SINGLE_SIDE_MODES,
        TILTED_CLOSED_ELLIPSE_CONE_CLOSEST, TILTED_CLOSED_ELLIPSE_CONE_START_RIM, TILTED_CLOSED_ELLIPSE_CONE_END_RIM,
    )
    from UI.model.sketch_tilted_ellipse_cylinder import (
        TILTED_ELLIPSE_CYLINDER_CLOSEST, TILTED_ELLIPSE_CYLINDER_SECTOR_CLOSEST, TILTED_ELLIPSE_SINGLE_RIM_MODES,
    )

    if mode in (*TILTED_ELLIPSE_CONE_INTERIOR_MODES, TILTED_ELLIPSE_CONE_SECTOR_CLOSEST):
        return cad.GeomType.BSPLINE, 'curve', mode == TILTED_CLOSED_ELLIPSE_CONE_CLOSEST
    if mode in (*TILTED_ELLIPSE_CONE_RIM_MODES, TILTED_ELLIPSE_CONE_SECTOR_START_RIM,
                TILTED_ELLIPSE_CONE_SECTOR_END_RIM):
        return cad.GeomType.CIRCLE, 'curve', mode in (TILTED_CLOSED_ELLIPSE_CONE_START_RIM, TILTED_CLOSED_ELLIPSE_CONE_END_RIM)
    if mode in TILTED_ELLIPSE_CONE_SINGLE_SIDE_MODES:
        return cad.GeomType.LINE, 'curve', False
    if mode == TILTED_ELLIPSE_CYLINDER_CLOSEST:
        return cad.GeomType.ELLIPSE, 'line', None
    if mode == TILTED_ELLIPSE_CYLINDER_SECTOR_CLOSEST:
        return cad.GeomType.ELLIPSE, 'line', False
    if mode in SPLINE_CYLINDER_GENERATOR_MODES:
        return cad.GeomType.LINE, 'line', False
    if mode in CYLINDER_SPATIAL_SPLINE_INTERIOR_MODES:
        return cad.GeomType.BEZIER, 'curve', False
    if mode in SPLINE_CYLINDER_RIM_MODES:
        return cad.GeomType.CIRCLE, 'arc', False
    if mode in TILTED_ELLIPSE_SINGLE_RIM_MODES:
        return cad.GeomType.CIRCLE, 'arc', None
    return None


def _live_stationary_brep_include(link):
    """Only one exact B-rep edge rebound by its own stable source recipe."""
    reference = link.get('reference')
    fallback = link.get('fallback')
    return (link.get('operation') == 'include' and link.get('kind') == 'edge'
            and isinstance(reference, dict) and reference.get('version') == 3
            and reference.get('kind') == 'edge' and reference.get('feature_id') == link.get('source_id')
            and isinstance(reference.get('body_id'), str) and bool(reference['body_id'])
            and isinstance(fallback, dict) and fallback.get('space') == 'model'
            and isinstance(fallback.get('edges'), list) and len(fallback['edges']) == 1
            and fallback.get('points') == [])


def _live_stationary_named_include(link):
    """Only an unambiguous native sketch entity, not a derived or anonymous source."""
    if (link.get('operation') != 'include' or link.get('kind') != 'sketch_curve'
            or 'curve_reference' in link or not isinstance(link.get('curve'), str)):
        return False
    try:
        recipe = json.loads(link['curve'])
    except (TypeError, ValueError):
        return False
    if (not isinstance(recipe, list) or not 2 <= len(recipe) <= 3
            or not isinstance(recipe[0], str) or recipe[0] not in _NATIVE_TYPES
            or not isinstance(recipe[1], list) or not 1 <= len(recipe[1]) <= 128
            or any(not isinstance(name, str) or not name for name in recipe[1])):
        return False
    if recipe[0] != 'line' and (len(recipe) != 3 or type(recipe[2]) is not int or recipe[2] < 0):
        return False
    if recipe[0] == 'line' and (len(recipe) != 2 or len(recipe[1]) != 2):
        return False
    fallback = link.get('fallback')
    return (isinstance(fallback, dict) and fallback.get('space') == 'model'
            and isinstance(fallback.get('edges'), list) and len(fallback['edges']) == 1
            and fallback.get('points') == [])


def _qualify_live_named_include_sources(graph, receiver):
    from UI.model.component_sketch_scope import read_sketch_scope

    for link in receiver.parameters.get('links', ()):
        if not _live_stationary_named_include(link):
            continue
        if link['id'] in graph.link_issues.get(receiver.id, {}):
            raise ValueError('Resolve the lost projections before redefining the sketch plane.')
        source = graph.feature_step(link.get('source_id'))
        if (source is None or source.kind != 'planar_sketch' or read_sketch_scope(source.parameters) is not None
                or not graph.feature_precedes(source.id, receiver.id)):
            raise ValueError('This included curve needs an earlier, independent native sketch source.')
        result = graph.results.get(source.id)
        curves = getattr(result, 'projectable_curves', ())
        if sum(name == link['curve'] for name, _ in curves) != 1:
            raise ValueError('Restore the original named included sketch curve before changing planes.')


def _tracked_face_trim_mode(mode):
    from UI.model.tracked_generic_trim_sections import TRACKED_GENERIC_TRIM
    from UI.model.tracked_physical_open_sections import TRACKED_PHYSICAL_OPEN_SECTION
    from UI.model.tracked_physical_seam_sections import TRACKED_PHYSICAL_SEAM_SECTION
    from UI.model.tracked_closed_revolution_section import TRACKED_CLOSED_REVOLUTION_SECTION
    from UI.model.exact_revolution_plane_section import EXACT_REVOLUTION_PLANE_SECTION

    return mode in (TRACKED_GENERIC_TRIM, TRACKED_PHYSICAL_OPEN_SECTION,
                    TRACKED_PHYSICAL_SEAM_SECTION, TRACKED_CLOSED_REVOLUTION_SECTION, EXACT_REVOLUTION_PLANE_SECTION)



def _interior_reference_mode(mode):
    from UI.model.tracked_convex_interior_section import INTERIOR_REFERENCE_MODES
    return mode in INTERIOR_REFERENCE_MODES


def _tracked_face_replay_mode(mode):
    # Closed seam-independent references are reviewed for direct earlier
    # datums only. They are not certified trim paths for alternate supports.
    return _tracked_face_trim_mode(mode) or _interior_reference_mode(mode)


def _witnessed_stationary_face_pair(link):
    from UI.model.exact_sphere_pair_section import (
        SPHERE_PAIR_ANCHOR, SPHERE_PAIR_SECTION, valid_sphere_pair_anchor, valid_sphere_pair_roles,
    )
    from UI.model.exact_spherical_patch_pair_section import (
        SPHERICAL_PATCH_PAIR_SECTION, valid_spherical_patch_pair_roles,
    )
    from UI.model.spherical_seam_normalization import SPHERICAL_SEAM_NORMALIZED_ARCS
    from UI.model.tracked_generic_cylinder_rails import TRACKED_GENERIC_CYLINDER_RAILS
    from UI.model.tracked_generic_spherical_arcs import TRACKED_GENERIC_SPHERICAL_ARCS

    from UI.model.tracked_generic_trim_sections import (
        GENERIC_TRIM_ENDPOINTS, GENERIC_TRIM_PLATE_ELLIPSE, TRACKED_GENERIC_TRIM, valid_tracked_trim_layout, validate_generic_trim_endpoints,
    )

    from UI.model.tracked_physical_open_sections import TRACKED_PHYSICAL_OPEN_SECTION, validate_physical_open_link
    from UI.model.tracked_physical_seam_sections import TRACKED_PHYSICAL_SEAM_SECTION, validate_physical_seam_link
    from UI.model.tracked_closed_revolution_section import TRACKED_CLOSED_REVOLUTION_SECTION, validate_closed_revolution_link
    from UI.model.exact_revolution_plane_section import EXACT_REVOLUTION_PLANE_SECTION, validate_revolution_section_link

    from UI.model.tracked_convex_interior_section import (
        TRACKED_CONVEX_INTERIOR_SECTION, TRACKED_CONVEX_GRAPH_SECTION,
        validate_convex_interior_link, validate_convex_graph_link,
    )
    from UI.model.tracked_partitioned_interior_section import TRACKED_PARTITIONED_INTERIOR_SECTION,validate_partitioned_link
    validators = {
        TRACKED_PARTITIONED_INTERIOR_SECTION: validate_partitioned_link,
        TRACKED_CONVEX_INTERIOR_SECTION: validate_convex_interior_link,
        TRACKED_CONVEX_GRAPH_SECTION: validate_convex_graph_link,
        TRACKED_PHYSICAL_OPEN_SECTION: validate_physical_open_link,
        TRACKED_PHYSICAL_SEAM_SECTION: validate_physical_seam_link,
        TRACKED_CLOSED_REVOLUTION_SECTION: validate_closed_revolution_link,
        EXACT_REVOLUTION_PLANE_SECTION: validate_revolution_section_link,
    }
    if link.get('direction_mode') in validators:
        try:
            if not isinstance(link.get('id'), str) or not link['id']:
                return False
            validators[link['direction_mode']](link)
        except (ValueError, KeyError, TypeError):
            return False
        return True
    if link.get('direction_mode') == TRACKED_GENERIC_TRIM:
        try:
            owners = link.get(GENERIC_TRIM_ENDPOINTS)
            if not isinstance(link.get('id'), str) or not valid_tracked_trim_layout(link.get('section_topology'), owners, ellipse=link.get(GENERIC_TRIM_PLATE_ELLIPSE) is True):
                return False
            validate_generic_trim_endpoints(owners, (link.get('source_face'), link.get('target_face')))
        except (ValueError, KeyError, TypeError):
            return False
        return True
    fields = {'id', 'source_face', 'target_face', 'section_topology', 'section_roles'}
    if not fields <= link.keys():
        return False
    mode = link.get('direction_mode')
    if mode == SPHERE_PAIR_SECTION:
        return (valid_sphere_pair_anchor(link.get(SPHERE_PAIR_ANCHOR))
                and valid_sphere_pair_roles(link['section_roles'], link['section_topology']))
    if mode == SPHERICAL_PATCH_PAIR_SECTION:
        return (valid_sphere_pair_anchor(link.get(SPHERE_PAIR_ANCHOR))
                and valid_spherical_patch_pair_roles(link['section_roles'], link['section_topology']))
    return mode in (TRACKED_GENERIC_CYLINDER_RAILS, TRACKED_GENERIC_SPHERICAL_ARCS, SPHERICAL_SEAM_NORMALIZED_ARCS)


def _weighted_sketch_pair_mode(mode):
    from UI.model.exact_multi_reversing_sketch_section import EXACT_MULTI_PROJECTIVE_SKETCH_SECTION
    from UI.model.exact_paired_reversing_sketch_section import (
        EXACT_ALIGNED_PROJECTIVE_SKETCH_SECTION, EXACT_PIECEWISE_PROJECTIVE_SKETCH_SECTION,
    )
    from UI.model.exact_projective_reversing_sketch_section import EXACT_PROJECTIVE_REVERSING_SKETCH_SECTION

    return mode in (EXACT_PROJECTIVE_REVERSING_SKETCH_SECTION, EXACT_PIECEWISE_PROJECTIVE_SKETCH_SECTION,
                    EXACT_ALIGNED_PROJECTIVE_SKETCH_SECTION, EXACT_MULTI_PROJECTIVE_SKETCH_SECTION)


def _elliptic_fixed_projection(link):
    from UI.model.project_to_surface import ELLIPTIC_SPLINE_MODES
    from UI.model.sketch_projection_support import SURFACE_SUPPORT_REFERENCE
    from UI.model.sketch_spline_elliptic_closest import ELLIPTIC_SPLINE_WITNESS

    target = link.get('target_face')
    if not (link.get('operation') == 'project_surface' and link.get('kind') == 'sketch_curve'
            and link.get('direction_mode') in ELLIPTIC_SPLINE_MODES and ELLIPTIC_SPLINE_WITNESS in link
            and {'id', 'source_id', 'curve', 'section_topology'} <= link.keys() and isinstance(target, dict)):
        return False
    return ((set(target) == {'kind', 'feature_id', 'geometry'} and target['kind'] == SURFACE_SUPPORT_REFERENCE
             and target['geometry'] == 'PLANE')
            or (target.get('kind') == 'face' and target.get('version') == 3
                and target.get('body_frame') is True and target.get('track_survivors') is False
                and isinstance(target.get('body_id'), str) and isinstance(target.get('feature_id'), str)))


def _axial_rim_fixed_projection(link):
    from UI.model.cylinder_axial_projection_link import CYLINDER_AXIAL_RIM_WITNESS
    from UI.model.sketch_piecewise_cylinder_closest import PIECEWISE_CYLINDER_CLOSEST

    return (link.get('operation') == 'project_surface' and link.get('kind') == 'sketch_curve'
            and link.get('direction_mode') == PIECEWISE_CYLINDER_CLOSEST
            and CYLINDER_AXIAL_RIM_WITNESS in link)


def _planar_spline_boundary_fixed_projection(link):
    from UI.model.project_to_surface import PLANAR_CLOSEST
    from UI.model.sketch_planar_spline_boundary_path import (
        PLANAR_SPLINE_BOUNDARY_WITNESS,validate_planar_spline_boundary_witness,
    )

    if (link.get('operation')!='project_surface' or link.get('direction_mode')!=PLANAR_CLOSEST
            or PLANAR_SPLINE_BOUNDARY_WITNESS not in link):
        return False
    try:
        validate_planar_spline_boundary_witness(link)
    except ValueError:
        return False
    return True


def _prove_current_world_curves(link, sketch, geometry):
    from UI.model.sketch_curve_identity import same_native_planar_curve

    prefix = f"{link['id']}:"
    current = tuple((name, edge) for name, edge in sketch.linked_edges if name.startswith(prefix))
    if (not geometry.spatial or geometry.points or len(geometry.edges) != len(current)
            or not current or any(name != actual_name
                or not same_native_planar_curve(edge, actual, cad.Plane.XY)
                or (edge.position_at(0.) - actual.position_at(0.)).length > _TOLERANCE
                or (edge.position_at(1.) - actual.position_at(1.)).length > _TOLERANCE
                for (name, edge), (actual_name, actual) in zip(geometry.edges, current, strict=True))):
        raise ValueError('Restore the original directed section before changing the sketch plane.')


def _root_native_section_source(graph, receiver, identifier):
    from UI.model.component_datum_scope import read_datum_scope
    from UI.model.component_sketch_scope import read_sketch_scope

    source = graph.feature_step(identifier)
    anchor = graph.feature_step(source.input_id) if source is not None else None
    return (source is not None and source.kind == 'planar_sketch' and not source.suppressed
            and source.id not in graph.blocked and not graph.link_issues.get(source.id)
            and graph.feature_precedes(source.id, receiver.id)
            and read_sketch_scope(source.parameters) is None and anchor is not None
            and anchor.kind == 'datum_plane' and not anchor.suppressed and anchor.id not in graph.blocked
            and read_datum_scope(anchor.parameters) is None)


def _independent_native_profile_extrusion(graph, target, solid, names, reference):
    """Prove a root new-body extrusion; the caller checks its exact pinned face."""
    from UI.model.direct_document_mode import direct_document_root

    if (direct_document_root(graph) is not None or target.kind != 'extrude'
            or target.parameters.get('operation', 'new_body') != 'new_body'
            or target.parameters.get('base_id') is not None or target.input_id is None
            or feature_dependencies(target) != {target.input_id}
            or not _root_native_section_source(graph, target, target.input_id)
            or not callable(getattr(solid, 'solids', None)) or len(solid.solids()) != 1
            or tuple(names) != (f'body:{target.id}',) or reference.get('body_id') != names[0]):
        return False
    profile = graph.feature_step(target.input_id)
    planar = graph.results.get(profile.id)
    if (profile.parameters.get('links') or profile.parameters.get('detached_links')
            or graph.link_issues.get(profile.id) or planar is None):
        return False
    index = sketch_profile_index(planar, target.parameters)
    return (isinstance(key := target.parameters.get('profile_key'), str)
            and index < len(planar.profile_keys) and planar.profile_keys[index] == key)


def _qualify_elliptic_projection_sources(graph, receiver, sketch):
    from UI.model.direct_document_mode import direct_document_root
    from UI.model.project_to_surface import rebuild_surface_projection, resolve_projection_face, validate_surface_projection
    from UI.model.sketch_projection_support import SURFACE_SUPPORT_REFERENCE
    from UI.model.sketch_spline_elliptic_closest import is_elliptic_spline_support

    links = tuple(link for link in receiver.parameters.get('links', ()) if _elliptic_fixed_projection(link))
    if not links:
        return
    order = {step.id: i for i, step in enumerate(graph.features)}
    if direct_document_root(graph) is not None or len(links) > 2:
        raise ValueError('Keep at most two live spline projections on earlier independent elliptical faces.')
    for link in links:
        if link['id'] in graph.link_issues.get(receiver.id, {}):
            raise ValueError('Restore the live spatial reference before changing the sketch plane.')
        validate_surface_projection(link)
        source_id, target_id = link['source_id'], link['target_face']['feature_id']
        target = graph.feature_step(target_id)
        support = graph.results.get(target_id)
        reference = link['target_face']
        names = graph.body_names.get(target_id, ())
        if (not {source_id, target_id} <= feature_dependencies(receiver)
                or not _root_native_section_source(graph, receiver, source_id)
                or target is None or target.suppressed or target.id in graph.blocked or graph.link_issues.get(target.id)
                or not graph.feature_precedes(target.id, receiver.id)):
            raise ValueError('Keep the earlier native spline and its independent elliptical face when redefining this plane.')
        independent = (_independent_root_patch(graph, graph.features[:order[target.id]], target)
                       if reference['kind'] == SURFACE_SUPPORT_REFERENCE
                       else _independent_native_profile_extrusion(graph, target, support, names, reference))
        if not independent or not is_elliptic_spline_support(resolve_projection_face(reference, support, names)):
            raise ValueError('Keep the earlier native spline and its independent elliptical face when redefining this plane.')
        geometry = rebuild_surface_projection(link, graph.results[source_id], support, names)
        _prove_current_world_curves(link, sketch, geometry)


def _qualify_planar_spline_boundary_sources(graph, receiver, sketch):
    """Review the actual independent named line and original planar trim donor."""
    from UI.model.direct_document_mode import direct_document_root
    from UI.model.project_to_surface import rebuild_surface_projection,validate_surface_projection

    links=tuple(filter(_planar_spline_boundary_fixed_projection,receiver.parameters.get('links',())))
    if not links:
        return
    message='Keep the earlier sketch segment and its original independent planar spline boundary.'
    if len(links)!=1 or direct_document_root(graph) is not None:
        raise ValueError(message)
    link,=links
    validate_surface_projection(link)
    source_id,target_id=link['source_id'],link['target_face']['feature_id']
    source,target=graph.feature_step(source_id),graph.feature_step(target_id)
    body=graph.results.get(target_id)
    names=graph.body_names.get(target_id,())
    if (link['id'] in graph.link_issues.get(receiver.id,{})
            or not {source_id,target_id}<=feature_dependencies(receiver)
            or not _root_native_section_source(graph,receiver,source_id)
            or source.parameters.get('links') or source.parameters.get('detached_links')
            or target is None or target.suppressed or target_id in graph.blocked or graph.link_issues.get(target_id)
            or not graph.feature_precedes(target_id,receiver.id) or not isinstance(body,cad.Shape)
            or not body.is_valid or len(body.solids())!=1
            or tuple(names)!=(link['target_face']['body_id'],)):
        raise ValueError(message)
    _check_fixed_root_datum(graph.feature_step(source.input_id),set())
    root=target
    if target.kind=='move':
        placement=target.parameters
        if (not placement or set(placement)-{'translation','rotation'}
                or any(not isinstance(vector,(tuple,list)) or len(vector)!=3
                       or any(type(value) not in (int,float) or not math.isfinite(value) for value in vector)
                       for vector in placement.values())
                or feature_dependencies(target)!={target.input_id}):
            raise ValueError(message)
        root=graph.feature_step(target.input_id)
        if (root is None or not graph.feature_precedes(root.id,target_id)
                or tuple(graph.body_names.get(root.id,()))!=tuple(names)):
            raise ValueError(message)
    root_body=graph.results.get(root.id)
    if (root.kind!='frozen_body' or root.suppressed or root.id in graph.blocked or graph.link_issues.get(root.id)
            or root.input_id is not None or set(root.parameters)!={'brep'}
            or feature_dependencies(root) or not isinstance(root_body,cad.Solid) or not root_body.is_valid):
        raise ValueError(message)
    geometry=rebuild_surface_projection(link,graph.results[source_id],body,names)
    if (not geometry.planar_spline_boundary or link['id']+':curve' not in sketch.live_planar_spline_boundaries):
        raise ValueError(message)
    _prove_current_world_curves(link,sketch,geometry)


def _qualify_axial_rim_projection_sources(graph, receiver, sketch):
    """Prove the live route from an earlier native line and independently owned cylinder."""
    from UI.model.direct_document_mode import direct_document_root
    from UI.model.project_to_surface import rebuild_surface_projection, validate_surface_projection

    links = tuple(filter(_axial_rim_fixed_projection, receiver.parameters.get('links', ())))
    if not links:
        return
    message = 'Keep the earlier sketch segment and its original independent cylinder rims.'
    if len(links) != 1 or direct_document_root(graph) is not None:
        raise ValueError(message)
    link, = links
    validate_surface_projection(link)
    source_id, target_id = link['source_id'], link['target_face']['feature_id']
    source, target = graph.feature_step(source_id), graph.feature_step(target_id)
    body = graph.results.get(target_id)
    names = graph.body_names.get(target_id, ())
    if (link['id'] in graph.link_issues.get(receiver.id, {})
            or not {source_id, target_id} <= feature_dependencies(receiver)
            or not _root_native_section_source(graph, receiver, source_id)
            or source.parameters.get('links') or source.parameters.get('detached_links')
            or target is None or target.suppressed
            or target_id in graph.blocked or graph.link_issues.get(target_id)
            or not graph.feature_precedes(target_id, receiver.id)
            or not callable(getattr(body, 'solids', None))):
        raise ValueError(message)
    reference = link['target_face']
    frozen = (target.kind == 'frozen_body' and set(target.parameters) == {'brep'}
              and target.input_id is None and not (feature_dependencies(target) - {None})
              and isinstance(body, cad.Solid) and body.is_valid
              and tuple(names) == (reference['body_id'],))
    if not frozen and not _independent_native_profile_extrusion(graph, target, body, names, reference):
        raise ValueError(message)
    replayed = rebuild_surface_projection(link, graph.results[source_id], body, names)
    _prove_current_world_curves(link, sketch, replayed)


def _qualify_weighted_sketch_pair_sources(graph, receiver, sketch):
    """Replay both earlier native supports before preserving a world-space branch."""
    from UI.model.direct_document_mode import direct_document_root
    from UI.model.project_to_surface import rebuild_surface_projection, validate_surface_projection

    for link in receiver.parameters.get('links', ()):
        if not _weighted_sketch_pair_mode(link.get('direction_mode')):
            continue
        if (direct_document_root(graph) is not None
                or link['id'] in graph.link_issues.get(receiver.id, {})):
            raise ValueError('Restore the live spatial reference before changing the sketch plane.')
        validate_surface_projection(link)
        parents = (link['source_id'], link['target_sketch']['feature_id'])
        if (not set(parents) <= feature_dependencies(receiver)
                or not all(_root_native_section_source(graph, receiver, owner) for owner in parents)):
            raise ValueError('Keep both original independent sketch supports when redefining this plane.')
        first, second = (graph.results.get(owner) for owner in parents)
        geometry = rebuild_surface_projection(link, first, second, None)
        _prove_current_world_curves(link, sketch, geometry)


# Only the synchronous support-list collection may reuse a successful replay.
# Preview/apply runs outside this scope and always revalidates the actual graph.
_TRACKED_CHOICE_PROOF = ContextVar('tracked_redefine_choice_proof', default=None)


class _TrackedChoiceProof:
    def __init__(self, graph, sketch_id):
        self.graph = graph
        self.sketch_id = sketch_id
        self.snapshot = None
        self.receiver = None
        self.sources = ()
        self.groups = None

    @staticmethod
    def _state(graph):
        # FeatureGraph commits/rebuilds replace these objects. Keep references
        # rather than integer ids, so a later object cannot reuse an old id.
        return (graph._features, graph.results, graph.body_names, graph.blocked, graph.link_issues)

    def replay(self, graph, receiver, sketch):
        if (graph is not self.graph or receiver.id != self.sketch_id
                or sketch is not graph.results.get(receiver.id)):
            return _replay_tracked_face_sources(graph, receiver, sketch)
        try:
            owners = tuple(sorted({link[field]['feature_id'] for link in receiver.parameters.get('links', ())
                                   if _tracked_face_replay_mode(link.get('direction_mode'))
                                   for field in ('source_face', 'target_face')}))
        except (KeyError, TypeError):
            return _replay_tracked_face_sources(graph, receiver, sketch)
        if not owners:
            return ()
        state = self._state(graph)
        sources = tuple((identity, graph.results.get(identity), tuple(graph.body_names.get(identity, ())),
                         graph.blocked.get(identity), dict(graph.link_issues.get(identity, {})))
                        for identity in (*owners, receiver.id))
        if (self.groups is not None and self.snapshot is not None
                and all(left is right for left,right in zip(state,self.snapshot,strict=True))
                and receiver == self.receiver and sketch is graph.results.get(receiver.id)
                and len(sources) == len(self.sources)
                and all(a[0] == b[0] and a[1] is b[1] and a[2:] == b[2:]
                        for a,b in zip(sources,self.sources,strict=True))):
            return self.groups
        result = _replay_tracked_face_sources(graph, receiver, sketch)
        self.snapshot, self.receiver, self.sources, self.groups = state, receiver, sources, result
        return result


def _qualify_tracked_face_sources(graph, receiver, sketch):
    """Reuse only a successful proof inside one current support-list operation."""
    scope = _TRACKED_CHOICE_PROOF.get()
    return (_replay_tracked_face_sources(graph, receiver, sketch) if scope is None else
            scope.replay(graph, receiver, sketch))


def _replay_tracked_face_sources(graph, receiver, sketch):
    """Replay the actual earlier owned solids and named trim branches before changing supports."""
    from UI.model.direct_document_mode import direct_document_root
    from UI.model.project_to_surface import rebuild_surface_projection, validate_surface_projection
    groups = []
    for link in receiver.parameters.get('links', ()):
        if not _tracked_face_replay_mode(link.get('direction_mode')):
            continue
        if direct_document_root(graph) is not None or link['id'] in graph.link_issues.get(receiver.id, {}):
            raise ValueError('Restore the original directed section before changing the sketch plane.')
        validate_surface_projection(link)
        owners = (link['source_face']['feature_id'], link['target_face']['feature_id'])
        if not set(owners) <= feature_dependencies(receiver):
            raise ValueError('Keep both original model faces when redefining the sketch plane.')
        for owner_id, field in zip(owners, ('source_face', 'target_face'), strict=True):
            owner = graph.feature_step(owner_id)
            if (owner is None or owner.suppressed or owner.id in graph.blocked or graph.link_issues.get(owner.id)
                    or not graph.feature_precedes(owner_id, receiver.id) or owner_id not in graph.results
                    or link[field]['body_id'] not in graph.body_names.get(owner_id, ())):
                raise ValueError('Keep both original model faces when redefining the sketch plane.')
        first, second = owners
        geometry = rebuild_surface_projection(link, graph.results[first], graph.results[second],
                                              graph.body_names[second], source_names=graph.body_names[first])
        _prove_current_world_curves(link, sketch, geometry)
        if _interior_reference_mode(link['direction_mode']):
            if not geometry.interior_reference_section or any(
                    name not in sketch.interior_reference_sections for name,_ in geometry.edges):
                raise ValueError('Restore the original closed interior reference before changing the sketch plane.')
        groups.append(tuple(geometry.edges))
    return tuple(groups)


def _reviewed_tracked_trim(graph, sketch_id):
    """Review disjoint exact live trim groups before offering alternate supports."""
    from OCP.Standard import Standard_Failure

    from UI.model.component_sketch_scope import read_sketch_scope
    step = graph.feature_step(sketch_id)
    sketch = graph.results.get(sketch_id)
    if (step is None or step.kind != 'planar_sketch' or sketch is None or step.suppressed
            or read_sketch_scope(step.parameters) is not None or step.parameters.get('detached_links')):
        return False
    links = step.parameters.get('links', ())
    if (not 1 <= len(links) <= 2 or any(not _tracked_face_trim_mode(link.get('direction_mode')) for link in links)
            or len({link.get('id') for link in links}) != len(links)):
        return False
    try:
        groups = _qualify_tracked_face_sources(graph, step, sketch)
        if len(groups) != len(links):
            return False
        # The alternate-support review must not treat a second coincident or
        # touching spatial reference as independent merely due to a new name.
        if len(groups) == 2 and any(not math.isfinite(distance := edge.distance_to(other)) or distance <= _TOLERANCE
                                   for _,edge in groups[0] for _,other in groups[1]):
            return False
    except (ValueError, KeyError, IndexError, RuntimeError, Standard_Failure):
        return False
    return True


def _reviewed_independent_sketch_pair(link):
    from UI.model.exact_affine_sketch_section import EXACT_STATION_SKETCH_MODES
    from UI.model.tracked_two_sketch_sections import TRACKED_TWO_SKETCH_SECTION

    if link.get('operation') != 'project_surface' or link.get('kind') != 'sketch_curve':
        return False
    # These world-space sections depend only on their two authored sources.
    # A fitted group qualifies only with its explicit saved boundary identities.
    mode = link.get('direction_mode')
    fields = {'id', 'curve', 'target_sketch', 'section_topology'}
    if mode == TRACKED_TWO_SKETCH_SECTION or _weighted_sketch_pair_mode(mode):
        return (fields | {'section_roles'}) <= link.keys()
    return mode in EXACT_STATION_SKETCH_MODES and fields <= link.keys()


def _generic_fixed_curve(link):
    from UI.model.sketch_generic_trimmed_closest import GENERIC_APPROXIMATE_CURVE_CLOSEST
    return (link.get('operation') == 'project_surface'
            and link.get('direction_mode') == GENERIC_APPROXIMATE_CURVE_CLOSEST
            and {'id','curve','source_id','target_face'} <= link.keys())


def _reference_only_approximate(sketch, name):
    from UI.model.sketch_projection_curves import projectable_sketch_curves
    from UI.model.thin_tangent_chain import candidate_curves

    key = 'derived:' + name
    return (name not in sketch.reference_section_curves and name not in sketch.live_planar_spline_boundaries
            and name not in sketch.live_closed_revolution_sections
            and key not in dict(projectable_sketch_curves(sketch))
            and key not in candidate_curves(sketch,spatial_sections=True,embedded_spatial=True))


def _qualify_generic_curve_sources(graph, step, sketch):
    from UI.model.component_sketch_scope import read_sketch_scope
    from UI.model.project_to_surface import rebuild_surface_projection, surface_projection_target_id
    from UI.model.sketch_curve_identity import same_native_planar_curve
    from UI.model.sketch_generic_trimmed_closest import GENERIC_APPROXIMATE_TOLERANCE, verify_generic_approximate_cache

    message = 'Restore the live approximate closest curve before changing the sketch plane.'
    for link in step.parameters.get('links', ()):
        if not _generic_fixed_curve(link):
            continue
        parent, target = link['source_id'], surface_projection_target_id(link)
        if link['id'] in graph.link_issues.get(step.id,{}) or not {parent,target} <= feature_dependencies(step):
            raise ValueError(message)
        for identifier in (parent,target):
            source = graph.feature_step(identifier)
            if (source is None or source.suppressed or identifier not in graph.results
                    or identifier in graph.blocked or graph.link_issues.get(identifier)
                    or not graph.feature_precedes(identifier, step.id)
                    or source.kind == 'planar_sketch' and read_sketch_scope(source.parameters) is not None):
                raise ValueError(message)
        actual = _stationary_live_section(link,sketch)
        rebuilt = rebuild_surface_projection(link,graph.results[parent],graph.results[target],graph.body_names.get(target),
                            source_names=graph.body_names.get(parent),direction_results=graph.results,
                            direction_body_names=graph.body_names)
        verify_generic_approximate_cache(link,rebuilt)
        review = rebuilt.approximation_review
        # A reviewed nearest run may contain several actual native edges,
        # omit a stationary vertex, or split only at one original seam.
        # Reprove every saved name and actual curve in its authored order.
        if (review is None or review[0] != link[GENERIC_APPROXIMATE_TOLERANCE]
                or not math.isfinite(review[1]) or not 0. <= review[1] <= review[0]
                or tuple(actual) != tuple(name for name,_ in rebuilt.edges)
                or any(not same_native_planar_curve(edge,actual[name],cad.Plane.XY)
                       for name,edge in rebuilt.edges)):
            raise ValueError(message)


def _live_stationary_reference(link, *, allow_direct_native=False):
    from UI.model.exact_closed_conic_sketch_section import EXACT_CLOSED_CONIC_RAIL_SECTION, EXACT_CLOSED_CONIC_SKETCH_SECTION
    from UI.model.exact_matched_conic_sketch_section import (
        EXACT_MATCHED_CLOSED_CONIC_SKETCH_SECTION, EXACT_MATCHED_CONIC_SKETCH_SECTION,
        EXACT_MATCHED_MIXED_CONIC_SKETCH_SECTION,
    )
    from UI.model.exact_open_conic_sketch_section import EXACT_OPEN_CONIC_ARC_SECTION, EXACT_OPEN_CONIC_RAIL_SECTION
    from UI.model.exact_periodic_spline_line_section import (
        EXACT_PERIODIC_SPLINE_LINE_SECTION, EXACT_PERIODIC_SPLINE_RAIL_SECTION,
    )
    from UI.model.exact_spline_line_sketch_section import EXACT_SPLINE_LINE_RAIL_SECTION, EXACT_SPLINE_LINE_SKETCH_SECTION
    from UI.model.sketch_central_spline_sphere import CENTRAL_SPLINE_SPHERE_MODES, CENTRAL_SPLINE_SPHERE_SECTION_MODES

    if link.get('operation') == 'include':
        return allow_direct_native and (_live_stationary_brep_include(link) or _live_stationary_named_include(link))
    if link.get('operation') != 'project_surface':
        return False
    mode = link.get('direction_mode')
    if mode in (EXACT_PERIODIC_SPLINE_LINE_SECTION, EXACT_PERIODIC_SPLINE_RAIL_SECTION):
        return {'id', 'curve', 'target_sketch', 'section_topology'} <= link.keys()
    if allow_direct_native and _generic_fixed_curve(link):
        return True
    if allow_direct_native and (_reviewed_independent_sketch_pair(link) or _elliptic_fixed_projection(link)
                                or _axial_rim_fixed_projection(link) or _planar_spline_boundary_fixed_projection(link)):
        return True
    if allow_direct_native:
        from UI.model.exact_sphere_pair_section import SPHERE_PAIR_SECTION
        from UI.model.exact_spherical_patch_pair_section import SPHERICAL_PATCH_PAIR_SECTION

        if mode in (SPHERE_PAIR_SECTION, SPHERICAL_PATCH_PAIR_SECTION):
            return _witnessed_stationary_face_pair(link)
        if _live_stationary_point(link) or _witnessed_stationary_face_pair(link):
            return True
        if _live_stationary_single_curve(mode) is not None:
            return {'id', 'curve', 'target_face'} <= link.keys()
        from UI.model.exact_affine_sketch_section import EXACT_STATION_EXTRUDED_MODES
        from UI.model.exact_spline_plane_section import EXACT_SPLINE_FACE_PAIR_MODES
        from UI.model.exact_spline_spline_section import SPLINE_SPLINE_SECTION_MODES
        from UI.model.project_to_surface import EXACT_ANALYTIC_FACE_PAIR_MODES
        from UI.model.sketch_cylinder_spatial_spline import (
            CYLINDER_CORNER_MODES, CYLINDER_SPATIAL_SPLINE_MIXED_MODES,
        )
        from UI.model.sketch_tilted_ellipse_cone import (
            TILTED_ELLIPSE_CONE_MIXED_MODES, TILTED_ELLIPSE_CONE_SECTOR_CORNERS, TILTED_ELLIPSE_CONE_SECTOR_SIDES,
            TILTED_ELLIPSE_CONE_SECTOR_CLIPPED, TILTED_ELLIPSE_CONE_SINGLE_SIDE_CORNER_MODES,
        )
        from UI.model.sketch_tilted_ellipse_cylinder import (
            TILTED_ELLIPSE_MIXED_CYLINDER_MODES, TILTED_ELLIPSE_SECTOR_CLIPPED_MODES,
            TILTED_ELLIPSE_SECTOR_CORNERS_CLOSEST,
        )

        # A pinned closest path is driven by an earlier named sketch curve
        # and a finite support face, not by the receiving sketch frame.
        if mode in (*TILTED_ELLIPSE_CONE_MIXED_MODES, TILTED_ELLIPSE_CONE_SECTOR_SIDES,
                    TILTED_ELLIPSE_CONE_SECTOR_CORNERS, TILTED_ELLIPSE_CONE_SECTOR_CLIPPED,
                    *TILTED_ELLIPSE_CONE_SINGLE_SIDE_CORNER_MODES, *TILTED_ELLIPSE_MIXED_CYLINDER_MODES,
                    *TILTED_ELLIPSE_SECTOR_CLIPPED_MODES, TILTED_ELLIPSE_SECTOR_CORNERS_CLOSEST,
                    *CYLINDER_SPATIAL_SPLINE_MIXED_MODES):
            fields = {'curve', 'target_face', 'section_topology', 'section_roles'}
            if mode in (*CYLINDER_CORNER_MODES, TILTED_ELLIPSE_CONE_SECTOR_CORNERS,
                        *TILTED_ELLIPSE_CONE_SINGLE_SIDE_CORNER_MODES):
                fields.add('section_corner_roles')
            return fields <= link.keys()

        # These curves are derived from two earlier support faces, not
        # from the receiver's chart. Leave generic fitted sections out.
        if mode in (
            *EXACT_ANALYTIC_FACE_PAIR_MODES, *EXACT_SPLINE_FACE_PAIR_MODES, *SPLINE_SPLINE_SECTION_MODES,
            *EXACT_STATION_EXTRUDED_MODES,
        ):
            return 'source_face' in link and 'target_face' in link
    if allow_direct_native and mode in (
            EXACT_OPEN_CONIC_ARC_SECTION, EXACT_OPEN_CONIC_RAIL_SECTION, EXACT_MATCHED_CONIC_SKETCH_SECTION,
            EXACT_MATCHED_CLOSED_CONIC_SKETCH_SECTION, EXACT_MATCHED_MIXED_CONIC_SKETCH_SECTION):
        return 'target_sketch' in link and 'section_roles' in link
    spherical = CENTRAL_SPLINE_SPHERE_SECTION_MODES if allow_direct_native else CENTRAL_SPLINE_SPHERE_MODES
    return mode in (
        *spherical, EXACT_CLOSED_CONIC_SKETCH_SECTION, EXACT_CLOSED_CONIC_RAIL_SECTION,
        EXACT_SPLINE_LINE_SKETCH_SECTION, EXACT_SPLINE_LINE_RAIL_SECTION,
    )


def _stationary_reprojection_names(link):
    """Recognize only genuine finite model-space curves already supported by Redefine."""
    if (_generic_fixed_curve(link) or _interior_reference_mode(link.get('direction_mode'))
            or link.get('operation') not in ('include','project_surface') or _live_stationary_point(link)
            or not _live_stationary_reference(link,allow_direct_native=True)):
        return frozenset()
    fallback = link.get('fallback')
    if (not isinstance(fallback,dict) or fallback.get('space')!='model' or fallback.get('points')!=[]
            or not isinstance(edges := fallback.get('edges'),list) or not 1 <= len(edges) <= 16):
        return frozenset()
    prefix = f"{link['id']}:"
    names = {row[0] for row in edges if isinstance(row,list) and len(row)==2 and isinstance(row[0],str)
             and row[0].startswith(prefix)}
    return frozenset(names) if len(names)==len(edges) else frozenset()


def _requires_direct_datum(graph, sketch_id):
    step = graph.feature_step(sketch_id)
    if step is None:
        return False
    return (any(_live_stationary_reference(link, allow_direct_native=True)
                and not _live_stationary_reference(link) for link in step.parameters.get('links', ()))
            or any(item['geometry'].get('space') == 'model' and item['geometry'].get('points')
                   for item in step.parameters.get('detached_links', ())))


def _stationary_live_section(link, sketch):
    from UI.model.project_to_surface import validate_surface_projection
    from UI.model.sketch_intersection_groups import verify_cached_section
    from UI.model.sketch_links import LinkedSketchGeometry

    if _live_stationary_brep_include(link) or _live_stationary_named_include(link):
        from UI.model.sketch_curve_identity import same_native_planar_curve
        from UI.model.sketch_links import restore_sketch_geometry, validate_sketch_links

        validate_sketch_links([link])
        prefix = f"{link['id']}:"
        actual = tuple((name, edge) for name, edge in sketch.spatial_edges if name.startswith(prefix))
        original = restore_sketch_geometry(link['fallback'], sketch.plane, link['id'])
        if (len(actual) != 1 or len(original.edges) != 1 or not original.spatial or original.points
                or actual[0][0] != original.edges[0][0] or actual[0][0] not in sketch.off_plane_edge_names
                or actual[0][1].geom_type not in (cad.GeomType.LINE, cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE,
                                                  cad.GeomType.BEZIER, cad.GeomType.BSPLINE)
                or not same_native_planar_curve(actual[0][1], original.edges[0][1], cad.Plane.XY)):
            raise ValueError('Restore the original exact included model edge before changing the sketch plane.')
        return dict(actual)
    validate_surface_projection(link)
    prefix = f"{link['id']}:"
    edges = tuple((name, edge) for name, edge in sketch.linked_edges if name.startswith(prefix))
    names = {name for name, _ in edges}
    if _generic_fixed_curve(link):
        from UI.model.sketch_curve_identity import same_native_planar_curve
        from UI.model.sketch_generic_trimmed_closest import verify_generic_approximate_cache
        from UI.model.sketch_links import restore_sketch_geometry

        saved = restore_sketch_geometry(link['fallback'],sketch.plane,link['id'])
        verify_generic_approximate_cache(link,saved)
        verify_generic_approximate_cache(link,LinkedSketchGeometry(edges,(),spatial=True))
        spatial = dict(sketch.spatial_edges)
        if any(name != saved_name or name not in spatial or not _reference_only_approximate(sketch,name)
               or not same_native_planar_curve(edge,saved_edge,cad.Plane.XY)
               or not same_native_planar_curve(edge,spatial[name],cad.Plane.XY)
               for (name,edge),(saved_name,saved_edge) in zip(edges,saved.edges,strict=True)):
            raise ValueError('Restore the live approximate closest curve before changing the sketch plane.')
        return dict(edges)
    spline_boundary = _planar_spline_boundary_fixed_projection(link)
    descriptor = (cad.GeomType.BEZIER,'curve',False) if spline_boundary else _live_stationary_single_curve(link['direction_mode'])
    if descriptor is not None:
        from UI.model.sketch_curve_identity import same_native_planar_curve
        from UI.model.sketch_links import restore_sketch_geometry

        kind, suffix, closed = descriptor
        exact_name = prefix + suffix
        if (len(edges)!=1 or names!={exact_name} or exact_name not in sketch.off_plane_edge_names
                or spline_boundary and exact_name not in sketch.live_planar_spline_boundaries):
            raise ValueError('The retained exact curve must stay outside the planar sketch profile.')
        edge = edges[0][1]
        saved = restore_sketch_geometry(link.get('fallback', {}), sketch.plane, link['id'])
        if (edge.geom_type != kind or closed is not None and edge.is_closed != closed
                or not saved.spatial or saved.points or len(saved.edges) != 1 or saved.edges[0][0] != exact_name
                or edge.is_closed != saved.edges[0][1].is_closed
                or not same_native_planar_curve(edge, saved.edges[0][1], cad.Plane.XY)):
            raise ValueError('Restore the original exact reference curve before changing the sketch plane.')
        return {exact_name: edge}
    if not names or not names <= sketch.reference_section_curves or names & sketch.unresolved_section_curves:
        raise ValueError('Restore the live spatial reference before changing the sketch plane.')
    # This verifies names, order, native types and seam closure on the
    # actual live edges; cached fallback edges were excluded above.
    verify_cached_section(link, LinkedSketchGeometry(edges, (), spatial=True))
    if _interior_reference_mode(link['direction_mode']):
        from UI.model.sketch_projection_curves import projectable_sketch_curves
        if (len(edges)!=len(link["section_topology"]) or not names <= sketch.interior_reference_sections
                or names & sketch.live_closed_revolution_sections
                or any('derived:'+name in dict(projectable_sketch_curves(sketch)) for name in names)):
            raise ValueError('Restore the original closed interior reference before changing the sketch plane.')
    if _witnessed_stationary_face_pair(link):
        from UI.model.sketch_curve_identity import same_native_planar_curve
        from UI.model.sketch_links import restore_sketch_geometry

        saved = restore_sketch_geometry(link.get('fallback', {}), sketch.plane, link['id'])
        if (not saved.spatial or saved.points or len(saved.edges) != len(edges)
                or any(name != saved_name or not same_native_planar_curve(edge, prior, cad.Plane.XY)
                       for (name, edge), (saved_name, prior) in zip(edges, saved.edges, strict=True))):
            raise ValueError('Restore the original directed section before changing the sketch plane.')
    return dict(edges)


def _fixed_spatial_curves(params, sketch):
    """Existing component/later-datum checks accept only detached paths."""
    return _stationary_spatial_curves(params, sketch)[0]


def _stationary_spatial_curves(params, sketch, *, allow_live=False, allow_direct_native=False):
    """Separate detached paths from supported live curves in model coordinates."""
    names = {name for name, _ in sketch.spatial_edges}
    expected = set()
    for item in params.get('detached_links', ()):
        saved = item['geometry']
        if saved.get('space', 'sketch') == 'sketch':
            continue
        for name, _ in saved['edges']:
            if name in expected:
                raise ValueError('A detached spatial curve does not have a unique identity.')
            expected.add(name)
        if saved['points'] or not saved['edges']:
            if allow_direct_native and len(saved['points']) == 1 and not saved['edges']:
                continue  # Separately proved by its independent model-space point record.
            raise ValueError('Redefine does not move spatial, included, or intersection reference points.')
    supported = {cad.GeomType.LINE, cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE,
                 cad.GeomType.BEZIER, cad.GeomType.BSPLINE}
    curves = {name: edge for name, edge in sketch.detached_edges if name in expected}
    live = {}
    for link in params.get('links', ()):
        if (not allow_live or _live_stationary_point(link)
                or not _live_stationary_reference(link, allow_direct_native=allow_direct_native)):
            continue
        additions = _stationary_live_section(link, sketch)
        if additions.keys() & (expected | live.keys()):
            raise ValueError('A live spatial reference does not have a unique identity.')
        live.update(additions)
    live_names = set(live)
    if (names != expected | live_names or not expected <= sketch.off_plane_edge_names or curves.keys() != expected
            or any(curve.geom_type not in supported for curve in curves.values())):
        raise ValueError('Redefine does not move spatial, included, or intersection geometry with live links or planar profiles.')
    return curves, live


def _stationary_live_point_records(graph, step, sketch):
    """Match fixed world points to their validated projection addresses and order."""
    from UI.model.project_to_surface import (
        rebuild_surface_projection, surface_projection_target_id, validate_surface_projection,
    )
    from UI.model.sketch_links import restore_sketch_geometry

    links = step.parameters.get('links', ())
    if not any(map(_live_stationary_point, links)):
        return {}
    issues = graph.link_issues.get(step.id, {})
    points, index = {}, 0
    for link in links:
        fallback = link.get('fallback', {})
        cached = fallback.get('points', ())
        count = len(cached) if isinstance(cached, (list, tuple)) else 0
        if kind := _stationary_point_kind(link):
            conical = kind == 'conical_corner'
            if conical:
                restore_message = 'Restore the live conical corner point before changing the sketch plane.'
                changed_message = 'The linked conical corner point no longer matches its saved world position.'
            elif kind == 'numerical_projection':
                from UI.model.component_sketch_scope import read_sketch_scope

                restore_message = 'Restore the live numerical closest point before changing the sketch plane.'
                changed_message = 'The numerical closest point no longer matches its saved world position.'
                # A numerical foot belongs to its two independent model-space
                # operands. Neither may depend on the receiving sketch frame.
                parents = {link.get('source_id'), surface_projection_target_id(link)}
                if not parents <= feature_dependencies(step):
                    raise ValueError(restore_message)
                for parent_id in parents:
                    parent = graph.feature_step(parent_id)
                    if (parent is None or parent.suppressed or parent_id not in graph.results
                            or parent_id in graph.blocked or graph.link_issues.get(parent_id)
                            or not graph.feature_precedes(parent_id,step.id)
                            or parent.kind == 'planar_sketch' and read_sketch_scope(parent.parameters) is not None):
                        raise ValueError(restore_message)
            elif kind == 'cylindrical_projection':
                restore_message = 'Restore the live cylindrical-face point projection before changing the sketch plane.'
                changed_message = 'The linked cylindrical-face point no longer matches its saved world position.'
            elif kind == 'conical_projection':
                restore_message = 'Restore the live conical-face point projection before changing the sketch plane.'
                changed_message = 'The linked conical-face point no longer matches its saved world position.'
            elif kind == 'spherical_projection':
                restore_message = 'Restore the live spherical-face point projection before changing the sketch plane.'
                changed_message = 'The linked spherical-face point no longer matches its saved world position.'
            elif kind == 'toroidal_projection':
                restore_message = 'Restore the live toroidal-face point projection before changing the sketch plane.'
                changed_message = 'The linked toroidal-face point no longer matches its saved world position.'
            elif kind == 'bspline_projection':
                restore_message = 'Restore the live B-spline-face point projection before changing the sketch plane.'
                changed_message = 'The linked B-spline-face point no longer matches its saved world position.'
            elif kind == 'bezier_projection':
                restore_message = 'Restore the live Bézier-face point projection before changing the sketch plane.'
                changed_message = 'The linked Bézier-face point no longer matches its saved world position.'
            else:
                restore_message = 'Restore the live planar-face point projection before changing the sketch plane.'
                changed_message = 'The linked planar-face point no longer matches its saved world position.'
            if (link['id'] in issues or count != 1 or index >= len(sketch.linked_points)
                    or fallback.get('space') != 'model' or fallback.get('edges')):
                raise ValueError(restore_message)
            validate_surface_projection(link)
            witness = restore_sketch_geometry(fallback, sketch.plane, link['id'])
            if (witness.points[0]-sketch.linked_points[index]).length > _TOLERANCE:
                raise ValueError(changed_message)
            if not conical:
                parent, target = link['source_id'], surface_projection_target_id(link)
                live = rebuild_surface_projection(
                    link, graph.results.get(parent), graph.results.get(target), graph.body_names.get(target),
                    source_names=graph.body_names.get(parent), direction_results=graph.results,
                    direction_body_names=graph.body_names)
                if (not live.spatial or live.edges or len(live.points) != 1
                        or kind == 'numerical_projection' and live.numerical_point_review is None
                        or (live.points[0]-witness.points[0]).length > _TOLERANCE):
                    raise ValueError(changed_message)
            points[index] = link['id']
        index += count
    if index != len(sketch.linked_points):
        raise ValueError('Could not match each linked point to its original projection.')
    return points


def _stationary_detached_point_records(step, sketch):
    """Distinguish model-space reference points from sketch-local copies of points."""
    from UI.model.sketch_links import restore_sketch_geometry

    records = step.parameters.get('detached_links', ())
    frozen = {}
    index = 0
    for item in records:
        saved = item['geometry']
        count = len(saved['points'])
        if saved.get('space') == 'model' and count:
            if count != 1 or saved['edges'] or index >= len(sketch.detached_points):
                raise ValueError('Redefine requires one exact detached world point per model-space record.')
            point, = restore_sketch_geometry(saved, sketch.plane, item['id']).points
            if (point-sketch.detached_points[index]).length > _TOLERANCE:
                raise ValueError('The detached 3D reference point does not match its saved model coordinates.')
            frozen[index] = item['id']
        index += count
    if frozen and index != len(sketch.detached_points):
        raise ValueError('Could not match every detached point to its saved coordinate space.')
    return frozen


def _review_inline_spatial_curves(params, sketch):
    """Only 3D curves owned by this sketch, with no external pick or shape cache."""
    from UI.model.inline_spatial_geometry import CURVE_MINIMUM, SPATIAL_COORDINATE_LINKS

    records = params.get('inline_spatial_curves',())
    names = set()
    for record in records:
        if (not isinstance(record,dict) or set(record)-{'id','kind','points',SPATIAL_COORDINATE_LINKS}
                or not isinstance(identity := record.get('id'),str) or not identity
                or record.get('kind') not in CURVE_MINIMUM or not isinstance(points := record.get('points'),list)
                or any(not isinstance(point,list) or len(point) != 3 for point in points)):
            raise ValueError('Redefine needs 3D curves authored in this sketch without external picks.')
        count = len(points)-1 if record['kind'] == 'line' else 1
        keys = {f'inline3d:{identity}:{index}' for index in range(count)}
        if keys & names:
            raise ValueError('The 3D sketch curves do not have distinct native identities.')
        names.update(keys)
    if (len(sketch.inline_spatial_edges) != len(names)
            or {key for key,_ in sketch.inline_spatial_edges} != names):
        raise ValueError('Cannot trace every embedded 3D edge to its original sketch coordinates.')
    return tuple(record['id'] for record in records)


def _named_sketch(graph, sketch_id, *, allow_direct_native=False):
    steps = graph.features
    index = next((i for i, step in enumerate(steps) if step.id == sketch_id), None)
    if index is None or steps[index].kind != 'planar_sketch' or sketch_id not in graph.results:
        raise ValueError('Choose an active native planar sketch.')
    step = steps[index]
    params = step.parameters
    result = graph.results[sketch_id]
    linked = params.get('links', ())
    detached = params.get('detached_links', ())
    if allow_direct_native:
        from UI.model.component_sketch_scope import read_sketch_scope

        allow_direct_native = read_sketch_scope(params) is None
    if any(link.get('operation') != 'project' and not _live_stationary_reference(
            link, allow_direct_native=allow_direct_native) for link in linked):
        raise ValueError('Redefine does not move spatial, included, or intersection sketch geometry.')
    _stationary_spatial_curves(params, result, allow_live=True, allow_direct_native=allow_direct_native)
    if allow_direct_native:
        _qualify_live_named_include_sources(graph, step)
        _qualify_weighted_sketch_pair_sources(graph, step, result)
        _qualify_tracked_face_sources(graph, step, result)
        _qualify_elliptic_projection_sources(graph, step, result)
        _qualify_axial_rim_projection_sources(graph, step, result)
        _qualify_planar_spline_boundary_sources(graph,step,result)
        _qualify_generic_curve_sources(graph,step,result)
        _stationary_live_point_records(graph, step, result)
        _stationary_detached_point_records(step, result)
    spatial = _review_inline_spatial_curves(params,result)
    if linked and graph.link_issues.get(sketch_id):
        raise ValueError('Resolve the lost projections before redefining the sketch plane.')

    def named(entity):
        refs = [entity.get('center')] if entity['type'] in ('circle', 'ellipse') else entity.get('points', [])
        return entity['type'] in _NATIVE_TYPES and bool(refs) and all(isinstance(ref, str) for ref in refs)

    if (any(not named(entity) for entity in params.get('entities', ()))
            or not (params.get('points') or linked or detached or spatial)):
        raise ValueError('Choose a sketch with named native geometry or exact planar projections.')
    plane = graph.results.get(step.input_id)
    if not isinstance(plane, cad.Plane):
        raise ValueError('The existing sketch plane is not available.')
    return steps, index, step, plane


def _eligible_frame_change(old, new, allow_reorient, allow_coplanar=False):
    transform = SketchFrameChange(old, new)
    if transform.parallel:
        return transform if (abs(transform.shift.dot(old.z_dir)) > _TOLERANCE
                             or allow_coplanar and transform.in_plane_shift) else None
    return transform if allow_reorient else None


def _has_only_reviewed_sketch_pairs(graph, sketch_id):
    from UI.model.component_sketch_scope import read_sketch_scope

    step = graph.feature_step(sketch_id)
    if step is None or step.kind != 'planar_sketch' or read_sketch_scope(step.parameters) is not None:
        return False
    links = step.parameters.get('links', ())
    # Do not widen the direct-datum allowance for mixed links or detached data.
    return bool(links) and not step.parameters.get('detached_links') and all(
        _reviewed_independent_sketch_pair(link) for link in links)


def _prove_fixed_spline_section(graph, sketch, link, edges):
    from UI.model.project_to_surface import validate_surface_projection
    from UI.model.sketch_links import LinkedSketchGeometry
    from UI.model.spline_section_boundary_identity import SPLINE_SECTION_BOUNDARY_IDENTITY
    from UI.model.spline_section_endpoint_owners import (
        SPLINE_SECTION_ENDPOINT_OWNERS, resolve_spline_endpoint_preview,
    )
    from UI.model.spline_section_outer_chamfer import SPLINE_SECTION_OUTER_CHAMFER

    if (SPLINE_SECTION_ENDPOINT_OWNERS not in link or not any(
            key in link for key in (SPLINE_SECTION_BOUNDARY_IDENTITY, SPLINE_SECTION_OUTER_CHAMFER))):
        raise ValueError('Keep only exact spline sections with both reviewed endpoint boundaries.')
    validate_surface_projection(link)
    topology = link['section_topology']
    ordered = []
    for branch, recipe in enumerate(topology, 1):
        for piece, kind in enumerate(recipe['types'], 1):
            name = f"{link['id']}:section:{branch}:{piece}"
            if name not in sketch.reference_section_curves or name in sketch.unresolved_section_curves:
                raise ValueError('Restore every original linked spline section branch.')
            edge = edges[name]
            if edge.geom_type.name != kind or not edge.is_valid:
                raise ValueError('The linked spline section has changed its exact native edge type.')
            ordered.append((name, edge))
    section = LinkedSketchGeometry(tuple(ordered), (), spatial=True)
    for branch in range(1, len(topology)+1):
        resolve_spline_endpoint_preview(graph, link, branch, section)


def _reviewed_fixed_support_sections(graph, sketch_id):
    """Allow only fully witnessed world-space references on an independent support."""
    from OCP.Standard import Standard_Failure

    from UI.model.component_sketch_scope import read_sketch_scope
    from UI.model.cone_window_section_links import (
        CONE_WINDOW_LINK_MODES, resolve_cone_window_witnesses, validate_cone_window_donors,
    )
    from UI.model.cylinder_two_window_section_links import (
        TWO_WINDOW_SECTION_MODES, resolve_two_window_witnesses, validate_two_window_donors,
    )

    if _has_only_reviewed_sketch_pairs(graph, sketch_id):
        return True
    step, sketch = graph.feature_step(sketch_id), graph.results.get(sketch_id)
    if (step is None or step.kind != 'planar_sketch' or sketch is None or step.suppressed
            or read_sketch_scope(step.parameters) is not None
            or step.parameters.get('detached_links') or graph.link_issues.get(sketch_id)):
        return False
    links = step.parameters.get('links', ())
    if not 1 <= len(links) <= 2:
        return False
    modes = {link.get('direction_mode') for link in links}
    if all(map(_planar_spline_boundary_fixed_projection,links)):
        try:
            _qualify_planar_spline_boundary_sources(graph,step,sketch)
        except (ValueError, KeyError, IndexError, RuntimeError, Standard_Failure):
            return False
        return True
    if all(map(_elliptic_fixed_projection, links)):
        try:
            _qualify_elliptic_projection_sources(graph, step, sketch)
        except (ValueError, KeyError, IndexError, RuntimeError, Standard_Failure):
            return False
        return True
    from UI.model.exact_spline_spline_section import SPLINE_SPLINE_SECTION_MODES

    bounded_splines = modes <= set(SPLINE_SPLINE_SECTION_MODES)
    if modes <= set(TWO_WINDOW_SECTION_MODES):
        validate,resolve = validate_two_window_donors,resolve_two_window_witnesses
    elif modes <= set(CONE_WINDOW_LINK_MODES):
        validate,resolve = validate_cone_window_donors,resolve_cone_window_witnesses
    elif not bounded_splines:
        return False
    edges = dict(sketch.linked_edges)
    for link in links:
        if link.get('operation') != 'project_surface' or link.get('kind') != 'face':
            return False
        for field in ('source_face', 'target_face'):
            face = link.get(field, {})
            owner_id = face.get('feature_id')
            owner = graph.feature_step(owner_id)
            if (owner is None or owner.suppressed or owner_id in graph.blocked or graph.link_issues.get(owner_id)
                    or not graph.feature_precedes(owner_id, sketch_id)
                    or face.get('version') != 3 or face.get('body_frame') is not True
                    or face.get('body_id') not in graph.body_names.get(owner_id, ())):
                return False
        try:
            if bounded_splines:
                _prove_fixed_spline_section(graph, sketch, link, edges)
                continue
            # Both family validators prove the exact ordered topology before
            # we trust the number of named spatial arcs in the record.
            validate(link)
            for branch in range(1,len(link['section_topology'])+1):
                name = f"{link['id']}:section:{branch}:1"
                if name not in sketch.reference_section_curves or name in sketch.unresolved_section_curves:
                    return False
                resolve(graph, link, branch, edges[name])
        except (ValueError, KeyError, IndexError, RuntimeError, Standard_Failure):
            return False
    return True


def _reviewed_fixed_support_points(graph, sketch_id):
    """Allow a bounded group of exactly replayable, earlier model points."""
    from OCP.Standard import Standard_Failure

    from UI.model.component_sketch_scope import read_sketch_scope
    from UI.model.direct_document_mode import direct_document_root
    from UI.model.sketch_chamfered_bspline_point_projection import (
        OPENED_CHAMFERED_BSPLINE_POINT_MODES, OPENED_CHAMFERED_BSPLINE_TRIM,
    )
    from UI.model.sketch_chamfered_bspline_ray import OPENED_CHAMFERED_BSPLINE_RAY_MODES
    from UI.model.sketch_round_vertex_projection import OPENED_CHAMFERED_BSPLINE_VERTEX_CLOSEST

    step, sketch = graph.feature_step(sketch_id), graph.results.get(sketch_id)
    if (step is None or step.kind != 'planar_sketch' or sketch is None or step.suppressed
            or direct_document_root(graph) is not None or read_sketch_scope(step.parameters) is not None
            or step.parameters.get('detached_links') or graph.link_issues.get(sketch_id)
            or sketch.linked_edges):
        return False
    links = step.parameters.get('links', ())
    modes = (*OPENED_CHAMFERED_BSPLINE_POINT_MODES, *OPENED_CHAMFERED_BSPLINE_RAY_MODES,
             OPENED_CHAMFERED_BSPLINE_VERTEX_CLOSEST)
    if not 1 <= len(links) <= 4 or len(sketch.linked_points) != len(links):
        return False
    for link in links:
        if (link.get('operation') != 'project_surface' or link.get('direction_mode') not in modes
                or OPENED_CHAMFERED_BSPLINE_TRIM not in link):
            return False
        face = link.get('target_face', {})
        target_id = face.get('feature_id')
        if (face.get('version') != 3 or face.get('body_frame') is not True
                or face.get('body_id') not in graph.body_names.get(target_id, ())):
            return False
        guide = link.get('direction_reference', {})
        parents = {link.get('source_id'), target_id}
        if guide:
            parents.add(guide.get('feature_id'))
        if not parents <= feature_dependencies(step):
            return False
        for parent_id in parents:
            parent = graph.feature_step(parent_id)
            if (parent is None or parent.suppressed or parent_id not in graph.results
                    or parent_id in graph.blocked or graph.link_issues.get(parent_id)
                    or not graph.feature_precedes(parent_id,sketch_id)
                    or parent.kind == 'planar_sketch' and read_sketch_scope(parent.parameters) is not None):
                return False
    try:
        # Re-evaluate the exact native support and original source/guide;
        # a cached point alone is not permission to move the sketch.
        records = _stationary_live_point_records(graph,step,sketch)
        return tuple(records.values()) == tuple(link['id'] for link in links)
    except (ValueError, KeyError, IndexError, RuntimeError, Standard_Failure):
        return False


def _reviewed_fixed_support_references(graph, sketch_id):
    return (_reviewed_fixed_support_sections(graph,sketch_id)
            or _reviewed_fixed_support_points(graph,sketch_id))


def _face_support_context(graph, sketch_id, *, keep_pairs=False):
    steps, position, _, old = _named_sketch(graph, sketch_id, allow_direct_native=keep_pairs)
    source_id = graph.solid_id_at(position)
    if source_id is None:
        return position, old, None, None, ()
    body = graph.results[source_id]
    faces = tuple(body.faces())
    if len(faces) > _MAX_REDEFINE_SUPPORT_FACES:
        return position, old, None, None, ()
    source = next(step for step in steps[:position] if step.id == source_id)
    return position, old, source, body, faces


def _independent_tracked_trim_face_stock(graph, sketch_id, source, body):
    """Review a separate root solid, either frozen or constructed from its own sketch."""
    if (source is None or source.suppressed or source.id in graph.blocked
            or graph.link_issues.get(source.id) or not isinstance(body, cad.Shape) or not body.is_valid):
        return False
    names = graph.body_names.get(source.id, ())
    if len(names) != 1 or not isinstance(names[0], str):
        return False
    sketch = graph.feature_step(sketch_id)
    donors = {link[field]['feature_id'] for link in sketch.parameters['links']
              for field in ('source_face', 'target_face')}
    if source.id in donors:
        return False
    if source.kind == 'frozen_body':
        return (isinstance(body, cad.Solid) and set(source.parameters) == {'brep'} and source.input_id is None
                and not (feature_dependencies(source) - {None})
                and names[0].startswith(f'body:{source.id}:frozen:'))
    if not _independent_native_profile_extrusion(graph, source, body, names, {'body_id': names[0]}):
        return False
    solid, = body.solids()
    if any(len(entities) != len(native) or any(
            sum(entity.is_same(item) for item in native) != 1 for entity in entities)
           for entities,native in ((body.faces(),solid.faces()),(body.edges(),solid.edges()))):
        return False
    profile = graph.feature_step(source.input_id)
    anchor = graph.feature_step(profile.input_id)
    # A generated receiving stock may not derive its profile or datum from
    # either section donor, shared stock, a component or a measured frame.
    if ({profile.id, anchor.id} & donors or feature_dependencies(profile) != {anchor.id}
            or graph.link_issues.get(anchor.id) or anchor.id in graph.blocked):
        return False
    try:
        _check_fixed_root_datum(anchor, set())
    except ValueError:
        return False
    return True


def _planar_face_frame(face):
    if face.geom_type != cad.GeomType.PLANE or not face.is_valid or face.area <= _TOLERANCE:
        return None
    return cad.Plane(origin=face.center(), z_dir=face.normal_at())


def compatible_redefine_face_supports(graph, sketch_id, *, allow_reorient=False, allow_coplanar=False):
    """Offer faces from the solid evaluated just before the sketch, not the current solid."""
    from UI.model.lost_sketch_support import has_lost_sketch_support,compatible_lost_face_planes
    if has_lost_sketch_support(graph,sketch_id):return compatible_lost_face_planes(graph,sketch_id)
    keep_pairs = _has_only_reviewed_sketch_pairs(graph, sketch_id)
    keep_trims = _reviewed_tracked_trim(graph, sketch_id)
    keep_native = keep_pairs or keep_trims
    if (_requires_direct_datum(graph, sketch_id) and not keep_native
            or keep_native and graph.link_issues.get(sketch_id)):
        return ()
    _, old, source, body, faces = _face_support_context(graph, sketch_id, keep_pairs=keep_native)
    if keep_trims and not _independent_tracked_trim_face_stock(graph, sketch_id, source, body):
        return ()
    choices = []
    for index, face in enumerate(faces):
        if (plane := _planar_face_frame(face)) is not None:
            if (change := _eligible_frame_change(old, plane, allow_reorient, allow_coplanar)) is not None:
                choices.append(PlaneFaceChoice(source.id, source.name, index, change.rotation, change.in_plane_shift))
    return tuple(choices)


def redefine_sketch_plane_from_face(graph, sketch_id, body_id, face_index, *, allow_reorient=False,
                                    allow_reproject=False, allow_placements=False, allow_coplanar=False, allow_native_chain=False,
                                    support_name='Sketch face support'):
    """Pin one earlier native face, then use the same checked sketch transaction as for datums."""
    from UI.model.lost_sketch_support import has_lost_sketch_support,recover_lost_sketch_face
    if has_lost_sketch_support(graph,sketch_id):
        return recover_lost_sketch_face(graph,sketch_id,body_id,face_index,support_name)
    from UI.model.geometry_references import make_reference, resolve_reference

    keep_trims = _reviewed_tracked_trim(graph, sketch_id)
    keep_native = _has_only_reviewed_sketch_pairs(graph, sketch_id) or keep_trims
    position, old, source, body, faces = _face_support_context(graph, sketch_id, keep_pairs=keep_native)
    if keep_trims and not _independent_tracked_trim_face_stock(graph, sketch_id, source, body):
        raise ValueError('Choose an earlier independent solid that is not an original section donor.')
    if source is None or body_id != source.id or type(face_index) is not int or not 0 <= face_index < len(faces):
        raise ValueError('Choose a face on the solid evaluated before this sketch.')
    face = faces[face_index]
    if (frame := _planar_face_frame(face)) is None:
        raise ValueError('The selected sketch support must be a nondegenerate planar face.')
    change = _eligible_frame_change(old, frame, allow_reorient, allow_coplanar)
    if change is None:
        raise ValueError('Choose a different face plane or allow rotated or tilted supports.')
    names = graph.body_names.get(body_id)
    reference = make_reference(body_id, body, 'face', face_index, body_names=names, body_frame=True)
    if (reference.get('version') != 3 or reference.get('body_frame') is not True):
        raise ValueError('The selected face does not have a unique body-local identity.')
    reference['track_survivors'] = False
    if resolve_reference(reference, body, body_id, body_names=names) != face_index:
        raise ValueError('The selected earlier face cannot be referenced unambiguously.')
    datum = _created_support(support_name, {'face': reference}, body_id)
    staging = _stage_support(graph, position, datum, frame)
    plan = redefine_sketch_plane(staging, sketch_id, datum.id, allow_reorient=allow_reorient,
                                 allow_reproject=allow_reproject, allow_placements=allow_placements,
                                 allow_coplanar=allow_coplanar, allow_native_chain=allow_native_chain, _direct_earlier_datum=keep_native)
    support = PlaneFaceChoice(source.id, source.name, face_index, change.rotation, change.in_plane_shift)
    show_extrusions = _reviewed_tracked_trim_face_extrusions(graph, plan, sketch_id) if keep_trims else ()
    return replace(plan, support_face=support, face_extrusion_ids=show_extrusions)


def _reviewed_tracked_trim_face_extrusions(graph, plan, sketch_id):
    """Preview standalone direct pads from the checked transaction, never inherited stock."""
    transformed_parents = {stage.input_id for stage in (*plan.retained_moves, *plan.local_booleans)}
    review_ids = []
    for identity in plan.verified_extrusion_ids:
        if identity in transformed_parents:
            continue
        step = graph.feature_step(identity)
        before, after = graph.results.get(identity), plan.graph.results.get(identity)
        if (step is None or step.input_id != sketch_id or step.parameters.get('base_id') is not None
                or not isinstance(before, cad.Shape) or not isinstance(after, cad.Shape)
                or len(before.solids()) != 1 or len(after.solids()) != 1
                or len(old_ids := graph.body_names.get(identity, ())) != 1
                or old_ids[0] is None or plan.graph.body_names.get(identity) != old_ids):
            continue
        review_ids.append(identity)
    return tuple(review_ids)


def _surface_support_frame(graph, identity):
    from UI.model.sketch_projection_support import surface_support_reference
    from UI.model.surface_body import SurfaceBody
    from UI.model.surface_construction_axis import SURFACE_PLANE, resolve_planar_surface

    value = graph.results.get(identity)
    if (not isinstance(value, SurfaceBody) or value.face.geom_type != cad.GeomType.PLANE
            or not value.face.is_valid or value.face.area <= _TOLERANCE):
        return None, None
    ref = {'kind': SURFACE_PLANE, 'reference': surface_support_reference(identity, value, 0)}
    return resolve_planar_surface(ref, graph.results), ref


def _root_patch_can_review_named_round_projection(graph, receiver, link):
    """Match one independently authored closed conic, not an anonymous face or derived guide."""
    from UI.model.component_sketch_scope import read_sketch_scope

    if (link.get('kind') != 'sketch_curve' or link.get('operation') != 'project'
            or set(link) != {'id', 'source_id', 'operation', 'kind', 'curve', 'fallback'}):
        return False
    source = graph.feature_step(link.get('source_id'))
    if (source is None or source.kind != 'planar_sketch' or read_sketch_scope(source.parameters) is not None
            or not graph.feature_precedes(source.id, receiver.id) or graph.link_issues.get(source.id)):
        return False
    key = link.get('curve')
    if not isinstance(key, str):
        return False
    try:
        recipe = json.loads(key)
    except ValueError:
        return False
    if (not isinstance(recipe, list) or len(recipe) != 3 or recipe[0] not in ('circle', 'ellipse')
            or not isinstance(recipe[1], list) or len(recipe[1]) != 1
            or not isinstance(recipe[1][0], str) or type(recipe[2]) is not int or recipe[2] != 0):
        return False
    prior = graph.results.get(source.id)
    curves = [edge for name, edge in getattr(prior, 'projectable_curves', ()) if name == key]
    if len(curves) != 1 or not curves[0].is_closed or not curves[0].is_valid:
        return False
    kind = cad.GeomType.CIRCLE if recipe[0] == 'circle' else cad.GeomType.ELLIPSE
    if curves[0].geom_type != kind:
        return False
    saved = link.get('fallback')
    if (not isinstance(saved, dict) or saved.get('space', 'sketch') != 'sketch'
            or saved.get('points') != [] or saved.get('endpoint_anchors')
            or not isinstance(edges := saved.get('edges'), list) or len(edges) != 1):
        return False
    expected = f"{link['id']}:link"
    receiving = graph.results.get(receiver.id)
    built = [edge for name, edge in getattr(receiving, 'linked_edges', ()) if name == expected]
    return (len(edges[0]) == 2 and edges[0][0] == expected
            and len(built) == 1 and built[0].is_closed and built[0].is_valid
            and built[0].geom_type in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE))


def _permits_earlier_patch_with_model_edges(graph, sketch_id):
    """Retain bounded exact Include edges, optionally reviewing up to three exact planar shadows."""
    from UI.model.component_sketch_scope import read_sketch_scope

    step = graph.feature_step(sketch_id)
    if step is None or step.kind != 'planar_sketch' or read_sketch_scope(step.parameters) is not None:
        return False
    links = step.parameters.get('links', ())
    if (not 1 <= len(links) <= 16
            or any(item['geometry'].get('space') == 'model' and item['geometry'].get('points')
                   for item in step.parameters.get('detached_links', ()))):
        return False
    includes = [link for link in links if (_live_stationary_brep_include(link)
                                          or _live_stationary_named_include(link))]
    if not includes:
        return False
    if len(includes) == len(links):
        return True
    projections = [link for link in links if link.get('operation') == 'project']
    return (1 <= len(projections) <= 3 and len(includes) + len(projections) == len(links)
            and all(_root_patch_can_review_named_round_projection(graph, step, link) for link in projections)
            and len({(link['source_id'], link['curve']) for link in projections}) == len(projections))


def _independent_root_patch(graph, steps, surface):
    from UI.model.component_datum_scope import read_datum_scope
    from UI.model.component_sketch_scope import read_sketch_scope
    from UI.model.surface_body import PATCH_KIND

    if (surface.kind != PATCH_KIND or surface.suppressed or set(surface.parameters) != {'profile_key'}
            or not isinstance(surface.parameters['profile_key'], str) or surface.input_id is None):
        return False
    earlier = {step.id: step for step in steps}
    outline = earlier.get(surface.input_id)
    if (outline is None or outline.kind != 'planar_sketch'
            or feature_dependencies(surface) != {outline.id}):
        return False
    pending, reviewed = [outline.id], set()
    while pending:
        identity = pending.pop()
        if identity in reviewed:
            continue
        step = earlier.get(identity)
        if (step is None or step.suppressed or identity not in graph.results or graph.link_issues.get(identity)
                or step.kind.startswith(('component_', 'joint_'))
                or step.kind == 'planar_sketch' and read_sketch_scope(step.parameters) is not None
                or step.kind in ('datum_plane', 'datum_axis', 'datum_point')
                and read_datum_scope(step.parameters) is not None):
            return False
        reviewed.add(identity)
        pending.extend(feature_dependencies(step) - reviewed)
    return True


def _independent_root_planar_support(graph, steps, surface):
    """Allow a native root Patch or up to three literal planar translations of it."""
    from UI.model.surface_body import SurfaceBody, planar_offset

    earlier = {step.id: (index, step) for index, step in enumerate(steps)}
    position = len(steps)
    for count in range(4):
        if surface.kind != 'offset_surface':
            return _independent_root_patch(graph, steps[:position], surface)
        if count == 3 or surface.suppressed or graph.link_issues.get(surface.id):
            return False
        args = surface.parameters
        if set(args) != {'distance'} or type(distance := args['distance']) not in (int, float):
            return False
        if abs(distance) > 1.e8 or not math.isfinite(distance) or not (source := earlier.get(surface.input_id)) or source[0] >= position:
            return False
        position, source_step = source
        if feature_dependencies(surface) != {source_step.id} or source_step.suppressed:
            return False
        original, actual = graph.results.get(source_step.id), graph.results.get(surface.id)
        if type(original) is not SurfaceBody or type(actual) is not SurfaceBody:
            return False
        try:
            expected = planar_offset(original.face, distance).face
        except (ValueError, RuntimeError):
            return False
        # The kernel translates the same topological entity. Equal areas,
        # normals or outlines cannot stand in for the original TShape.
        expected_native, actual_native = expected.wrapped, actual.face.wrapped
        if (not actual.face.is_valid or not expected_native.IsPartner(actual_native)
                or expected_native.Orientation() != actual_native.Orientation()):
            return False
        left = expected_native.Location().Transformation()
        right = actual_native.Location().Transformation()
        if any(not math.isclose(left.Value(row, column), right.Value(row, column), rel_tol=0., abs_tol=1.e-10)
               for row in (1, 2, 3) for column in (1, 2, 3, 4)):
            return False
        surface = source_step
    return False


def _allows_exact_offset_receiver(graph, sketch_id):
    # The offset receiver was proved for the exact elliptical projection
    # family only. Do not silently widen other reviewed Patch-only routes.
    step = graph.feature_step(sketch_id)
    links = step.parameters.get('links', ()) if step is not None else ()
    return 1 <= len(links) <= 2 and all(map(_elliptic_fixed_projection, links))


def compatible_redefine_surface_supports(graph, sketch_id, *, visible_ids, allow_reorient=False, allow_coplanar=False):
    keep_pairs = (_reviewed_fixed_support_references(graph, sketch_id)
                  or _reviewed_tracked_trim(graph, sketch_id))
    restricted_patch = keep_pairs or _permits_earlier_patch_with_model_edges(graph, sketch_id)
    if (_requires_direct_datum(graph, sketch_id) and not restricted_patch
            or keep_pairs and graph.link_issues.get(sketch_id)):
        return ()
    steps, position, _, old = _named_sketch(graph, sketch_id, allow_direct_native=restricted_patch)
    visible = set(visible_ids)
    check_support = (_independent_root_planar_support if _allows_exact_offset_receiver(graph, sketch_id)
                     else _independent_root_patch)
    choices = []
    for order, source in enumerate(steps[:position], 1):
        if source.id not in visible or restricted_patch and not check_support(graph, steps[:order-1], source):
            continue
        frame, _ = _surface_support_frame(graph, source.id)
        if frame is not None and (change := _eligible_frame_change(old, frame, allow_reorient, allow_coplanar)):
            choices.append(PlaneSurfaceChoice(source.id, source.name, order, change.rotation, change.in_plane_shift))
    return tuple(choices)


def redefine_sketch_plane_from_surface(graph, sketch_id, surface_id, *, allow_reorient=False,
                                      allow_reproject=False, allow_placements=False, allow_coplanar=False, allow_native_chain=False,
                                      support_name='Sketch surface support'):
    from UI.model.surface_construction_axis import SURFACE_SKETCH_PLANE

    allow_offset = _allows_exact_offset_receiver(graph, sketch_id)
    if allow_offset and graph.link_issues.get(sketch_id):
        raise ValueError('Restore the live spatial reference before changing the sketch plane.')
    keep_pairs = (_reviewed_fixed_support_references(graph, sketch_id)
                  or _reviewed_tracked_trim(graph, sketch_id))
    restricted_patch = keep_pairs or _permits_earlier_patch_with_model_edges(graph, sketch_id)
    steps, position, _, old = _named_sketch(graph, sketch_id, allow_direct_native=restricted_patch)
    source = next(((order, item) for order, item in enumerate(steps[:position], 1) if item.id == surface_id), None)
    if source is None:
        raise ValueError('Choose an independent planar surface before this sketch in the Timeline.')
    check_support = _independent_root_planar_support if allow_offset else _independent_root_patch
    if restricted_patch and not check_support(graph, steps[:source[0]-1], source[1]):
        if allow_offset:
            raise ValueError('Choose an earlier independent planar Patch or its reviewed exact offset for the linked sketch references.')
        raise ValueError('Choose an earlier independent planar Patch for the linked sketch references.' if keep_pairs else
                         'Choose an earlier independent planar Patch for the included model edges.')
    frame, reference = _surface_support_frame(graph, surface_id)
    if frame is None:
        raise ValueError('The selected sketch support must be a nondegenerate planar surface.')
    change = _eligible_frame_change(old, frame, allow_reorient, allow_coplanar)
    if change is None:
        raise ValueError('Choose a different surface plane or allow the required rotation or shift.')
    datum = _created_support(support_name, {'method': SURFACE_SKETCH_PLANE, 'references': [reference]}, surface_id)
    staged = _stage_support(graph, position, datum, frame)
    plan = redefine_sketch_plane(staged, sketch_id, datum.id, allow_reorient=allow_reorient,
                                 allow_reproject=allow_reproject, allow_placements=allow_placements,
                                 allow_coplanar=allow_coplanar, allow_native_chain=allow_native_chain, _direct_earlier_datum=restricted_patch)
    order, step = source
    direct_extrusions = () if plan.native_chain_ids else tuple(item.id for item in steps if item.kind == 'extrude' and item.input_id == sketch_id
                              and item.name in plan.extrusions and item.id in graph.results
                              and item.id in plan.graph.results)
    return replace(plan, support_surface=PlaneSurfaceChoice(surface_id, step.name, order,
                                                           change.rotation, change.in_plane_shift),
                   surface_extrusion_ids=direct_extrusions)


def _created_support(name, parameters, body_id=None):
    if not isinstance(name, str) or not name.strip() or len(name) > 128:
        raise ValueError('The sketch support name must contain 1 to 128 characters.')
    return Feature.create(name, 'datum_plane', parameters, body_id)


def _stage_support(graph, position, datum, frame):
    staging = graph.inserting(position, (datum,))
    rebuilt_source = staging.results.get(datum.id)
    if (not isinstance(rebuilt_source, cad.Plane) or (rebuilt_source.origin-frame.origin).length > _TOLERANCE
            or any((getattr(rebuilt_source, axis)-getattr(frame, axis)).length > 1.e-9 for axis in _AXES)
            or staging.latest_solid_id != graph.latest_solid_id
            or staging.blocked != graph.blocked or staging.link_issues != graph.link_issues):
        raise ValueError('The inserted support changed the reference frame or another model dependency.')
    return staging


def compatible_redefine_origin_supports(graph, sketch_id, *, allow_reorient=False, allow_coplanar=False):
    """Offer the same directed coordinate frames as creating a new origin sketch."""
    from UI.model.lost_sketch_support import has_lost_sketch_support,compatible_lost_origin_planes
    if has_lost_sketch_support(graph,sketch_id):return compatible_lost_origin_planes(graph,sketch_id)
    keep_pairs = _has_only_reviewed_sketch_pairs(graph, sketch_id)
    if (_requires_direct_datum(graph, sketch_id) and not keep_pairs
            or keep_pairs and graph.link_issues.get(sketch_id)):
        return ()
    _, _, _, old = _named_sketch(graph, sketch_id, allow_direct_native=keep_pairs)
    choices = []
    for name, normal in ORIGIN_NORMALS.items():
        frame = cad.Plane(origin=(0., 0., 0.), z_dir=normal)
        change = _eligible_frame_change(old, frame, allow_reorient, allow_coplanar)
        if change is not None:
            choices.append(PlaneOriginChoice(name, change.rotation, change.in_plane_shift))
    return tuple(choices)


def redefine_sketch_plane_from_origin(graph, sketch_id, plane, *, allow_reorient=False, allow_reproject=False,
                                      allow_placements=False, allow_coplanar=False, allow_native_chain=False, support_name=None):
    from UI.model.lost_sketch_support import has_lost_sketch_support,recover_lost_sketch_origin
    if has_lost_sketch_support(graph,sketch_id):
        return recover_lost_sketch_origin(graph,sketch_id,plane,support_name)
    keep_pairs = _has_only_reviewed_sketch_pairs(graph, sketch_id)
    steps, position, _, old = _named_sketch(graph, sketch_id, allow_direct_native=keep_pairs)
    parameters = origin_support_parameters(plane)
    frame = cad.Plane(origin=(0., 0., 0.), z_dir=parameters['normal'])
    if _eligible_frame_change(old, frame, allow_reorient, allow_coplanar) is None:
        raise ValueError('Choose a different origin frame or enable the required rotation or shift.')
    # Reuse only an active fixed canonical support, never a coincident
    # dimensioned datum whose expression could move in a later rebuild.
    datum = next((step for step in steps[:position] if step.kind == 'datum_plane'
                  and step.input_id is None and step.parameters == parameters
                  and isinstance(graph.results.get(step.id), cad.Plane)), None)
    if datum is None:
        datum = _created_support(plane if support_name is None else support_name, parameters)
        staging = _stage_support(graph, position, datum, frame)
    else:
        staging = graph
    plan = redefine_sketch_plane(staging, sketch_id, datum.id, allow_reorient=allow_reorient,
                                 allow_reproject=allow_reproject, allow_placements=allow_placements,
                                 allow_coplanar=allow_coplanar, allow_native_chain=allow_native_chain, _direct_earlier_datum=keep_pairs)
    return replace(plan, origin_plane=plane)


def _redefine_component_scope(graph, sketch, occurrence):
    from UI.model.component_graph import active_component_creation
    from UI.model.component_sketch_scope import read_sketch_scope

    scope = read_sketch_scope(sketch.parameters)
    if scope is None and occurrence is None:
        return None
    owner = active_component_creation(graph, occurrence) if occurrence is not None else None
    if scope is None or owner is None or scope != (owner[0], occurrence):
        raise ValueError('Activate the editable component occurrence that owns this sketch.')
    return scope


def compatible_redefine_planes(graph, sketch_id, *, allow_reorient=False, allow_coplanar=False,
                               component_occurrence=None, _direct_earlier_datum=True):
    from UI.model.lost_sketch_support import has_lost_sketch_support,compatible_lost_sketch_planes
    if has_lost_sketch_support(graph,sketch_id):
        return compatible_lost_sketch_planes(graph,sketch_id,component_occurrence=component_occurrence)
    from UI.model.component_datum_scope import COMPONENT_LOCAL_DATUM, read_datum_scope

    steps, position, sketch, old = _named_sketch(graph, sketch_id, allow_direct_native=_direct_earlier_datum)
    scope = _redefine_component_scope(graph, sketch, component_occurrence)
    choices = []
    for i, step in enumerate(steps[:position]):
        if step.kind != 'datum_plane' or step.id == sketch.input_id:
            continue
        if read_datum_scope(step.parameters) != scope:
            continue
        if scope is not None and step.parameters.get('method') != COMPONENT_LOCAL_DATUM:
            continue
        new = graph.results.get(step.id)
        if not isinstance(new, cad.Plane):
            continue
        transform = _eligible_frame_change(old, new, allow_reorient, allow_coplanar)
        if transform is None:
            continue
        choices.append(PlaneChoice(step.id, step.name, i + 1, tuple(transform.shift), transform.rotation, transform.in_plane_shift))
    return tuple(choices)


def _advance_context(graph, sketch_id, *, keep_pairs=False):
    from UI.model.component_placement import COMPONENT_PLACEMENT_KINDS
    from UI.model.mesh_component_motion import MESH_COMPONENT_POSE
    from UI.model.component_graph import ASSEMBLY_JOINT_KINDS
    from UI.model.component_sketch_scope import read_sketch_scope
    from UI.model.direct_document_mode import direct_document_root
    from UI.model.text_user_parameters import split_user_parameters

    steps, position, sketch, old = _named_sketch(graph, sketch_id, allow_direct_native=keep_pairs)
    numeric, _ = split_user_parameters(graph.parameters)
    local_values = {name for table in (graph.measurements, graph.model_dimension_values)
                    for exported in table.values() for name in exported}
    allowed_values = set(numeric) - local_values
    barriers = {'component_assign', 'component_create', MESH_COMPONENT_POSE,
                *COMPONENT_PLACEMENT_KINDS, *ASSEMBLY_JOINT_KINDS}
    if direct_document_root(graph) is not None or read_sketch_scope(sketch.parameters) is not None:
        barriers.add('planar_sketch')  # the selected sketch is itself in the landing interval
    return steps, position, old, allowed_values, barriers


def _check_independent_datum_value(scalar, allowed_values):
    from UI.model.expressions import expression_dependencies

    if type(scalar) in (int, float) and math.isfinite(scalar):
        return
    if not isinstance(scalar, str) or expression_dependencies(scalar) - allowed_values:
        raise ValueError('The later datum may use only numeric document parameters, not local measurements.')


def _check_fixed_root_datum(step, allowed_values):
    if (step.kind != 'datum_plane' or step.suppressed or step.input_id is not None
            or set(step.parameters) - {'origin', 'normal', 'x_dir'}
            or feature_dependencies(step)):
        raise ValueError('Only an independent later datum with a fixed construction recipe can move earlier.')
    for vector in step.parameters.values():
        if not isinstance(vector, (list, tuple)) or len(vector) != 3:
            raise ValueError('The later datum has an unsupported coordinate recipe.')
        for scalar in vector:
            _check_independent_datum_value(scalar, allowed_values)


def _pair_offset_anchor(graph, step, earlier, allowed_values, protected_ids):
    """Recognize only a native offset directly attached to one earlier fixed root plane."""
    args = step.parameters
    refs = args.get('references')
    error = 'A linked sketch offset needs one active fixed root plane already before the sketch.'
    if (step.kind != 'datum_plane' or step.suppressed or step.input_id is not None
            or set(args) != {'method', 'offset', 'references'} or args['method'] != 'offset'
            or not isinstance(refs, (list, tuple)) or len(refs) != 1):
        raise ValueError(error)
    ref = refs[0]
    if (not isinstance(ref, dict) or set(ref) != {'kind', 'feature_id'} or ref['kind'] != 'plane'
            or not isinstance(ref['feature_id'], str)):
        raise ValueError(error)
    source = earlier.get(ref['feature_id'])
    if (source is None or feature_dependencies(step) != {source.id} or source.id in graph.blocked
            or not isinstance(graph.results.get(source.id), cad.Plane)):
        raise ValueError(error)
    if source.id in protected_ids:
        raise ValueError('The offset anchor cannot be inside a protected Timeline group.')
    try:
        _check_fixed_root_datum(source, allowed_values)
    except ValueError as exc:
        raise ValueError(error) from exc
    _check_independent_datum_value(args['offset'], allowed_values)
    return source.id


def _check_datum_to_advance(step, affected, allowed_values, barriers, protected_ids, *, pair_anchors=None):
    if pair_anchors is not None and step.parameters.get('method') == 'offset':
        graph, earlier = pair_anchors
        _pair_offset_anchor(graph, step, earlier, allowed_values, protected_ids)
    else:
        _check_fixed_root_datum(step, allowed_values)
    if any(item.id in protected_ids for item in affected):
        raise ValueError('The later datum cannot move through a Timeline group.')
    if any(item.kind in barriers or item.kind.startswith(('component_', 'joint_')) for item in affected):
        raise ValueError('The later datum cannot move through assembly or component history.')
    return tuple(item.id for item in affected)


def _terminal_section_pipes_in_crossing(graph, affected):
    """Allow only distinct, unstocked, fully witnessed terminal Pipe branches."""
    from UI.model.cone_window_section_links import CONE_WINDOW_LINK_MODES
    from UI.model.exact_spline_spline_section import SPLINE_SPLINE_SECTION_MODES
    from UI.model.spline_section_endpoint_owners import SPLINE_SECTION_ENDPOINT_OWNERS
    from UI.model.sketch_pipe import NATIVE_BEZIER_PIPE_PATH, NATIVE_C1_PIPE_PATH, native_spline_pipe_marker

    sketch_step = affected[0]
    links = sketch_step.parameters.get('links', ())
    pipes = tuple(step for step in affected[1:-1] if step.kind == 'pipe')
    if not pipes or not links:
        return ()
    cone = all(link.get('direction_mode') in CONE_WINDOW_LINK_MODES for link in links)
    spline = all(link.get('direction_mode') in SPLINE_SPLINE_SECTION_MODES
                 and SPLINE_SECTION_ENDPOINT_OWNERS in link for link in links)
    if not (cone or spline):
        return ()
    sketch = graph.results[sketch_step.id]
    _,live = _stationary_spatial_curves(sketch_step.parameters,sketch,allow_live=True,allow_direct_native=True)
    branches = _stationary_pipe_paths(sketch,live)
    seen = set()
    for pipe in pipes:
        params = pipe.parameters
        path = params.get('path', ())
        if (pipe.suppressed or pipe.id in graph.blocked or 'base_id' in params
                or not isinstance(path, (list, tuple)) or len(path) != 1
                or not isinstance(path[0], (list, tuple)) or len(path[0]) != 2 or path[0][0] != sketch_step.id
                or not isinstance(path[0][1], str) or not path[0][1].startswith('derived:')
                or any(step.id != pipe.id and pipe.id in feature_dependencies(step) for step in graph.features)):
            return ()
        name = path[0][1].removeprefix('derived:')
        if name in seen or name not in branches:
            return ()
        edge = branches[name]
        if cone and edge.geom_type != cad.GeomType.ELLIPSE:
            return ()
        if spline:
            # The spline Pipe must already follow the complete named
            # branch in model coordinates; no sketch-plane seam is added.
            marker = native_spline_pipe_marker(edge)
            if marker not in (NATIVE_BEZIER_PIPE_PATH, NATIVE_C1_PIPE_PATH) or params.get(marker) is not True:
                return ()
        if _fixed_section_pipe(graph,sketch_step.id,pipe,graph.features,branches) is None:
            return ()
        seen.add(name)
    return tuple(step.id for step in pipes)


def _review_crossed_pair_datums(graph, affected, allowed_values, barriers, protected_ids, *, earlier,
                                reviewed_pipes=()):
    """Review a short run of fixed root or earlier-anchored offset planes."""
    if len(affected) - 1 > _MAX_PAIRED_DATUM_ADVANCE_STEPS:
        if affected[-1].kind == 'datum_plane':
            raise ValueError('Choose an independent datum within the next eight Timeline steps of the linked sketch.')
        raise ValueError('Choose an independent Patch within the next eight Timeline steps of the linked sketch.')
    crossed = tuple(step for step in affected[1:-1] if step.id not in reviewed_pipes)
    anchors = []
    for plane in crossed:
        try:
            _check_datum_to_advance(plane, (plane,), allowed_values, barriers, protected_ids,
                                    pair_anchors=(graph, earlier))
            if plane.parameters.get('method') == 'offset':
                anchors.append(_pair_offset_anchor(graph, plane, earlier, allowed_values, protected_ids))
        except ValueError as error:
            raise ValueError('A sketch with linked sections can cross only active independent datum planes.') from error
        if plane.id in graph.blocked or not isinstance(graph.results.get(plane.id), cad.Plane):
            raise ValueError('A sketch with linked sections can cross only active independent datum planes.')
    if affected[-1].kind == 'datum_plane' and affected[-1].parameters.get('method') == 'offset':
        anchors.append(_pair_offset_anchor(graph, affected[-1], earlier, allowed_values, protected_ids))
    return tuple(dict.fromkeys([*(plane.id for plane in crossed), *anchors]))


def _check_component_later_datum(graph, position, index, scope, allowed_values, protected_ids):
    from UI.model.component_datum_scope import COMPONENT_LOCAL_DATUM, local_datum_fields, read_datum_scope
    from UI.model.component_sketch_body_redefine import owned_body_consumer
    from UI.model.expressions import expression_dependencies

    affected = graph.features[position:index+1]
    earlier = {item.id for item in graph.features[:position]}
    if any(item.id in protected_ids for item in affected):
        raise ValueError('The later datum cannot move through a Timeline group.')
    crossings = tuple(item for item in affected[1:-1] if item.kind != 'datum_plane')
    if crossings:
        witness = owned_body_consumer(graph, affected[0], scope)
        if witness is None or crossings != (witness.step, witness.assignment):
            raise ValueError('Only independent local datums and this sketch’s assigned new body may cross its Timeline.')
    for plane in (item for item in affected[1:] if item not in crossings):
        if (plane.kind != 'datum_plane' or plane.suppressed or plane.input_id is not None
                or plane.parameters.get('method') != COMPONENT_LOCAL_DATUM
                or read_datum_scope(plane.parameters) != scope or plane.id not in graph.results
                or not feature_dependencies(plane) <= earlier):
            raise ValueError('Only independent local datums of this occurrence can move across its sketch.')
        local_datum_fields('datum_plane', plane.parameters)
        for value in plane.parameters['coordinates']:
            if isinstance(value, str) and expression_dependencies(value) - allowed_values:
                raise ValueError('The later datum may use only numeric document parameters, not local measurements.')
    return tuple(item.id for item in affected), bool(crossings)


def _same_active_plane(before, after):
    return (isinstance(before, cad.Plane) and isinstance(after, cad.Plane)
            and (after.origin-before.origin).length <= _TOLERANCE
            and all((getattr(after, axis)-getattr(before, axis)).length <= 1.e-9 for axis in _AXES))


def compatible_redefine_later_datums(graph, sketch_id, *, allow_reorient=False, allow_coplanar=False,
                                     protected_ids=(), component_occurrence=None):
    """Offer explicitly reorderable later planes without mutating their timeline."""
    keep_pairs = component_occurrence is None and _reviewed_fixed_support_references(graph, sketch_id)
    if (_requires_direct_datum(graph, sketch_id) and not keep_pairs
            or keep_pairs and graph.link_issues.get(sketch_id)):
        return ()
    steps, position, old, allowed_values, barriers = _advance_context(graph, sketch_id, keep_pairs=keep_pairs)
    scope = (_redefine_component_scope(graph, steps[position], component_occurrence)
             if component_occurrence is not None else None)
    if scope is not None:
        from UI.model.direct_document_mode import direct_document_root

        if direct_document_root(graph) is not None:
            return ()
    protected = set(protected_ids)
    earlier = {step.id: step for step in steps[:position]} if keep_pairs else None
    choices = []
    advance_steps = _MAX_PAIRED_DATUM_ADVANCE_STEPS if keep_pairs else _MAX_ADVANCE_STEPS
    for i in range(position + 1, min(len(steps), position + advance_steps + 1)):
        step = steps[i]
        target = graph.results.get(step.id)
        if not isinstance(target, cad.Plane):
            continue
        try:
            if scope is None:
                affected = steps[position:i+1]
                _check_datum_to_advance(step, affected, allowed_values, barriers, protected,
                                        pair_anchors=(graph, earlier) if keep_pairs else None)
                if keep_pairs:
                    _review_crossed_pair_datums(graph, affected, allowed_values, barriers, protected, earlier=earlier,
                                                reviewed_pipes=_terminal_section_pipes_in_crossing(graph,affected))
            else:
                _check_component_later_datum(graph, position, i, scope, allowed_values, protected)
        except (ValueError, OverflowError):
            continue
        transform = _eligible_frame_change(old, target, allow_reorient, allow_coplanar)
        if transform is not None:
            choices.append(PlaneChoice(step.id, step.name, i + 1, tuple(transform.shift),
                                       transform.rotation, transform.in_plane_shift))
    return tuple(choices)


def _same_reordered_pair_receiver(graph, staging, step):
    original, staged = graph.results[step.id], staging.results[step.id]
    if staging.feature_step(step.id) != step or not _same_active_plane(original.plane, staged.plane):
        return False
    fixed, live = _stationary_spatial_curves(step.parameters, original,
                                             allow_live=True, allow_direct_native=True)
    transform = SketchFrameChange(original.plane, staged.plane)
    fixed_points = _stationary_live_point_records(graph,step,original)
    if fixed_points != _stationary_live_point_records(staging,step,staged):
        return False
    return _same_local_sketch(original, staged, transform, {**fixed, **live},
                              fixed_live=live,fixed_live_points=fixed_points)


def _verify_crossed_terminal_pipes(graph, candidate, pipe_ids, *, fixed_world_axis=False):
    from UI.model.sketch_pipe import native_spline_pipe_mode

    for identifier in pipe_ids:
        original = graph.feature_step(identifier)
        # A conic can freeze the already reviewed world axis. Native spline
        # sweeps already use a world frame; even the final step must not
        # rewrite their path or add a receiving-plane seam.
        native_spline = native_spline_pipe_mode(original.parameters) is not None
        unchanged = not fixed_world_axis or native_spline
        expected = original if unchanged else candidate.feature_step(identifier)
        _review_fixed_section_pipe(graph, candidate, original, expected,
                                   exact_native_spline=native_spline)


def _same_crossed_datums(graph, candidate, keys):
    return all(candidate.feature_step(key) == graph.feature_step(key)
               and _same_active_plane(graph.results[key], candidate.results.get(key)) for key in keys)


def _stage_later_datum(graph, sketch_id, datum_id, *, protected_ids=(), component_occurrence=None):
    """Reorder exactly one existing datum and verify the unaffected graph before editing."""
    from UI.model.component_graph import component_occurrence_projection
    from UI.model.direct_document_mode import direct_document_root

    keep_pairs = component_occurrence is None and _reviewed_fixed_support_references(graph, sketch_id)
    steps, position, _, allowed_values, barriers = _advance_context(graph, sketch_id, keep_pairs=keep_pairs)
    scope = (_redefine_component_scope(graph, steps[position], component_occurrence)
             if component_occurrence is not None else None)
    index = next((i for i, step in enumerate(steps) if step.id == datum_id), None)
    if index is None or not position < index <= position + _MAX_ADVANCE_STEPS:
        raise ValueError('Choose an active independent datum within the next 64 Timeline steps.')
    datum = steps[index]
    protected = set(protected_ids)
    crosses_assigned_body = False
    crossed_pair_datums = ()
    crossed_section_pipes = ()
    if scope is None:
        affected = steps[position:index+1]
        earlier = {step.id: step for step in steps[:position]} if keep_pairs else None
        affected_ids = _check_datum_to_advance(datum, affected, allowed_values, barriers, protected,
                                               pair_anchors=(graph, earlier) if keep_pairs else None)
        if keep_pairs:
            crossed_section_pipes = _terminal_section_pipes_in_crossing(graph,affected)
            crossed_pair_datums = _review_crossed_pair_datums(
                graph, affected, allowed_values, barriers, protected, earlier=earlier,
                reviewed_pipes=crossed_section_pipes)
    else:
        if direct_document_root(graph) is not None:
            raise ValueError('Only independent local datums of this occurrence can move across its sketch.')
        affected_ids, crosses_assigned_body = _check_component_later_datum(
            graph, position, index, scope, allowed_values, protected)
    if crosses_assigned_body:
        # Ordinary reordering forbids crossing assignments. Here precisely
        # this sketch's terminal creation/assignment pair was reviewed above.
        # Retain every authored record, including materials and annotations.
        data = graph.to_data()
        order = data['features']
        order.insert(position, order.pop(index))
        staging = FeatureGraph.from_data(data, previous=graph)
        if staging.to_data() != data:
            raise ValueError('Moving the later datum would change existing history before redefining the sketch.')
    else:
        staging = graph.reordered_range(index, index, position)
    if (not _same_active_plane(graph.results.get(datum_id), staging.results.get(datum_id))
            or staging.results.keys() != graph.results.keys()
            or staging.latest_solid_id != graph.latest_solid_id or staging.body_names != graph.body_names
            or staging.measurements != graph.measurements or staging.model_dimension_values != graph.model_dimension_values
            or staging.blocked != graph.blocked or staging.link_issues != graph.link_issues):
        raise ValueError('Moving the later datum would change existing history before redefining the sketch.')
    if keep_pairs and (not _same_reordered_pair_receiver(graph, staging, steps[position])
                       or not _same_crossed_datums(graph, staging, crossed_pair_datums)):
        raise ValueError('Moving the later datum would change existing history before redefining the sketch.')
    if scope is not None:
        # Nothing outside the moved datum may acquire a new frame or geometry
        # merely because the Timeline changes. Scoped recipes are replayed.
        from UI.model.component_sketch_body_redefine import check_owned_body_consumer, owned_body_consumer

        original_sketch, staged_sketch = graph.results[sketch_id], staging.results[sketch_id]
        transform = SketchFrameChange(original_sketch.plane, staged_sketch.plane)
        witness = owned_body_consumer(graph, steps[position], scope)
        same_stock = (staging.latest_solid is graph.latest_solid if witness is None else
                      check_owned_body_consumer(graph, staging, witness, transform))
        if (component_occurrence_projection(staging) != component_occurrence_projection(graph)
                or not same_stock
                or not _same_active_plane(original_sketch.plane, staged_sketch.plane)
                or not _same_local_sketch(original_sketch, staged_sketch, transform,
                                          _fixed_spatial_curves(steps[position].parameters, original_sketch))
                or any(not _same_active_plane(graph.results[key], staging.results[key])
                       for key in affected_ids[1:] if graph.feature_step(key).kind == 'datum_plane')):
            raise ValueError('Moving the later datum would change existing history before redefining the sketch.')
    _verify_crossed_terminal_pipes(graph,staging,crossed_section_pipes)
    return staging, AdvancedDatum(datum_id, datum.name, index+1, position+1, affected_ids,
                                  crossed_pair_datums,crossed_section_pipes)


def redefine_sketch_plane_from_later_datum(graph, sketch_id, datum_id, *, allow_reorient=False,
                                           allow_reproject=False, allow_placements=False, allow_coplanar=False,
                                           protected_ids=(), component_occurrence=None):
    """Move exactly one reviewed existing datum before the sketch and commit as one graph."""
    staging, advanced = _stage_later_datum(graph, sketch_id, datum_id, protected_ids=protected_ids,
                                           component_occurrence=component_occurrence)
    original = graph.results[sketch_id].plane
    target = staging.results[datum_id]
    if _eligible_frame_change(original, target, allow_reorient, allow_coplanar) is None:
        raise ValueError('The selected later datum is inactive or its change of frame is not allowed.')
    keep_pairs = component_occurrence is None and _reviewed_fixed_support_references(graph, sketch_id)
    plan = redefine_sketch_plane(staging, sketch_id, datum_id, allow_reorient=allow_reorient,
                                 allow_reproject=allow_reproject, allow_placements=allow_placements,
                                 allow_coplanar=allow_coplanar, component_occurrence=component_occurrence,
                                 _direct_earlier_datum=keep_pairs)
    if keep_pairs and not _same_crossed_datums(graph, plan.graph, (*advanced.stationary_datum_ids, datum_id)):
        raise ValueError('Redefining the linked sketch would change a crossed datum plane.')
    _verify_crossed_terminal_pipes(graph,plan.graph,advanced.stationary_pipe_ids,fixed_world_axis=True)
    return replace(plan, advanced_datum=advanced)


def _check_surface_to_advance(graph, steps, position, index, barriers, protected_ids):
    from UI.model.component_sketch_scope import read_sketch_scope
    from UI.model.surface_body import PATCH_KIND

    surface = steps[index]
    if (surface.kind != PATCH_KIND or surface.suppressed or set(surface.parameters) != {'profile_key'}
            or not isinstance(surface.parameters['profile_key'], str) or surface.input_id is None):
        raise ValueError('Only an independent native planar Patch can move before this sketch.')
    affected = steps[position:index+1]
    if any(step.id in protected_ids for step in affected):
        raise ValueError('The later surface cannot move through a Timeline group.')
    if any(step.kind in barriers or step.kind.startswith(('component_', 'joint_')) for step in affected):
        raise ValueError('The later surface cannot move through assembly or component history.')
    earlier = {step.id: step for step in steps[:position]}
    source = earlier.get(surface.input_id)
    if (source is None or source.kind != 'planar_sketch'
            or feature_dependencies(surface) != {source.id}):
        raise ValueError('All inputs of the later surface must already be before this sketch.')
    pending, reviewed = [source.id], set()
    while pending:
        identifier = pending.pop()
        if identifier in reviewed:
            continue
        support = earlier.get(identifier)
        if (support is None or support.suppressed or identifier not in graph.results
                or graph.link_issues.get(identifier)
                or support.kind.startswith(('component_', 'joint_'))
                or support.kind == 'planar_sketch' and read_sketch_scope(support.parameters) is not None):
            raise ValueError('The later surface has an active dependency that cannot move across the sketch.')
        reviewed.add(identifier)
        pending.extend(feature_dependencies(support) - reviewed)
    frame, _ = _surface_support_frame(graph, surface.id)
    if frame is None:
        raise ValueError('The later surface has no exact planar support.')
    return frame, tuple(step.id for step in affected)


def compatible_redefine_later_surfaces(graph, sketch_id, *, visible_ids, allow_reorient=False,
                                       allow_coplanar=False, protected_ids=()):
    keep_pairs = _reviewed_fixed_support_references(graph, sketch_id)
    if (_requires_direct_datum(graph, sketch_id) and not keep_pairs
            or keep_pairs and graph.link_issues.get(sketch_id)):
        return ()
    steps, position, old, allowed_values, barriers = _advance_context(graph, sketch_id, keep_pairs=keep_pairs)
    visible, protected = set(visible_ids), set(protected_ids)
    choices = []
    advance_steps = _MAX_PAIRED_DATUM_ADVANCE_STEPS if keep_pairs else _MAX_ADVANCE_STEPS
    for index in range(position + 1, min(len(steps), position + advance_steps + 1)):
        surface = steps[index]
        if surface.id not in visible or keep_pairs and not _independent_root_patch(
                graph, steps[:position], surface):
            continue
        try:
            frame, _ = _check_surface_to_advance(graph, steps, position, index, barriers, protected)
            if keep_pairs:
                affected = steps[position:index+1]
                _review_crossed_pair_datums(graph,affected,allowed_values,barriers,protected,
                                           earlier={step.id: step for step in steps[:position]},
                                           reviewed_pipes=_terminal_section_pipes_in_crossing(graph,affected))
        except (ValueError, OverflowError):
            continue
        change = _eligible_frame_change(old, frame, allow_reorient, allow_coplanar)
        if change is not None:
            choices.append(PlaneSurfaceChoice(surface.id, surface.name, index + 1,
                                               change.rotation, change.in_plane_shift))
    return tuple(choices)


def _native_brep_exchange(shape):
    import io

    from OCP.BRepTools import BRepTools
    from OCP.TopTools import TopTools_FormatVersion

    stream = io.BytesIO()
    # Viewport tessellation is a disposable cache, not a change to the B-rep.
    BRepTools.Write_s(shape.wrapped, stream, False, False, TopTools_FormatVersion.TopTools_FormatVersion_VERSION_3)
    return stream.getvalue()


def _native_surface_exchange(face):
    data = _native_brep_exchange(face)
    if not data:
        raise ValueError('Could not verify the exact native surface after moving it.')
    return data


def redefine_sketch_plane_from_later_surface(graph, sketch_id, surface_id, *, allow_reorient=False,
                                            allow_reproject=False, allow_placements=False, allow_coplanar=False,
                                            protected_ids=(), support_name='Sketch surface support'):
    """Advance exactly one existing Patch, then stage the ordinary linked sketch datum."""
    keep_pairs = _reviewed_fixed_support_references(graph, sketch_id)
    steps, position, old, allowed_values, barriers = _advance_context(graph, sketch_id, keep_pairs=keep_pairs)
    index = next((i for i, step in enumerate(steps) if step.id == surface_id), None)
    if index is None or not position < index <= position + _MAX_ADVANCE_STEPS:
        raise ValueError('Choose an active independent surface within the next 64 Timeline steps.')
    protected = set(protected_ids)
    frame, affected_ids = _check_surface_to_advance(graph, steps, position, index, barriers, protected)
    crossed, crossed_section_pipes = (), ()
    if keep_pairs:
        if not _independent_root_patch(graph, steps[:position], steps[index]):
            raise ValueError('The later surface has an active dependency that cannot move across the sketch.')
        affected = steps[position:index+1]
        crossed_section_pipes = _terminal_section_pipes_in_crossing(graph,affected)
        crossed = _review_crossed_pair_datums(graph,affected,allowed_values,barriers,protected,
                                             earlier={step.id: step for step in steps[:position]},
                                             reviewed_pipes=crossed_section_pipes)
    if _eligible_frame_change(old, frame, allow_reorient, allow_coplanar) is None:
        raise ValueError('The selected later surface frame change is not allowed.')
    staged = graph.reordered_range(index, index, position)
    old_face, advanced_face = graph.results[surface_id].face, staged.results[surface_id].face
    new_frame, _ = _surface_support_frame(staged, surface_id)
    if (new_frame is None or (new_frame.origin - frame.origin).length > _TOLERANCE
            or any((getattr(new_frame, axis) - getattr(frame, axis)).length > 1.e-9 for axis in _AXES)
            or (not advanced_face.is_same(old_face) and _native_surface_exchange(advanced_face) != _native_surface_exchange(old_face))
            or staged.results.keys() != graph.results.keys()
            or staged.latest_solid_id != graph.latest_solid_id or staged.body_names != graph.body_names
            or staged.measurements != graph.measurements or staged.model_dimension_values != graph.model_dimension_values
            or staged.blocked != graph.blocked or staged.link_issues != graph.link_issues
            or keep_pairs and (not _same_reordered_pair_receiver(graph, staged, steps[position])
                               or not _same_crossed_datums(graph, staged, crossed))):
        raise ValueError('Moving the later surface would change existing history before redefining the sketch.')
    _verify_crossed_terminal_pipes(graph,staged,crossed_section_pipes)
    plan = redefine_sketch_plane_from_surface(staged, sketch_id, surface_id, allow_reorient=allow_reorient,
                                              allow_reproject=allow_reproject, allow_placements=allow_placements,
                                              allow_coplanar=allow_coplanar, support_name=support_name)
    if keep_pairs:
        final_face = getattr(plan.graph.results.get(surface_id), 'face', None)
        if (not _same_crossed_datums(graph, plan.graph, crossed)
                or plan.graph.feature_step(surface_id) != steps[index] or final_face is None
                or not final_face.is_same(old_face) and _native_surface_exchange(final_face) != _native_surface_exchange(old_face)):
            raise ValueError('Redefining the linked sketch would change the reviewed Patch or a crossed datum plane.')
    _verify_crossed_terminal_pipes(graph,plan.graph,crossed_section_pipes,fixed_world_axis=True)
    return replace(plan, advanced_surface=AdvancedDatum(
        surface_id, steps[index].name, index + 1, position + 1, affected_ids,crossed,crossed_section_pipes))


def _uses_only_owned_inline_path(params,graph,sketch_id):
    path = params.get('path')
    edges = {name for name,_ in graph.results[sketch_id].inline_spatial_edges}
    return (isinstance(path,list) and bool(path)
            and all(isinstance(ref,list) and len(ref) == 2 and ref[0] == sketch_id
                    and isinstance(ref[1],str) and ref[1] in edges for ref in path))


def _local_sweep_recipe(graph, sketch_id, step, *, metadata=(), dependencies=()):
    """Same checked geometry recipe for Root and a reviewed owned body."""
    params = step.parameters
    allowed = {'path','operation','orientation','fraction','profile','profile_index',
               'profile_key','profile_count','profile_witness','twist','sweep_taper',*metadata}
    return (step.input_id == sketch_id and step.id in graph.results
            and not params.keys()-allowed and params.get('operation','new_body') == 'new_body'
            and params.get('orientation','follow') == 'follow'
            and params.get('twist',0) == 0 and params.get('sweep_taper',0) == 0
            and _uses_only_owned_inline_path(params,graph,sketch_id)
            and feature_dependencies(step) == {sketch_id, *dependencies})


def _require_local_sweep(graph, sketch_id, step):
    if not _local_sweep_recipe(graph, sketch_id, step):
        raise ValueError(f'“{step.name}” needs an isolated Sweep using only this sketch’s own profile and embedded 3D path.')


def _local_pipe_recipe(graph, sketch_id, step, *, metadata=(), dependencies=()):
    from UI.model.sketch_pipe import EMBEDDED_PIPE_PATH

    params = step.parameters
    allowed = {'path','operation','section','size','percent','reverse','thickness',EMBEDDED_PIPE_PATH,*metadata}
    return (step.input_id == sketch_id and step.id in graph.results
            and not params.keys()-allowed and params.get('operation','new_body') == 'new_body'
            and params.get('section','circular') == 'circular'
            and _uses_only_owned_inline_path(params,graph,sketch_id)
            and feature_dependencies(step) == {sketch_id, *dependencies})


def _require_local_pipe(graph, sketch_id, step):
    if not _local_pipe_recipe(graph, sketch_id, step):
        raise ValueError(f'“{step.name}” needs an isolated circular Pipe on an embedded 3D path or a complete live supported section.')


def _independent_pipe_stock(graph, steps, base, sketch_id):
    # A stock operand must not be produced by this sketch even indirectly.
    # Common ancestors (e.g. the source solid of a projection) are fine.
    history = {feature.id: feature for feature in steps}
    pending, visited = [base], set()
    while pending:
        identity = pending.pop()
        if identity in visited:
            continue
        if identity == sketch_id or identity not in history or identity not in graph.results:
            return False
        visited.add(identity)
        pending.extend(feature_dependencies(history[identity]) - {None})
    return bool(graph.body_names.get(base))


def _earlier_pipe_move_support(graph, steps, receiver_id, support_id):
    """An independent support must have an entirely earlier, built ancestry."""
    history = {step.id: (index, step) for index, step in enumerate(steps)}
    receiver = history.get(receiver_id)
    if receiver is None:
        return False
    pending = [(support_id, receiver[0])]
    visited = set()
    while pending:
        identity, limit = pending.pop()
        record = history.get(identity)
        if record is None or record[0] >= limit or identity not in graph.results:
            return False
        if identity in visited:
            continue
        visited.add(identity)
        station, step = record
        pending.extend((parent, station) for parent in feature_dependencies(step) - {None})
    return True


def _owned_pipe_support_move(graph, steps, receiver_id, predecessor, move):
    from UI.model.referenced_move import REFERENCED_MOVE
    from UI.model.sketch_reprojected_move_support import construction_motion, construction_move_dependencies

    args = move.parameters
    if set(args) != {REFERENCED_MOVE, 'copy', 'body_targets'}:
        return False
    recipe = args[REFERENCED_MOVE]
    supports = construction_move_dependencies(recipe)
    if not supports or len(supports) != 1:
        return False
    support, = supports
    if (feature_dependencies(move) != {predecessor.id, support}
            or not _earlier_pipe_move_support(graph, steps, receiver_id, support)):
        return False
    try:
        witness = construction_motion(graph, move.id, recipe)
    except (TypeError, ValueError):
        return False
    return bool(witness.angle if witness.angle is not None else any(witness.displacement))


def _owned_pipe_rigid_move(graph, steps, pipe, predecessor, move, target, names, *, allow_rotation):
    from UI.model.referenced_move import REFERENCED_MOVE

    args = move.parameters
    if (move.kind != 'move' or move.input_id != predecessor.id or move.id not in graph.results
            or args.get('copy', False) is not False or args.get('body_targets') != [target]
            or graph.body_names.get(predecessor.id) != names or graph.body_names.get(move.id) != names):
        return False
    if REFERENCED_MOVE in args:
        return allow_rotation and _owned_pipe_support_move(graph, steps, pipe.input_id, predecessor, move)
    if (feature_dependencies(move) != {predecessor.id}
            or set(args) - {'translation', 'rotation', 'pivot', 'copy', 'body_targets'}):
        return False
    travel = args.get('translation', (0., 0., 0.))
    spin, pivot = (args.get(key, (0., 0., 0.)) for key in ('rotation', 'pivot'))
    for vector in (travel, spin, pivot):
        if (not isinstance(vector, (list, tuple)) or len(vector) != 3
                or any(type(value) not in (int, float) or not -1.e6 <= value <= 1.e6 for value in vector)):
            return False
    # Nonzero rotation must carry its true fixed world pivot.
    if any(spin) and (not allow_rotation or 'pivot' not in args):
        return False
    return any(spin) or any(travel)


def _terminal_pipe_rigid_chain(graph, steps, pipe, consumers, *, limit, allow_rotation=True):
    if not pipe.parameters.get('base_id'):
        return None
    target=f'body:{pipe.id}'
    names=graph.body_names.get(pipe.id,())
    if len(names)<2 or names[-1]!=target or names.count(target)!=1:
        return None
    chain=[]
    predecessor=pipe
    while consumers:
        if len(consumers)!=1 or len(chain)>=limit:
            return None
        move,=consumers
        if not _owned_pipe_rigid_move(graph, steps, pipe, predecessor, move, target, names,
                                      allow_rotation=allow_rotation):
            return None
        chain.append(move)
        predecessor=move
        consumers=tuple(other for other in steps if other.id!=move.id and move.id in feature_dependencies(other))
    return tuple(chain)


def _stationary_pipe_paths(sketch, live):
    sections = (sketch.reference_section_curves | {name for name, _ in sketch.live_cylinder_spline_rims}
                | sketch.live_planar_spline_boundaries)
    return {name: edge for name, edge in live.items() if name in sections and name not in sketch.interior_reference_sections}


def _fixed_section_pipe(graph, sketch_id, step, steps, fixed_live, *, allow_move=False):
    from UI.model.sketch_pipe import (
        CYLINDER_SPLINE_RIM_PIPE, cylinder_spline_rim_pipe_candidates, FIXED_SECTION_PIPE_AXIS,
        FIXED_SECTION_PIPE_OPTIONS, NATIVE_OPEN_CONIC_PIPE_OPTIONS, native_open_conic_pipe_mode,
        NATIVE_SPLINE_PIPE_KINDS, NATIVE_SPLINE_PIPE_OPTIONS, native_open_conic_section_candidates,
        native_spline_pipe_marker, native_spline_pipe_mode, section_pipe_paths,
    )

    if not fixed_live or step.input_id != sketch_id or step.id not in graph.results:
        return None
    params = step.parameters
    if CYLINDER_SPLINE_RIM_PIPE in params:
        ref, = params['path']
        sketch = graph.results[sketch_id]
        witnessed = cylinder_spline_rim_pipe_candidates(sketch_id, sketch).get(tuple(ref))
        consumers = tuple(other for other in steps if other.id != step.id and step.id in feature_dependencies(other))
        moves = ()
        if consumers:
            # Preserve the narrower translation-only contract of the
            # specially certified cylinder/rim transition pipe.
            moves = _terminal_pipe_rigid_chain(graph, steps, step, consumers, allow_rotation=False,limit=1)
            if moves is None or not allow_move:
                return None
        base = params.get('base_id')
        dependencies = {sketch_id}
        if base is not None:
            if not _independent_pipe_stock(graph, steps, base, sketch_id):
                return None
            dependencies.add(base)
        if (witnessed is not None and witnessed[1] == params[CYLINDER_SPLINE_RIM_PIPE]
                and ref[1].removeprefix('derived:') in fixed_live
                and feature_dependencies(step) == dependencies):
            return step, moves
        return None
    spline_mode = native_spline_pipe_mode(params)
    conic_mode = native_open_conic_pipe_mode(params)
    allowed = (NATIVE_OPEN_CONIC_PIPE_OPTIONS if conic_mode else
               NATIVE_SPLINE_PIPE_OPTIONS if spline_mode else FIXED_SECTION_PIPE_OPTIONS)
    base = params.get('base_id')
    if 'base_id' in params and (not isinstance(base, str)
                               or not _independent_pipe_stock(graph, steps, base, sketch_id)):
        return None
    dependencies = {sketch_id} if base is None else {sketch_id, base}
    if (params.keys() - allowed or params.get('operation', 'new_body') != 'new_body'
            or params.get('section', 'circular') != 'circular' or feature_dependencies(step) != dependencies):
        return None
    consumers = tuple(other for other in steps if step.id in feature_dependencies(other) and other.id != step.id)
    moves = ()
    if consumers:
        from UI.model.sketch_reprojected_moves import MAX_REVIEWED_PLACEMENTS

        moves = _terminal_pipe_rigid_chain(graph, steps, step, consumers, limit=MAX_REVIEWED_PLACEMENTS)
        if moves is None or not allow_move:
            return None
    sketch = graph.results[sketch_id]
    eligible = {(sketch_id, 'derived:' + name): edge for name, edge in fixed_live.items()}
    for branch in section_pipe_paths(sketch_id, sketch, eligible):
        if params.get('path') != [list(ref) for ref in branch]:
            continue
        kinds = {eligible[ref].geom_type for ref in branch}
        if conic_mode:
            if len(branch) == 1 and branch[0] in native_open_conic_section_candidates(sketch_id, sketch, conic_mode):
                return step, moves
            continue
        if (spline_mode and len(branch) == 1 and kinds == {NATIVE_SPLINE_PIPE_KINDS[spline_mode]}
                and native_spline_pipe_marker(eligible[branch[0]]) == spline_mode):
            # Certified native spline sweeps already use a world frame.
            return step, moves
        if not spline_mode and kinds == {cad.GeomType.LINE} and FIXED_SECTION_PIPE_AXIS not in params:
            return step, moves
        if not spline_mode and kinds <= {cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE}:
            # OCCT's generated conic sweep depends on the circular section seam.
            # Freeze the original world axis, never derive it from a new datum.
            axis = params.get(FIXED_SECTION_PIPE_AXIS, list(sketch.plane.z_dir))
            return replace(step, parameters={**params, FIXED_SECTION_PIPE_AXIS: axis}), moves
    return None


def _same_native_pipe_exchange(old, new):
    # Compare complete topological/analytic solids, including world placement
    # and root orientation, not a sampled mesh, volume or approximate hash.
    try:
        before = _native_brep_exchange(old)
        return bool(before) and before == _native_brep_exchange(new)
    except (RuntimeError, ValueError, OSError):
        # A writer failure is inconclusive, never proof of equivalence.
        return False


def _same_stationary_pipe_solid(old, new, *, exact_native_spline=False):
    if old.is_same(new):
        return True
    if exact_native_spline and _same_native_pipe_exchange(old, new):
        return True
    tolerance = max(1.e-8, old.volume * 1.e-8)
    return (abs(old.volume - new.volume) <= tolerance
            and (old.center() - new.center()).length <= _TOLERANCE
            and abs(old.volume - _overlap(old, new, 'volume')) <= tolerance)


def _review_fixed_section_pipe(graph, candidate, step, reviewed, *, exact_native_spline=False):
    base = step.parameters.get('base_id')
    names = graph.body_names[step.id]
    expected = (*graph.body_names.get(base, ()), f'body:{step.id}')
    if (expected == names == candidate.body_names[step.id]
            and reviewed == candidate.feature_step(step.id)):
        before = tuple(graph.results[step.id].solids())
        after = tuple(candidate.results[step.id].solids())
        old_stock = () if base is None else tuple(graph.results[base].solids())
        new_stock = () if base is None else tuple(candidate.results[base].solids())
        # Check that each output retained its exact local stock shape, in
        # order. Then compare corresponding world bodies across rebuilds.
        if (len(before) == len(after) == len(expected)
                and len(old_stock) == len(new_stock) == len(expected) - 1
                and all(left.is_same(stock) for left, stock in zip(before[:-1], old_stock, strict=True))
                and all(right.is_same(stock) for right, stock in zip(after[:-1], new_stock, strict=True))
                and all(_same_stationary_pipe_solid(left, right) for left, right in zip(before[:-1], after[:-1], strict=True))
                and _same_stationary_pipe_solid(
                    before[-1], after[-1],
                    exact_native_spline=exact_native_spline and base is None and reviewed == step)):
            return
    raise ValueError(f'“{step.name}” did not retain the same circular Pipe in model coordinates.')


def _review_stationary_pipe_placement(graph, candidate, pipe, predecessor, move):
    from UI.model.sketch_reprojected_moves import review_placement

    reviewed = review_placement(graph, candidate, move, _overlap)
    if reviewed.input_id!=predecessor.id or reviewed.targets != (f'body:{pipe.id}',):
        raise ValueError(f'“{move.name}” did not keep the same selected tube.')
    for model in (graph, candidate):
        prior = tuple(model.results[predecessor.id].solids())
        current = tuple(model.results[move.id].solids())
        if (len(prior) != len(current) or
                not all(left.is_same(right) for left, right in zip(prior[:-1], current[:-1], strict=True))):
            raise ValueError(f'“{move.name}” changed stock outside the placed tube.')
    previous = tuple(graph.results[move.id].solids())[-1]
    result = tuple(candidate.results[move.id].solids())[-1]
    if not _same_stationary_pipe_solid(previous, result):
        raise ValueError(f'“{move.name}” did not retain the placed tube in model coordinates.')
    return reviewed


def _require_local_revolve(graph, sketch_id, step):
    args = step.parameters
    allowed = {'angle','second_angle','reverse','full_revolution','operation','sketch_axis','axis_selection',
               'profile','profile_index','profile_key','profile_count','profile_witness'}
    axis = args.get('axis_selection')
    local = (
        axis is None and args.get('sketch_axis') in ('horizontal','vertical')
        or args.get('sketch_axis') is None and isinstance(axis,dict) and (
            axis.get('kind') == 'sketch_line' or
            axis.get('kind') == 'sketch_curve' and axis.get('feature_id') == sketch_id))
    if (not local or step.input_id != sketch_id or step.id not in graph.results
            or args.keys()-allowed or args.get('operation','new_body') != 'new_body'
            or feature_dependencies(step) != {sketch_id}):
        raise ValueError(f'“{step.name}” needs an isolated Revolve using only an axis and profile owned by this sketch.')


def _review_revolved_axis(graph,candidate,step,transform):
    from UI.model.operation_geometry import revolution_axis

    selection = step.parameters.get('axis_selection')
    if selection is None:
        return  # horizontal/vertical intrinsic to both sketch planes
    old_start,old_axis = revolution_axis(selection,graph.results[step.input_id],results=graph.results)
    new_start,new_axis = revolution_axis(selection,candidate.results[step.input_id],results=candidate.results)
    moved_start = transform.point(cad.Vector(old_start))
    moved_axis = transform.point(cad.Vector(old_start)+cad.Vector(old_axis))-moved_start
    if ((moved_start-cad.Vector(new_start)).length > _TOLERANCE
            or (moved_axis.normalized()-cad.Vector(new_axis).normalized()).length > 1.e-8):
        raise ValueError('The Revolve axis did not keep the same directed local geometry.')


def _dependent_bodies(steps, graph, sketch_id, *, allow_moves=False, allow_rigid_moves=False,
                      fixed_live=()):
    from UI.model.sketch_reprojected_moves import placement_chain

    from UI.model.sketch_local_boolean import local_boolean_stock

    extrusions, rigid, booleans, fixed_pipes = [], [], {}, []
    for step in steps:
        if (step.kind == 'extrude' and sketch_id in feature_dependencies(step)
                and step.parameters.get('operation', 'new_body') in ('cut', 'join')):
            base_id = local_boolean_stock(step, sketch_id, graph)
            if (base_id in booleans
                    or any(base_id in feature_dependencies(item) and item.id != step.id for item in steps)):
                raise ValueError('A moving stock Boolean cannot share stock or have another history consumer.')
            booleans[base_id] = step
    boolean_ids = {step.id for step in booleans.values()}
    chain_steps = tuple(step for step in steps if step.id not in boolean_ids)
    boolean_chains = tuple((stock, step, placement_chain(steps, graph, step, enabled=True))
                           for stock, step in booleans.items())
    if not allow_rigid_moves and any(chain for _, _, chain in boolean_chains):
        raise ValueError('Enable downstream placement review to keep the operations after the moving Cut or Join.')
    selectors = {'sweep': _require_local_sweep, 'revolve': _require_local_revolve,
                 'pipe': _require_local_pipe}
    for step in chain_steps:
        if sketch_id not in feature_dependencies(step):
            continue
        if step.kind == 'pipe':
            reviewed = _fixed_section_pipe(graph, sketch_id, step, steps, fixed_live,
                                           allow_move=allow_rigid_moves)
            if reviewed is not None:
                fixed_pipes.append((step, *reviewed))
                continue
        if (native := selectors.get(step.kind)) is not None:
            native(graph, sketch_id, step)
            if not allow_rigid_moves and any(step.id in feature_dependencies(other) for other in chain_steps):
                label = {'sweep': 'Sweep', 'revolve': 'Revolve', 'pipe': 'circular Pipe'}[step.kind]
                raise ValueError(f'“{step.name}” needs an isolated {label} or explicit downstream placement review.')
            rigid.append((step, placement_chain(chain_steps, graph, step, enabled=allow_rigid_moves)))
            continue
        p = step.parameters
        incompatible = ('base_id', 'target', 'start', 'second_target', 'affected', 'curves', 'profile_faces', 'thickness')
        if (step.kind != 'extrude' or step.input_id != sketch_id or step.id not in graph.results
                or p.get('operation', 'new_body') != 'new_body' or p.get('extent', 'distance') != 'distance'
                or p.get('second_extent') not in (None, 'distance') or any(p.get(key) is not None for key in incompatible)
                or feature_dependencies(step) != {sketch_id}):
            raise ValueError(f'“{step.name}” is not an isolated closed-profile, fixed-distance New Body extrusion.')
        chain = placement_chain(chain_steps, graph, step, enabled=allow_moves)
        extrusions.append((step, chain))
    roots = {step.id for step, _ in (*extrusions, *rigid)}
    if booleans.keys() - roots:
        raise ValueError('Both Boolean operands must be authored by this sketch and move with it.')
    return tuple(extrusions), tuple(rigid), boolean_chains, tuple(fixed_pipes)


def can_review_redefine_placements(graph, sketch_id):
    """Offer the optional review only for a supported downstream chain."""
    try:
        sketch = graph.results.get(sketch_id)
        fixed_live = {}
        if sketch is not None and any(step.kind == 'pipe' and step.input_id == sketch_id
                                      and step.parameters.get('base_id') for step in graph.features):
            try:
                _, live = _stationary_spatial_curves(graph.feature_step(sketch_id).parameters, sketch,
                                                     allow_live=True, allow_direct_native=True)
            except ValueError:
                live = {}
            fixed_live = _stationary_pipe_paths(sketch, live)
        extrusions, rigid, booleans, pipes = _dependent_bodies(
            graph.features, graph, sketch_id, allow_moves=True, allow_rigid_moves=True, fixed_live=fixed_live)
        return (any(chain for _, chain in (*extrusions, *rigid))
                or any(chain for _, _, chain in booleans)
                or any(chain for _, _, chain in pipes))
    except (ValueError, RuntimeError):
        return False


def _overlap(shape, other, measure):
    overlap = shape.intersect(other)
    if isinstance(overlap, list):
        parts = overlap
    elif overlap:
        parts = overlap.faces() if measure == 'area' else overlap.solids()
    else:
        parts = ()
    kind = cad.Face if measure == 'area' else cad.Solid
    return sum(getattr(part, measure) for part in parts if isinstance(part, kind))


def _same_moved_geometry(before, after, transform, measure):
    expected = getattr(before, measure)
    tolerance = max(1.e-8, expected * 1.e-8)
    return (abs(expected - getattr(after, measure)) <= tolerance
            and (transform.point(before.center()) - after.center()).length <= _TOLERANCE
            and abs(expected - _overlap(transform.shape(before), after, measure)) <= tolerance)


def _same_curves(old, new, transform):
    if len(old) != len(new):
        return False
    for (name, first), (other, second) in zip(old, new):
        if (name != other or first.geom_type != second.geom_type
                or abs(first.length - second.length) > _TOLERANCE
                or first.is_closed != second.is_closed):
            return False
        moved = transform.shape(first)
        if first.is_closed and first.geom_type == cad.GeomType.CIRCLE:
            # OCCT's arbitrary parameter seam can change when a full circle
            # is rebuilt in a new world frame. A closed circle has no endpoint
            # to preserve; compare its analytic center, radius, and normal.
            from UI.model.curve_spans import native_curve
            original, _, _ = native_curve(moved)
            changed, _, _ = native_curve(second)
            if ((moved.arc_center - second.arc_center).length > _TOLERANCE
                    or abs(moved.radius - second.radius) > _TOLERANCE
                    or abs(original.Axis().Direction().Dot(changed.Axis().Direction())) < 1. - 1.e-10):
                return False
            continue
        # Match the parameter direction as well as the location, because
        # downstream references can use a particular end of a shared edge.
        for t in (0., .13, .25, .5, .61, .75, .91, 1.):
            if (moved.position_at(t) - second.position_at(t)).length > _TOLERANCE:
                return False
        if first.geom_type in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE, cad.GeomType.OFFSET):
            from UI.model.sketch_curve_identity import same_native_planar_curve
            if not same_native_planar_curve(moved, second, transform.target):
                return False
    return True


def _match_profiles(before, after):
    old_keys, new_keys = before.profile_keys, after.profile_keys
    if old_keys == new_keys:
        return zip(before.profiles, after.profiles)
    if (None in old_keys or len(set(old_keys)) != len(old_keys)
            or len(set(new_keys)) != len(new_keys) or set(old_keys) != set(new_keys)):
        return None
    profiles = dict(zip(new_keys, after.profiles))
    return ((face, profiles[key]) for key, face in zip(old_keys, before.profiles))


def _same_local_sketch(old, new, transform, fixed, *, fixed_live=(), fixed_live_points=(),
                       fixed_detached_points=(), reprojecting=False, moved_points=frozenset(), moved_guides=frozenset()):
    from UI.model.sketch_curve_identity import same_native_planar_curve

    stationary = {name: edge for name, edge in new.spatial_edges}
    live_names = frozenset(fixed_live)
    from UI.model.sketch_generic_trimmed_closest import is_generic_approximate_curve_name

    grouped = live_names & old.reference_section_curves
    approximate = frozenset(name for name in live_names if is_generic_approximate_curve_name(name))
    single = live_names - grouped - approximate
    if any(not _reference_only_approximate(sketch,name) for name in approximate for sketch in (old,new)):
        return False
    if (stationary.keys() != fixed.keys() or not grouped <= new.reference_section_curves
            or not single <= old.off_plane_edge_names or not single <= new.off_plane_edge_names
            or live_names & new.unresolved_section_curves or any(
                not same_native_planar_curve(edge, stationary[name], cad.Plane.XY) for name, edge in fixed.items())):
        return False
    a, b = old.constraint_status, new.constraint_status
    profiles = _match_profiles(old, new)
    if ((a is None) != (b is None) or len(old.profiles) != len(new.profiles) or profiles is None):
        return False
    if a is not None:
        if (a.points.keys() != b.points.keys() or a.radii != b.radii
                or a.degrees_of_freedom != b.degrees_of_freedom or a.status != b.status
                or a.movable_points != b.movable_points or a.movable_radii != b.movable_radii
                or any(not np.allclose(point, b.points[name], rtol=0., atol=1.e-9)
                       for name, point in a.points.items() if name not in moved_points)):
            return False
    for group in ('projectable_curves', 'linked_edges', 'detached_edges', 'offset_edges', 'corner_edges',
                  'mirror_edges', 'pattern_edges', 'inline_spatial_edges'):
        if reprojecting and group == 'linked_edges':
            continue
        original, moved = (tuple((name, edge) for name, edge in getattr(sketch, group)
                                 if (group != 'detached_edges' or name not in fixed)
                                 and (group != 'linked_edges' or name not in live_names)
                                 and (group != 'projectable_curves' or name not in moved_guides))
                           for sketch in (old, new))
        if not _same_curves(original, moved, transform):
            return False
    for group in ('linked_points', 'detached_points'):
        if reprojecting and group == 'linked_points' and not fixed_live_points:
            continue
        before, after = getattr(old, group), getattr(new, group)
        if len(before) != len(after):
            return False
        for index, (point, changed) in enumerate(zip(before, after, strict=True)):
            stationary = index in (fixed_live_points if group == 'linked_points' else fixed_detached_points)
            if reprojecting and group == 'linked_points' and not stationary:
                continue
            expected = point if stationary else transform.point(point)
            if (expected-changed).length > _TOLERANCE:
                return False
    before, after = old.inline_spatial_points, new.inline_spatial_points
    if len(before) != len(after) or any((transform.point(cad.Vector(a))-cad.Vector(b)).length > _TOLERANCE
                                       for a,b in zip(before,after,strict=True)):
        return False
    for group in ('mirror_points', 'pattern_points'):
        before, after = getattr(old, group), getattr(new, group)
        if len(before) != len(after) or any(name != other or (transform.point(point) - moved).length > _TOLERANCE
                                            for (name, point), (other, moved) in zip(before, after)):
            return False
    if old.off_plane_edge_names - live_names != new.off_plane_edge_names - live_names:
        return False
    for attribute in ('mirror_construction_edges', 'pattern_construction_edges', 'suppressed_pattern_instances',
                      'reference_section_curves', 'live_blend_projections','live_closed_revolution_sections',
                      'interior_reference_sections'):
        if getattr(old, attribute) != getattr(new, attribute):
            return False
    return reprojecting or all(_same_moved_geometry(face, moved, transform, 'area') for face, moved in profiles)


def redefine_sketch_plane(graph, sketch_id, plane_id, *, allow_reorient=False, allow_reproject=False,
                          allow_placements=False, allow_coplanar=False, component_occurrence=None,
                          allow_native_chain=False, _direct_earlier_datum=True):
    from UI.model.lost_sketch_support import has_lost_sketch_support,recover_lost_sketch_plane
    if has_lost_sketch_support(graph,sketch_id):
        return recover_lost_sketch_plane(graph,sketch_id,plane_id,component_occurrence=component_occurrence)
    from UI.model.sketch_plane_reprojection import (
        prepared_exact_conic_transition_parameters, review_live_reprojection, review_projected_origin_guides,
        review_resized_extrusion,
    )
    from UI.model.sketch_reprojected_moves import review_placement
    from UI.model.sketch_local_boolean import review_local_boolean
    steps, _, sketch, source = _named_sketch(graph, sketch_id, allow_direct_native=_direct_earlier_datum)
    scope = _redefine_component_scope(graph, sketch, component_occurrence)
    if scope is not None:
        if allow_placements:
            raise ValueError('Component sketch redefinition does not move external links or downstream placements.')
        if allow_reproject:
            from UI.model.component_origin_redefine import confirm_live_component_points

            confirm_live_component_points(graph, sketch)
    choices = compatible_redefine_planes(graph, sketch_id, allow_reorient=allow_reorient,
                                         allow_coplanar=allow_coplanar, component_occurrence=component_occurrence,
                                         _direct_earlier_datum=_direct_earlier_datum)
    choice = next((item for item in choices if item.identifier == plane_id), None)
    if choice is None:
        if scope is not None:
            raise ValueError('Choose a different earlier local plane owned by this exact component occurrence.')
        if allow_reorient:
            raise ValueError('Choose an earlier datum with a different origin or orientation.')
        raise ValueError('Choose an earlier, different parallel datum plane with the same local axes.')
    if allow_native_chain:
        if scope is not None or allow_placements or allow_reproject:
            raise ValueError('Review the isolated native dependency chain separately from placement or projection changes.')
        from UI.model.sketch_native_chain_redefine import review_native_chain
        return review_native_chain(graph,sketch_id,plane_id,choice)
    original = graph.results[sketch_id]
    fixed, fixed_live = _stationary_spatial_curves(sketch.parameters, original, allow_live=scope is None,
                                                  allow_direct_native=_direct_earlier_datum)
    fixed_points = (_stationary_live_point_records(graph, sketch, original)
                    if scope is None and _direct_earlier_datum else {})
    detached_points = (_stationary_detached_point_records(sketch, original)
                       if scope is None and _direct_earlier_datum else {})
    spatial = _review_inline_spatial_curves(sketch.parameters,original)
    target = graph.results[plane_id]
    from UI.model.sketch_generic_trimmed_closest import is_generic_approximate_curve_name
    single_native = {name: edge for name, edge in fixed_live.items() if name not in original.reference_section_curves
                     and not is_generic_approximate_curve_name(name)}
    for edge in (*fixed.values(), *single_native.values()):
        bounds = target.to_local_coords(edge).bounding_box()
        if max(abs(bounds.min.Z), abs(bounds.max.Z)) <= 1.e-6:
            raise ValueError('The new plane would turn a fixed 3D curve into a planar profile boundary.')
    witness = None
    if scope is not None:
        from UI.model.component_sketch_body_redefine import owned_body_consumer

        witness = owned_body_consumer(graph, sketch, scope)
        extrusions, rigid, booleans, fixed_pipes = (), (), (), ()
    else:
        extrusions, rigid, booleans, fixed_pipes = _dependent_bodies(steps, graph, sketch_id,
            allow_moves=allow_placements or allow_reproject and bool(sketch.parameters.get('links')),
            allow_rigid_moves=allow_placements,
            fixed_live=_stationary_pipe_paths(original, fixed_live) if _direct_earlier_datum else ())
    prepared, conic_transition_review = sketch.parameters, False
    if allow_reproject and _direct_earlier_datum and scope is None and not (fixed_points or detached_points):
        prepared, conic_transition_review = prepared_exact_conic_transition_parameters(sketch.parameters, original)
    if any(step != reviewed for step, reviewed, _ in fixed_pipes):
        replacements = {step.id: reviewed for step, reviewed, _ in fixed_pipes if step != reviewed}
        replacements[sketch_id] = replace(sketch, input_id=plane_id, parameters=prepared)
        candidate = graph.replacing_many(replacements)
    else:
        candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
        if conic_transition_review:
            candidate.edit(sketch_id, input_id=plane_id, parameters=prepared)
        else:
            candidate.edit(sketch_id, input_id=plane_id)
    if (graph.latest_solid_id != candidate.latest_solid_id or candidate.blocked.keys() - graph.blocked.keys()
            or candidate.link_issues != graph.link_issues):
        raise ValueError('Changing the sketch plane would break another model dependency.')
    if scope is not None:
        from UI.model.component_graph import component_projection
        from UI.model.component_sketch_scope import read_sketch_scope

        if ((witness is None and candidate.latest_solid is not graph.latest_solid)
                or candidate.body_names != graph.body_names
                or component_projection(candidate) != component_projection(graph)
                or read_sketch_scope(candidate.feature_step(sketch_id).parameters) != scope):
            raise ValueError('Changing this sketch plane would alter component ownership or unrelated solids.')
    original_links = sketch.parameters.get('links', ())
    candidate_step = candidate.feature_step(sketch_id)
    candidate_links = candidate_step.parameters.get('links', ())
    # If and only if every fixed live curve is a previously certified
    # model-space curve, the explicit reprojection review may change the
    # fallback of the separate planar Project records.
    certified_spatial_links = {link['id']: names for link in original_links
                               if (names := _stationary_reprojection_names(link)) and names <= fixed_live.keys()}
    certified_names = frozenset(name for names in certified_spatial_links.values() for name in names)
    mixed_ids = (frozenset(certified_spatial_links) if allow_reproject and not fixed_points and not detached_points
                 and certified_spatial_links and certified_names == frozenset(fixed_live) else frozenset())
    if (fixed_live or fixed_points) and candidate_links != original_links:
        if not mixed_ids or len(original_links) != len(candidate_links):
            raise ValueError('The live spatial reference recipe changed during sketch plane review.')
        for previous, current in zip(original_links, candidate_links, strict=True):
            if previous['id'] in mixed_ids or previous.get('operation') != 'project':
                identical = current == previous
            else:
                identical = ({k:v for k,v in current.items() if k != 'fallback'}
                             == {k:v for k,v in previous.items() if k != 'fallback'})
            if not identical:
                raise ValueError('The live spatial reference recipe changed during sketch plane review.')
    changed = candidate.results[sketch_id]
    transform = SketchFrameChange(source, changed.plane)
    review = None
    moved_guides = frozenset()
    stationary = {**fixed, **fixed_live}
    if detached_points and candidate.feature_step(sketch_id).parameters.get('detached_links') != sketch.parameters.get('detached_links'):
        raise ValueError('The detached model point record changed during sketch plane review.')
    strict = _same_local_sketch(original, changed, transform, stationary, fixed_live=fixed_live,
                                fixed_live_points=fixed_points, fixed_detached_points=detached_points)
    if not strict and allow_reproject and not (fixed_points or detached_points) and (original.linked_edges or original.linked_points):
        if scope is not None:
            from UI.model.component_origin_redefine import review_component_origin_redefinition

            review, moved_guides = review_component_origin_redefinition(graph, candidate, sketch_id, transform)
        else:
            moved_points, moved_guides = review_projected_origin_guides(original, changed, sketch.parameters)
            if not _same_local_sketch(original, changed, transform, stationary, fixed_live=fixed_live, reprojecting=True,
                                      moved_points=moved_points, moved_guides=moved_guides):
                raise ValueError('Reprojecting would change native sketch geometry, constraints, or profile identities.')
            review = review_live_reprojection(original, changed, sketch, candidate_step,
                                              transform, _same_curves, _same_moved_geometry,
                                              fixed_spatial_ids=mixed_ids)
    if conic_transition_review and strict:
        # Even if the projected shape happens not to resize, an eligible
        # bypass must still pass the independent projection identity review.
        review_live_reprojection(original, changed, sketch, candidate_step, transform, _same_curves,
                                 _same_moved_geometry, fixed_spatial_ids=mixed_ids)
    if (not strict and review is None) or graph.measurements.get(sketch_id) != candidate.measurements.get(sketch_id):
        if original.linked_edges or original.linked_points:
            raise ValueError('The selected plane changes the local projected geometry. Keep this plane or break the link first.')
        raise ValueError('Cannot preserve local coordinates, constraints, or exact profile identities on this plane.')
    if witness is not None:
        from UI.model.component_sketch_body_redefine import check_owned_body_consumer

        if not check_owned_body_consumer(graph, candidate, witness, transform):
            raise ValueError('The owned new body could not move without altering unrelated solids.')
    resized, moves = [], []
    verified_extrusions = []
    for step, reviewed, chain in fixed_pipes:
        _review_fixed_section_pipe(graph, candidate, step, reviewed)
        predecessor=step
        for move in chain:
            moves.append(_review_stationary_pipe_placement(graph,candidate,step,predecessor,move))
            predecessor=move
    for step, chain in rigid:
        if step.kind == 'revolve':
            _review_revolved_axis(graph,candidate,step,transform)
        if step.kind != 'pipe':
            old_index = sketch_profile_index(original,step.parameters)
            new_index = sketch_profile_index(changed,step.parameters)
            key = original.profile_keys[old_index]
            if (key is None or key != changed.profile_keys[new_index]
                    or step.parameters.get('profile_key',key) != key):
                raise ValueError(f'Cannot preserve the selected profile identity for “{step.name}”.')
        old_solids = graph.results[step.id].solids()
        new_solids = candidate.results[step.id].solids()
        if (len(old_solids) != 1 or len(new_solids) != 1
                or graph.body_names[step.id] != candidate.body_names[step.id]
                or not _same_moved_geometry(old_solids[0],new_solids[0],transform,'volume')):
            label = {'sweep':'Sweep','revolve':'Revolve','pipe':'Pipe'}[step.kind]
            raise ValueError(f'“{step.name}” did not rebuild as the same exact {label} body on the new plane.')
        moves.extend(review_placement(graph, candidate, item, _overlap) for item in chain)
    for step, chain in extrusions:
        pairs = []
        selectors = step.parameters.get('profiles', [step.parameters])
        for selector in selectors:
            a = sketch_profile_index(original, selector)
            b = sketch_profile_index(changed, selector)
            key = original.profile_keys[a]
            pairs.append((key, original.profiles[a], changed.profiles[b]))
            if key is None or key != changed.profile_keys[b] or (selector.get('profile_key') not in (None, key)):
                raise ValueError(f'Cannot preserve the selected profile identity for “{step.name}”.')
        old, new = graph.results[step.id].solids(), candidate.results[step.id].solids()
        if review is not None and any(key in review.profile_keys for key, _, _ in pairs):
            if graph.body_names[step.id] != candidate.body_names[step.id]:
                raise ValueError(f'Cannot preserve the extruded body identity for “{step.name}”.')
            resized.append(review_resized_extrusion(step, old, new, pairs, source, changed.plane, _overlap,
                                                     variables=graph.values_for(step.id, typed=True)))
            moves.extend(review_placement(graph, candidate, item, _overlap) for item in chain)
            continue
        if chain and not allow_placements:
            raise ValueError('The downstream placement can only be reviewed with a genuinely resized linked extrusion.')
        if (not old or len(old) != len(new) or graph.body_names[step.id] != candidate.body_names[step.id]
                or any(not _same_moved_geometry(a, b, transform, 'volume') for a, b in zip(old, new))):
            raise ValueError(f'“{step.name}” did not rebuild as the same exact body on the new plane.')
        verified_extrusions.append(step.id)
        # Prove the extrusion is the same solid in the new sketch frame
        # first. Then prove the unchanged world-space placement recipe on
        # both complete solids; the final center alone is not evidence.
        moves.extend(review_placement(graph, candidate, item, _overlap) for item in chain)
    if booleans and review is not None:
        raise ValueError('A moving stock Boolean requires unchanged local sketch profiles.')
    boolean_reviews = []
    for base, step, chain in booleans:
        boolean_reviews.append(review_local_boolean(graph, candidate, step, base, transform))
        # Verify the same stock/tool/result before considering any subsequent
        # world transform. A downstream solid cannot hide a failed Boolean.
        moves.extend(review_placement(graph, candidate, item, _overlap) for item in chain)
    placement_order = {step.id: index for index, step in enumerate(steps)}
    moves.sort(key=lambda item: placement_order[item.identifier])
    names = {kind: tuple(step.name for step, _ in rigid if step.kind == kind)
             for kind in ('sweep', 'revolve', 'pipe')}
    extruded = tuple(step.name for step, _ in extrusions)
    if witness is not None:
        if witness.step.kind == 'extrude':
            extruded = (witness.step.name,)
        else:
            names[witness.step.kind] = (witness.step.name,)
    return SketchRedefinition(candidate, choice.shift, extruded,
                              transform.rotation, transform.tilt, tuple(fixed),
                              () if review is None else review.link_ids, tuple(resized), tuple(moves), spatial,
                              names['sweep'], names['revolve'], names['pipe'], tuple(step.id for step, _ in rigid),
                              in_plane_shift=transform.in_plane_shift, reprojected_origin_guides=len(moved_guides),
                              local_booleans=tuple(boolean_reviews),
                              verified_extrusion_ids=tuple(verified_extrusions),
                              owned_consumer_bodies=tuple((witness.step.id, index) for index in witness.moving_slots) if witness else (),
                              fixed_live_curves=tuple(fixed_live), fixed_live_points=tuple(fixed_points.values()),
                              fixed_detached_points=tuple(detached_points.values()),
                              fixed_planar_projection_points=tuple(link['id'] for link in original_links
                                  if _stationary_point_kind(link) == 'planar_projection'
                                  and link['id'] in fixed_points.values()),
                              fixed_cylindrical_projection_points=tuple(link['id'] for link in original_links
                                  if _stationary_point_kind(link) == 'cylindrical_projection'
                                  and link['id'] in fixed_points.values()),
                              fixed_conical_projection_points=tuple(link['id'] for link in original_links
                                  if _stationary_point_kind(link) == 'conical_projection'
                                  and link['id'] in fixed_points.values()),
                              fixed_spherical_projection_points=tuple(link['id'] for link in original_links
                                  if _stationary_point_kind(link) == 'spherical_projection'
                                  and link['id'] in fixed_points.values()),
                              fixed_toroidal_projection_points=tuple(link['id'] for link in original_links
                                  if _stationary_point_kind(link) == 'toroidal_projection'
                                  and link['id'] in fixed_points.values()),
                              fixed_bspline_projection_points=tuple(link['id'] for link in original_links
                                  if _stationary_point_kind(link) == 'bspline_projection'
                                  and link['id'] in fixed_points.values()),
                              fixed_bezier_projection_points=tuple(link['id'] for link in original_links
                                  if _stationary_point_kind(link) == 'bezier_projection'
                                  and link['id'] in fixed_points.values()),
                              fixed_numerical_projection_points=tuple(link['id'] for link in original_links
                                  if _stationary_point_kind(link) == 'numerical_projection'
                                  and link['id'] in fixed_points.values()),
                              fixed_pipes=tuple(step.name for step, _, _ in fixed_pipes),
                              fixed_pipe_move_ids=tuple(move.id for _, _, chain in fixed_pipes for move in chain))

@dataclass(frozen=True)
class RedefineSupportChoices:
    datums: tuple
    faces: tuple
    origins: tuple
    surfaces: tuple
    later_datums: tuple
    later_surfaces: tuple


def collect_redefine_support_choices(graph, sketch_id, *, visible_surface_ids=(), protected_ids=(),
                                      component_occurrence=None, allow_reorient=False, allow_coplanar=False):
    """Compute one coherent, read-only set of offered choices, never a saved proof."""
    from UI.model.lost_sketch_support import (has_lost_sketch_support,compatible_lost_sketch_planes,
        compatible_lost_face_planes,compatible_lost_origin_planes)
    if has_lost_sketch_support(graph,sketch_id):
        choices=compatible_lost_sketch_planes(graph,sketch_id,component_occurrence=component_occurrence)
        if component_occurrence is not None:return RedefineSupportChoices(choices,(),(),(),(),())
        return RedefineSupportChoices(choices,compatible_lost_face_planes(graph,sketch_id),
            compatible_lost_origin_planes(graph,sketch_id),(),(),())
    scope = _TrackedChoiceProof(graph, sketch_id)
    initial_state = scope._state(graph)
    token = _TRACKED_CHOICE_PROOF.set(scope)
    options = dict(allow_reorient=allow_reorient, allow_coplanar=allow_coplanar)
    component = component_occurrence is not None
    try:
        datums = compatible_redefine_planes(graph, sketch_id, component_occurrence=component_occurrence, **options)
        faces = () if component else compatible_redefine_face_supports(graph, sketch_id, **options)
        origins = () if component else compatible_redefine_origin_supports(graph, sketch_id, **options)
        surfaces = () if component else compatible_redefine_surface_supports(
            graph, sketch_id, visible_ids=visible_surface_ids, **options)
        later_datums = compatible_redefine_later_datums(graph, sketch_id, protected_ids=protected_ids,
                                                        component_occurrence=component_occurrence, **options)
        later_surfaces = () if component else compatible_redefine_later_surfaces(
            graph, sketch_id, visible_ids=visible_surface_ids, protected_ids=protected_ids, **options)
        if not all(left is right for left,right in zip(initial_state,scope._state(graph),strict=True)):
            raise ValueError('The model changed while reviewing sketch supports.')
        return RedefineSupportChoices(datums, faces, origins, surfaces, later_datums, later_surfaces)
    finally:
        _TRACKED_CHOICE_PROOF.reset(token)
