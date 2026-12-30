"""Associative exact surface bodies, separate from B-rep solids."""

from dataclasses import dataclass
import math
import json

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse, BRepAlgoAPI_Section
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_MakeFace, BRepBuilderAPI_Sewing
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeFilling, BRepOffsetAPI_ThruSections
from OCP.Geom import Geom_BezierSurface
from OCP.GeomAbs import GeomAbs_C0
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TopAbs import TopAbs_COMPOUND, TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL, TopAbs_VERTEX
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Iterator

from UI.model.document_mesh_faceted_surface import FACETED_SURFACE_KIND
from UI.model.axial_surface_range import AXIAL_SURFACE_RANGE_KIND
from UI.model.axial_surface_offset import AXIAL_SURFACE_OFFSET_KIND
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.planar_prism_metrics import planar_prism_matches
from UI.model.polygonal_spline_range import POLYGON_SPLINE_SIDE_KIND
from UI.model.split_projected_spline import SPLIT_PROJECTED_SPLINE_INNER, SPLIT_PROJECTED_SPLINE_KIND
from UI.model.bezier_polygon_continuation import BEZIER_POLYGON_CONTINUE_KIND
from UI.model.trim_polynomial_spline_concave import CONCAVE_SPLINE_TRIM_KIND
from UI.model.trim_polynomial_spline_conic import CONIC_SPLINE_TRIM_KIND
from UI.model.trim_polynomial_spline_polygon import TRIM_POLYNOMIAL_POLYGON_KIND
from UI.model.polygonal_spline_offset import POLYGON_SPLINE_OFFSET_KIND
from UI.model.planar_spline_patch import (
    PATCH_SPLINE_EDGES, PLANAR_SPLINE_BOUNDARY, certify_planar_spline_boundary, planar_spline_boundary_plane,
)
from UI.model.body_visibility import resolve_solid_body_reference

from UI.model.form_plane import FORM_PLANE_KIND
from UI.model.form_plane_mosaic import FORM_MOSAIC_KIND
from UI.model.form_t_junction import FORM_T_JUNCTION_KIND
from UI.model.form_bridge_output import FORM_BRIDGE_OUTPUT_KIND
from UI.model.form_bridge_chain import FORM_BRIDGE_CHAIN_KIND
from UI.model.form_chain_surface import FORM_CHAIN_SHELL_KIND, FORM_CHAIN_SURFACE_KIND
from UI.model.form_bridge_quilt import FORM_BRIDGE_QUILT_KIND
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.form_bridge import FORM_BRIDGE_KIND
from UI.model.bezier_surface import BEZIER_SURFACE_KIND
from UI.model.rail_patch import RAIL_PATCH_KIND
from UI.model.ruled_surface_loft import RULED_LOFT_KIND


from UI.model.surface_body_mirror import SURFACE_MIRROR_KIND
from UI.model.trim_extrusion_round_slot import TRIM_EXTRUSION_ROUND_SLOT_KIND
from UI.model.parametric_surface_extension import EXTEND_PARAMETRIC_SURFACE_KIND, TRIM_PARAMETRIC_SURFACE_KIND
from UI.model.surface_body_pattern import SURFACE_PATTERN_KIND
from UI.model.freeform_surface_offset import FREEFORM_OFFSET_KIND


SURFACE_KIND = 'offset_surface'
CYLINDER_OFFSET_KIND = 'offset_cylindrical_surface'
CONE_OFFSET_KIND = 'offset_conical_surface'
SPHERE_OFFSET_KIND = 'offset_spherical_surface'
TORUS_OFFSET_KIND = 'offset_toroidal_surface'
TORUS_EXTEND_KIND = 'extend_toroidal_surface'
TORUS_SECTOR_KIND = 'extract_toroidal_sector'
CYLINDER_EXTEND_KIND = 'extend_cylindrical_surface'
CONE_EXTEND_KIND = 'extend_conical_surface'
SPHERE_EXTEND_KIND = 'extend_spherical_surface'
UNTRIM_KIND = 'untrim_surface'
RESTORE_OUTER_TRIM_KIND = 'restore_outer_trim_surface'
TRIM_SURFACE_KIND = 'trim_planar_surface'
SOLID_TRIM_SURFACE_KIND = 'trim_surface_with_solid'
SPLIT_TRIM_SURFACE_KIND = 'trim_split_rectangular_surface'
EXTEND_SURFACE_KIND = 'extend_planar_surface'
EXTEND_HINGED_SURFACE_KIND = 'extend_hinged_surface'
EXTEND_OPPOSITE_SURFACE_KIND = 'extend_opposite_planar_surface'
PLANAR_STITCH_KIND = 'stitch_planar_surfaces'
OPEN_SHELL_STITCH_KIND = 'stitch_open_shell'
TOLERANT_OPEN_SHELL_KIND = 'stitch_open_shell_with_tolerance'
UNSTITCH_SURFACE_KIND = 'unstitch_surface_face'
EXTRACT_SOLID_FACE_KIND = 'extract_solid_face'
EXTRACT_GENERATED_SPAN_KIND = 'extract_generated_surface_span'
PATCH_KIND = 'patch_surface'
POINT_PATCH_KIND = 'patch_interior_point'
TWO_POINT_PATCH_KIND = 'patch_two_interior_points'
BOUNDARY_PATCH_KIND = 'patch_boundary_surface'
EXTRUDE_SURFACE_KIND = 'extrude_surface'
SPLINE_SURFACE_EXTRUDE = 'native_spline_extrusion'
SPLINE_SURFACE_EXTRUDE_ARCHIVE = 460
REVOLVE_SURFACE_KIND = 'revolve_surface'
SWEEP_SURFACE_KIND = 'sweep_surface'
SWEEP_ARC_SURFACE_KIND = 'sweep_arc_surface'
SURFACE_PATH_FRACTION = 'path_fraction'
LOFT_SURFACE_KIND = 'loft_surface'
SURFACE_KINDS = frozenset((TRIM_EXTRUSION_ROUND_SLOT_KIND, FACETED_SURFACE_KIND, SPLIT_PROJECTED_SPLINE_KIND, SPLIT_PROJECTED_SPLINE_INNER, CONCAVE_SPLINE_TRIM_KIND, CONIC_SPLINE_TRIM_KIND, TRIM_POLYNOMIAL_POLYGON_KIND,BEZIER_POLYGON_CONTINUE_KIND, POLYGON_SPLINE_SIDE_KIND, POLYGON_SPLINE_OFFSET_KIND, AXIAL_SURFACE_OFFSET_KIND, AXIAL_SURFACE_RANGE_KIND, SURFACE_KIND, FREEFORM_OFFSET_KIND, TORUS_OFFSET_KIND, TORUS_EXTEND_KIND, TORUS_SECTOR_KIND, CYLINDER_OFFSET_KIND, CONE_OFFSET_KIND, SPHERE_OFFSET_KIND, CYLINDER_EXTEND_KIND, CONE_EXTEND_KIND, SPHERE_EXTEND_KIND, UNTRIM_KIND, RESTORE_OUTER_TRIM_KIND, TRIM_SURFACE_KIND, SOLID_TRIM_SURFACE_KIND, SPLIT_TRIM_SURFACE_KIND, EXTEND_SURFACE_KIND, EXTEND_OPPOSITE_SURFACE_KIND, EXTEND_HINGED_SURFACE_KIND,
                          EXTEND_PARAMETRIC_SURFACE_KIND, TRIM_PARAMETRIC_SURFACE_KIND,
                          PLANAR_STITCH_KIND, OPEN_SHELL_STITCH_KIND, TOLERANT_OPEN_SHELL_KIND, UNSTITCH_SURFACE_KIND, EXTRACT_SOLID_FACE_KIND, EXTRACT_GENERATED_SPAN_KIND, PATCH_KIND, POINT_PATCH_KIND, TWO_POINT_PATCH_KIND,
                          BOUNDARY_PATCH_KIND, EXTRUDE_SURFACE_KIND, REVOLVE_SURFACE_KIND,
                          SWEEP_SURFACE_KIND, SWEEP_ARC_SURFACE_KIND, LOFT_SURFACE_KIND, RULED_LOFT_KIND, FORM_PLANE_KIND, FORM_MOSAIC_KIND, FORM_T_JUNCTION_KIND, FORM_PLANE_OUTPUT_KIND, FORM_BRIDGE_KIND, FORM_BRIDGE_OUTPUT_KIND, FORM_BRIDGE_QUILT_KIND, FORM_BRIDGE_CHAIN_KIND, FORM_CHAIN_SURFACE_KIND, FORM_CHAIN_SHELL_KIND, BEZIER_SURFACE_KIND, RAIL_PATCH_KIND, SURFACE_PATTERN_KIND, SURFACE_MIRROR_KIND))
THICKEN_KIND = 'thicken_surface'
ROUND_THICKEN_KIND = 'thicken_round_surface'
TORUS_THICKEN_KIND = 'thicken_toroidal_surface'
_MAX_OFFSET_MM = 1.e8


@dataclass(frozen=True)
class SurfaceBody:
    """A trimmed OCC face, intentionally not a solid result."""
    face: cad.Face
    operation: str = SURFACE_KIND


@dataclass(frozen=True)
class ProjectedSplineSplitBody(SurfaceBody):
    inside: cad.Face = None
    regions: tuple = ()


@dataclass(frozen=True)
class PolygonalSplineEditBody(SurfaceBody):
    """Exact edited face plus the reviewable added or removed strip."""
    strip: cad.Shape = None


@dataclass(frozen=True)
class TwoPointPatchBody(SurfaceBody):
    """Fitted B-spline with measured, independently verified point residuals."""
    point_errors_mm: tuple = ()
    kernel_g0_error_mm: float = 0.


@dataclass(frozen=True)
class SewnSurfaceBody:
    """A single exact manifold open shell, not a planar face or a solid."""
    shell: cad.Shell
    free_edges: tuple
    source_faces: tuple
    source_ids: tuple = ()
    operation: str = OPEN_SHELL_STITCH_KIND
    seam_gap_mm: float | None = None
    geometric_bound_mm: float | None = None
    kernel_tolerance_mm: float | None = None
    region_face_ids: tuple = ()
    axial_polygon: object | None = None


def planar_offset(face, distance):
    if (not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.PLANE
            or not face.is_valid or face.area <= 0.):
        raise ValueError('Choose an unambiguous planar face.')
    if type(distance) not in (float, int) or not math.isfinite(distance) or abs(distance) > _MAX_OFFSET_MM:
        raise ValueError('The surface offset must be a finite distance within 100,000,000 mm.')
    # A planar offset is an exact translation of the complete face, including
    # all outer and inner wires. Never rebuild its boundary from triangulation.
    delta = face.normal_at() * distance
    return SurfaceBody(face.moved(cad.Pos(*tuple(delta))))


def resolve_closed_planar_profile(sketch, key):
    """Retrieve the one saved closed region with this stable boundary identity."""
    if not isinstance(key, str) or not key:
        raise ValueError('Choose an unambiguous saved closed profile.')
    profiles = getattr(sketch, 'profiles', ())
    keys = getattr(sketch, 'profile_keys', ())
    matches = [index for index, candidate in enumerate(keys) if candidate == key]
    if len(matches) != 1 or matches[0] >= len(profiles):
        # A removed or split boundary is not permission to patch the profile
        # at the old numeric row or to guess from approximate geometry.
        raise ValueError('The source profile is missing or ambiguous after rebuild.')
    face = profiles[matches[0]]
    if (not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.PLANE or not face.is_valid
            or not math.isfinite(face.area) or face.area <= 0. or not face.outer_wire().is_closed
            or any(not wire.is_closed for wire in face.inner_wires())):
        raise ValueError('Choose a valid closed planar profile.')
    return face


def patch_planar_profile(sketch, selection):
    if set(selection) != {'profile_key'}:
        raise ValueError('Patch Surface needs an unambiguous saved closed profile.')
    face = resolve_closed_planar_profile(sketch, selection['profile_key'])
    # Copy topology and exact curves, not tessellation, so both surfaces
    # have independent handles and the source's inner trims are untouched.
    copied = BRepBuilderAPI_Copy(face.wrapped, True, False)
    if not copied.IsDone():
        raise ValueError('Could not copy the exact planar profile.')
    result = cad.Face(TopoDS.Face_s(copied.Shape()))
    if (not result.is_valid or len(result.inner_wires()) != len(face.inner_wires())
            or not math.isclose(result.area, face.area, rel_tol=1.e-9, abs_tol=1.e-9)
            or result.normal_at().dot(face.normal_at()) < 1. - 1.e-9):
        raise ValueError('Patch could not preserve the exact source profile.')
    return SurfaceBody(result, PATCH_KIND)


def resolve_surface_segment(sketch, key):
    """Retrieve a supported curve by stable provenance, never by shape ordinal."""
    from UI.model.sketch_projection_curves import sketch_curve_name

    if not isinstance(key, str) or not key:
        raise ValueError('Select one named sketch segment.')
    matches = [edge for name, edge in getattr(sketch, 'projectable_curves', ()) if name == key]
    if len(matches) != 1:
        raise ValueError('The source sketch segment is missing or ambiguous after rebuild.')
    edge, = matches
    eligible = any(
        sketch_curve_name(entity, token) == key
        for entity, tool in zip(sketch.entities, sketch.tools)
        if entity['type'] in ('line', 'arc') and not getattr(tool, 'is_construction', False)
        for token in (range(len(entity['points']) - 1) if entity['type'] == 'line' else (0,)))
    if (not eligible or edge.geom_type not in (cad.GeomType.LINE, cad.GeomType.CIRCLE)
            or not edge.is_valid or edge.is_closed or edge.length <= 1.e-7):
        raise ValueError('Select one open non-construction line segment or circular arc.')
    return edge


def _resolve_surface_extrusion_spline(sketch, key):
    from UI.model.parallel_sweep_native import _spans, certify_monotone_projection
    from UI.model.sketch_projection_curves import sketch_curve_name

    error = 'Select one open non-construction fit spline or control spline from a saved planar sketch.'
    if not isinstance(key,str):
        raise ValueError(error)
    try:
        descriptor=json.loads(key)
    except (ValueError,TypeError) as exc:
        raise ValueError(error) from exc
    kinds=('nurbs','fit_spline','control_spline')
    if (not isinstance(descriptor,list) or len(descriptor)!=3 or descriptor[0] not in kinds
            or type(descriptor[-1]) is not int or not 0 <= descriptor[-1] <= 255):
        raise ValueError(error)
    eligible = [entity for entity,tool in zip(getattr(sketch,'entities',()),getattr(sketch,'tools',()))
                if entity['type'] in kinds and not getattr(tool,'is_construction',False)
                and sketch_curve_name(entity,descriptor[-1]) == key]
    matches = [edge for name,edge in getattr(sketch,'projectable_curves',()) if name == key]
    if len(eligible)!=1 or len(matches)!=1:
        raise ValueError('The source spline segment is missing or ambiguous after rebuild.')
    edge, = matches
    if (not edge.is_valid or edge.is_closed or edge.length<=1.e-7
            or edge.geom_type not in (cad.GeomType.BEZIER,cad.GeomType.BSPLINE)):
        raise ValueError(error)
    spans = _spans((edge,))
    if len(spans)>16:
        raise ValueError('The source spline exceeds the native extrusion span budget.')
    first, last = spans[0].poles[0], spans[-1].poles[-1]
    normal = sketch.plane.z_dir
    if (last-first).length<=1.e-7 or any(
            abs((pole-first).dot(normal))>1.e-7 for span in spans for pole in span.poles):
        raise ValueError('The source spline is not an open planar extrusion generator.')
    try:
        certify_monotone_projection(spans,first,(last-first).normalized())
    except ValueError as exc:
        raise ValueError('The spline must advance without folding along its extrusion generator chord.') from exc
    return edge


def resolve_surface_extrusion_segment(sketch,key):
    try:
        marker = json.loads(key)[0]
    except (ValueError,TypeError,KeyError,IndexError):
        marker = None
    if marker in ('nurbs','fit_spline','control_spline'):
        return _resolve_surface_extrusion_spline(sketch,key), True
    return resolve_surface_segment(sketch,key),False


def spline_surface_extrude_used(selection):
    from UI.model.surface_extrude_extent import surface_extrude_distance_key, without_surface_extrude_extent

    distance_keys = surface_extrude_distance_key(selection)
    selection = without_surface_extrude_extent(selection)
    if SPLINE_SURFACE_EXTRUDE not in selection:
        return False
    if (selection[SPLINE_SURFACE_EXTRUDE] is not True
            or set(selection) != {'segment_key', SPLINE_SURFACE_EXTRUDE} | distance_keys):
        raise ValueError('Invalid spline Surface Extrude archive settings.')
    return True


def extrude_sketch_segment(sketch, selection, number, *, target=None):
    """Sweep exact named curves from a saved planar sketch."""
    from UI.model.surface_extrude_chain import SURFACE_EXTRUDE_CHAIN, extrude_reviewed_chain
    from UI.model.surface_extrude_extent import (
        surface_extrude_distance_key, surface_extrude_span, without_surface_extrude_extent,
    )

    if SURFACE_EXTRUDE_CHAIN in selection:
        return extrude_reviewed_chain(sketch, selection, number, target=target)
    spline = spline_surface_extrude_used(selection)
    if not spline and set(without_surface_extrude_extent(selection)) != {'segment_key'} | surface_extrude_distance_key(selection):
        raise ValueError('Surface Extrude needs one named sketch segment and a distance.')
    resolve = _resolve_surface_extrusion_spline if spline else resolve_surface_segment
    edge = resolve(sketch,selection['segment_key'])
    from UI.model.surface_extrude_extent import get_surface_extrude_target
    from UI.model.surface_extrude_target import EXTRUDE_ANGLED_KINDS, angled_surface_faces

    reference = get_surface_extrude_target(selection)
    if reference is not None and reference['kind'] in EXTRUDE_ANGLED_KINDS:
        faces, _ = angled_surface_faces(sketch, (edge,), reference, target)
        return SurfaceBody(faces[0], EXTRUDE_SURFACE_KIND)
    normal = sketch.plane.z_dir
    start, distance = surface_extrude_span(selection, number, sketch=sketch, edges=(edge,), target=target)
    if start:
        edge = edge.moved(cad.Location(normal * start))
    return SurfaceBody(_extrude_native_segment(edge, normal, distance, spline), EXTRUDE_SURFACE_KIND)


def _extrude_native_segment(edge,normal,distance,spline):
    # A copy keeps source topology/pcurves independent from the resulting face.
    copied = BRepBuilderAPI_Copy(edge.wrapped, True, False)
    if not copied.IsDone():
        raise ValueError('Could not copy the exact sketch segment.')
    face = cad.Face.extrude(cad.Edge(TopoDS.Edge_s(copied.Shape())), normal * distance)
    expected = (cad.GeomType.EXTRUSION if spline else cad.GeomType.PLANE
                if edge.geom_type == cad.GeomType.LINE else cad.GeomType.CYLINDER)
    if spline:
        from UI.model.split_face_review import native_face_area
        from UI.model.native_spline_integrals import native_spline_moments

        # OCCT's fixed and adaptive area integrators can disagree for
        # rational surfaces. The exact generator moments give the expected
        # area; require at least one independent surface quadrature to agree.
        areas, length = (face.area,native_face_area(face)), native_spline_moments(edge)[0]
    else:
        areas, length = (face.area,), edge.length
    if (face.geom_type != expected or not face.is_valid or face.inner_wires()
            or not any(math.isclose(area,length*abs(distance),rel_tol=2.e-6 if spline else 1.e-8,abs_tol=1.e-9)
                       for area in areas)):
        raise ValueError('Could not build one exact extruded surface from the segment.')
    return face


def surface_revolution_axis_id(selection):
    from UI.model.surface_revolution import REVOLUTION_MODE, REVOLUTION_MODES, SPLINE_SURFACE_REVOLVE
    from UI.model.surface_revolution import spline_surface_revolve_used

    spline_surface_revolve_used(selection)
    axis = selection.get('axis_selection')
    required = {'segment_key', 'axis_selection', 'angle'}
    if (not required <= set(selection) <= required | {REVOLUTION_MODE, SPLINE_SURFACE_REVOLVE}
            or REVOLUTION_MODE in selection and selection[REVOLUTION_MODE] not in REVOLUTION_MODES
            or not isinstance(axis, dict) or set(axis) != {'kind', 'feature_id'}
            or axis['kind'] != 'datum_axis' or not isinstance(axis['feature_id'], str)
            or not axis['feature_id']):
        raise ValueError('Surface Revolve requires one referenced construction axis.')
    return axis['feature_id']


def surface_revolution_segment(sketch, key, axis, *, extended=False, spline=False):
    from UI.model.surface_revolution import arc_meridian_mean_radius, spline_meridian_mean_radius

    if not isinstance(axis, cad.Axis):
        raise ValueError('Surface Revolve requires one referenced construction axis.')
    if spline:
        edge = _resolve_surface_extrusion_spline(sketch,key)
        return edge,spline_meridian_mean_radius(edge,sketch.plane,axis)
    edge = resolve_surface_segment(sketch, key)
    if extended and edge.geom_type == cad.GeomType.CIRCLE:
        return edge, arc_meridian_mean_radius(edge, sketch.plane, axis)
    if edge.geom_type != cad.GeomType.LINE:
        raise ValueError('Surface Revolve currently requires one open straight sketch segment.')
    origin, direction = axis.position, axis.direction
    first, last = (edge.position_at(i) - origin for i in (0, 1))
    a, b = (point - direction * point.dot(direction) for point in (first, last))
    ra, rb = a.length, b.length
    if (min(ra, rb) <= 1.e-7 or a.dot(b) <= 0.
            or a.cross(b).length > max(1.e-7 * max(ra, rb), 1.e-10 * ra * rb)):
        raise ValueError('The straight segment must lie in a plane with the axis and stay on one side without touching it.')
    return edge, (ra + rb) / 2.


def revolve_sketch_segment(sketch, axis, selection, number):
    from UI.model.surface_revolution import REVOLUTION_MODE, spline_surface_revolve_used

    mode = selection.get(REVOLUTION_MODE)
    spline = spline_surface_revolve_used(selection)
    edge, mean_radius = surface_revolution_segment(sketch, selection['segment_key'], axis,
                                                    extended=mode is not None,spline=spline)
    if mode == 'arc' and edge.geom_type != cad.GeomType.CIRCLE:
        raise ValueError('The saved curved Surface Revolve profile is no longer an arc.')
    angle = number(selection['angle'])
    if mode == 'full':
        if angle != 360.:
            raise ValueError('Full Surface Revolve requires exactly 360°.')
    elif not math.isfinite(angle) or not 1.e-5 <= abs(angle) <= 360. - 1.e-5:
        raise ValueError('Surface Revolve needs a non-zero signed angle smaller than 360°.')
    copied = BRepBuilderAPI_Copy(edge.wrapped, True, False)
    if not copied.IsDone():
        raise ValueError('Could not copy the exact sketch segment.')
    direction = cad.Axis(axis.position, -axis.direction) if angle < 0. else axis
    face = cad.Face.revolve(cad.Edge(TopoDS.Edge_s(copied.Shape())), abs(angle), direction)
    if spline:
        from OCP.BRep import BRep_Tool
        from UI.model.split_face_review import native_face_area

        kinds=(cad.GeomType.REVOLUTION,)
        areas=(face.area,native_face_area(face))
        seams=sum(BRep_Tool.IsClosed_s(e.wrapped,face.wrapped) for e in face.edges())
        if seams != (1 if mode=='full' else 0):
            raise ValueError('The revolved spline does not retain the expected native seam.')
    else:
        kinds = ((cad.GeomType.SPHERE, cad.GeomType.TORUS, cad.GeomType.REVOLUTION)
                 if edge.geom_type == cad.GeomType.CIRCLE else (cad.GeomType.PLANE, cad.GeomType.CYLINDER, cad.GeomType.CONE))
        areas=(face.area,)
    expected_area=math.radians(abs(angle))*edge.length*mean_radius
    if (face.geom_type not in kinds or not face.is_valid or face.inner_wires()
            or not any(math.isclose(area,expected_area,rel_tol=2.e-6 if spline else 1.e-8,abs_tol=1.e-9)
                       for area in areas)):
        raise ValueError('Could not build one exact revolved surface from the segment.')
    return SurfaceBody(face, REVOLVE_SURFACE_KIND)


def surface_sweep_path(selection, *, arc=False):
    path = selection.get('path')
    fields = {'segment_key', 'path'}
    if SURFACE_PATH_FRACTION in selection:
        fields.add(SURFACE_PATH_FRACTION)
    if arc and selection.get('meridian_section') is True:
        fields.add('meridian_section')
    if (set(selection) != fields or not isinstance(path, list) or len(path) != 1
            or not isinstance(path[0], list) or len(path[0]) != 2
            or any(not isinstance(item, str) or not item for item in path[0])):
        raise ValueError('Surface Sweep needs one straight path from another saved planar sketch.')
    return tuple(path[0])


def surface_path_fraction(selection, number):
    value = selection.get(SURFACE_PATH_FRACTION, 1.)
    if type(value) is bool:
        raise ValueError('Surface Sweep distance must be a fraction greater than zero and at most one.')
    amount = number(value)
    if type(amount) not in (int, float) or not math.isfinite(amount) or not 1.e-6 <= amount <= 1.:
        raise ValueError('Surface Sweep distance must be a fraction greater than zero and at most one.')
    return float(amount)


def sweep_sketch_segment(sketch, guide, selection, number=float):
    """Translate a profile along the real bounded guide, with no twist or repositioning."""
    _guide_id, guide_key = surface_sweep_path(selection)
    edge = resolve_surface_segment(sketch, selection['segment_key'])
    path = resolve_surface_segment(guide, guide_key)
    if path.geom_type != cad.GeomType.LINE or path.length > _MAX_OFFSET_MM:
        raise ValueError('Surface Sweep needs one bounded straight path.')
    ends = tuple(edge.position_at(i) for i in (0, 1))
    points = tuple(path.position_at(i) for i in (0, 1))
    touching = [i for i, point in enumerate(points) for end in ends if (point - end).length <= 1.e-7]
    if len(touching) != 1:
        raise ValueError('Exactly one path endpoint must coincide with an endpoint of the open profile.')
    start, = touching
    translation = (points[1 - start] - points[start]) * surface_path_fraction(selection, number)
    if edge.geom_type == cad.GeomType.LINE:
        area = (ends[1] - ends[0]).cross(translation).length
        expected = cad.GeomType.PLANE
    else:
        if translation.normalized().cross(sketch.plane.z_dir).length > 1.e-9:
            raise ValueError('For a circular arc profile, the straight path must be normal to the sketch.')
        area = edge.length * translation.length
        expected = cad.GeomType.CYLINDER
    if not math.isfinite(area) or area <= 1.e-9:
        raise ValueError('The path does not sweep an open profile into a nondegenerate face.')
    copied = BRepBuilderAPI_Copy(edge.wrapped, True, False)
    if not copied.IsDone():
        raise ValueError('Could not copy the exact sketch segment.')
    face = cad.Face.extrude(cad.Edge(TopoDS.Edge_s(copied.Shape())), translation)
    if (face.geom_type != expected or not face.is_valid or face.inner_wires() or len(face.edges()) != 4
            or not math.isclose(face.area, area, rel_tol=1.e-8, abs_tol=1.e-9)):
        raise ValueError('Could not build one exact swept surface along the straight path.')
    return SurfaceBody(face, SWEEP_SURFACE_KIND)


def surface_loft_section(selection):
    second = selection.get('sections')
    if (set(selection) != {'segment_key', 'sections', 'reverse_second'}
            or type(selection['reverse_second']) is not bool or not isinstance(second, list)
            or len(second) != 1 or not isinstance(second[0], dict)
            or set(second[0]) != {'sketch_id', 'segment_key'}
            or any(not isinstance(item, str) or not item for item in second[0].values())):
        raise ValueError('Surface Loft needs one named straight section from each of two saved sketches.')
    return second[0]['sketch_id'], second[0]['segment_key']


def _surface_loft_edges(sketch, key, second, second_key):
    a, b = resolve_surface_segment(sketch, key), resolve_surface_segment(second, second_key)
    if any(edge.geom_type != cad.GeomType.LINE for edge in (a, b)):
        raise ValueError('Surface Loft currently requires two open straight segments.')
    normal = sketch.plane.z_dir
    separation = abs((b.center() - a.center()).dot(normal))
    if (normal.cross(second.plane.z_dir).length > 1.e-10
            or not 1.e-6 <= separation <= _MAX_OFFSET_MM):
        raise ValueError('Surface Loft currently needs two distinct parallel sketch planes.')
    dot = (a.position_at(1) - a.position_at(0)).normalized().dot(
        (b.position_at(1) - b.position_at(0)).normalized())
    if abs(dot) <= 1.e-3:
        raise ValueError('The section endpoints are ambiguously paired. Avoid perpendicular sections.')
    return a, b, dot < 0.


def surface_loft_orientation(sketch, key, second, second_key):
    return _surface_loft_edges(sketch, key, second, second_key)[2]


def loft_sketch_segments(sketch, second, selection):
    _second_id, second_key = surface_loft_section(selection)
    a, b, reverse = _surface_loft_edges(sketch, selection['segment_key'], second, second_key)
    if reverse != selection['reverse_second']:
        raise ValueError('The stored Loft endpoint correspondence no longer avoids a twist. Reselect a section.')
    if reverse:
        b = b.reversed()
    builder = BRepOffsetAPI_ThruSections(False, True, 1.e-8)
    # A ruled surface on distinct parallel planes is injective when its
    # corresponding section directions share a positive dot product.
    # OCC must not pick a different correspondence or close either wire.
    builder.CheckCompatibility(False)
    builder.SetMutableInput(False)
    for edge in (a, b):
        copied = BRepBuilderAPI_Copy(edge.wrapped, True, False)
        if not copied.IsDone():
            raise ValueError('Could not copy the exact Loft section.')
        builder.AddWire(cad.Wire([cad.Edge(TopoDS.Edge_s(copied.Shape()))]).wrapped)
    builder.Build()
    if not builder.IsDone():
        raise ValueError('Could not build an exact open ruled Loft surface.')
    shape = builder.Shape()
    if shape.ShapeType() == TopAbs_FACE:
        face = cad.Face(TopoDS.Face_s(shape))
    elif shape.ShapeType() == TopAbs_SHELL and len(faces := cad.Shell(TopoDS.Shell_s(shape)).faces()) == 1:
        face = faces[0]
    else:
        raise ValueError('Surface Loft did not return one open face.')
    if (not face.is_valid or face.inner_wires() or not math.isfinite(face.area) or face.area <= 1.e-9
            or len(face.edges()) != 4):
        raise ValueError('Surface Loft did not return one valid ruled face.')
    a0, a1, b0, b1 = (edge.position_at(i) for edge in (a, b) for i in (0, 1))
    # OCC may represent a planar trapezoid as a B-spline. Canonicalize
    # that exact straight boundary to a plane for Offset/Thicken.
    if (face.geom_type != cad.GeomType.PLANE
            and (a1 - a0).normalized().cross((b1 - b0).normalized()).length <= 1.e-12):
        canonical = cad.Face(cad.Wire.make_polygon([a0, a1, b1, b0], close=True))
        if (canonical.geom_type != cad.GeomType.PLANE or not canonical.is_valid
                or not math.isclose(canonical.area, face.area, rel_tol=1.e-8, abs_tol=1.e-9)):
            raise ValueError('Could not preserve the exact planar Loft boundary.')
        if canonical.normal_at().dot(face.normal_at()) < 0.:
            canonical = cad.Face(TopoDS.Face_s(canonical.wrapped.Reversed()))
        face = canonical
    ends = [(edge.position_at(0), edge.position_at(1)) for edge in face.edges()]
    boundary = [(a0, b0), (a1, b1)]
    boundary.extend((edge.position_at(0), edge.position_at(1)) for edge in (a, b))
    tolerance = 1.e-6
    for first, last in boundary:
        if not any(((first - u).length <= tolerance and (last - v).length <= tolerance)
                   or ((first - v).length <= tolerance and (last - u).length <= tolerance) for u, v in ends):
            raise ValueError('The kernel changed the Loft endpoint correspondence.')
    return SurfaceBody(face, LOFT_SURFACE_KIND)


_MAX_BOUNDARY_EDGES = 64
ANALYTIC_PATCH_BOUNDARY = 'analytic_planar_boundary'
SPATIAL_PATCH_BOUNDARY = 'bilinear_spatial_boundary'
PATCH_CONIC_EDGES = frozenset((cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE))


def _ordered_patch_boundary(edges, *, curved=False, polynomial=False, spline=False):
    minimum = 1 if curved else 3
    kinds = ({cad.GeomType.LINE,cad.GeomType.BEZIER,cad.GeomType.BSPLINE} if polynomial else
             PATCH_CONIC_EDGES | {cad.GeomType.LINE} if curved else {cad.GeomType.LINE})
    if spline:
        kinds = kinds | PATCH_SPLINE_EDGES
    if not minimum <= len(edges) <= _MAX_BOUNDARY_EDGES or any(
            not isinstance(edge, cad.Edge) or edge.geom_type not in kinds or not edge.is_valid
            or not math.isfinite(edge.length) or edge.length <= 1.e-7 for edge in edges):
        raise ValueError('Select one closed planar loop with native spline edges.' if spline else
                         'Select straight or polynomial solid edges for one closed Spatial Patch boundary.' if polynomial else
                         'Select straight, circular or elliptical solid edges for one closed planar Patch boundary.'
                         if curved else 'Select 3–64 straight solid edges for one closed planar Patch boundary.')
    if (curved and len(edges) == 1 and edges[0].is_closed
            and edges[0].geom_type in (PATCH_CONIC_EDGES | (PATCH_SPLINE_EDGES if spline else set()))):
        return list(edges)
    if any(edge.is_closed for edge in edges):
        raise ValueError('The Patch boundary must be one connected loop, not multiple loops.')
    vertices, adjacent, pairs = [], [], []

    def vertex_index(vertex):
        for i, prior in enumerate(vertices):
            if prior.is_same(vertex):
                return i
        vertices.append(vertex)
        adjacent.append([])
        return len(vertices) - 1

    for edge in edges:
        ends = list(edge.vertices())
        if len(ends) != 2:
            raise ValueError('Each Patch boundary edge must have two distinct topological endpoints.')
        if (ends[1].center() - edge.position_at(0)).length < (ends[0].center() - edge.position_at(0)).length:
            ends.reverse()
        a, b = (vertex_index(vertex) for vertex in ends)
        index = len(pairs)
        pairs.append((a, b))
        adjacent[a].append(index)
        adjacent[b].append(index)
    if any(len(incident) != 2 for incident in adjacent):
        raise ValueError('The Patch boundary has an open end or branch; select a single closed loop.')
    ordered = []
    previous, origin, current = -1, pairs[0][0], pairs[0][0]
    for _ in edges:
        choice = next(index for index in adjacent[current] if index != previous)
        a, b = pairs[choice]
        ordered.append(edges[choice] if current == a else edges[choice].reversed())
        current, previous = (b if current == a else a), choice
        if current == origin:
            break
    if current != origin or len(ordered) != len(edges):
        raise ValueError('The Patch boundary must be one connected loop, not multiple loops.')
    return ordered


def _patch_display_normal(normal, body_location):
    # Choose the sign in the owning solid's local frame, not from click order.
    local = normal
    if body_location is not None:
        inverse = body_location.inverse()
        local = (cad.Vertex(*normal).moved(inverse).center()
                 - cad.Vertex(0., 0., 0.).moved(inverse).center())
    components = tuple(local)
    dominant = max(range(3), key=lambda i: (round(abs(components[i]), 9), -i))
    return -normal if components[dominant] < 0. else normal


def _patch_kept_exact_edges(ordered, result):
    if len(ordered) != len(result):
        return False

    def same(source, target):
        if (target.geom_type != source.geom_type or target.is_closed != source.is_closed
                or not math.isclose(target.length, source.length, rel_tol=1.e-10, abs_tol=1.e-7)):
            return False
        return all(target.distance_to(cad.Vertex(*source.position_at(t))) <= 1.e-7
                   for t in (0., .14, .33, .57, .81, 1.))

    matches = [{i for i, target in enumerate(result) if same(source, target)} for source in ordered]
    return all(len(group) == 1 for group in matches) and len(set.union(*matches)) == len(ordered)


def patch_boundary_edges(edges, *, body_location=None, curved=False, spline=False):
    """Close one existing topological loop; never infer a missing connector."""
    curved = curved or spline
    ordered = _ordered_patch_boundary(edges, curved=curved, spline=spline)
    normal = None
    if not curved:
        points = [edge.position_at(0) for edge in ordered]
        origin = points[0]
        direction = (points[1] - origin).normalized()
        normals = [direction.cross(point - origin) for point in points[2:]]
        maximum = max(normals, key=lambda normal: normal.length)
        if maximum.length <= 1.e-7:
            raise ValueError('The Patch boundary is degenerate.')
        normal = maximum.normalized()
        if any(abs((point - origin).dot(normal)) > 1.e-7 for point in points[1:]):
            raise ValueError('The selected Patch boundary edges must be coplanar.')
    copies = []
    for edge in ordered:
        copied = BRepBuilderAPI_Copy(edge.wrapped, True, False)
        if not copied.IsDone():
            raise ValueError('Could not copy an exact Patch boundary edge.')
        copies.append(cad.Edge(TopoDS.Edge_s(copied.Shape())))
    wire = cad.Wire(copies)
    if not wire.is_closed or len(wire.edges()) != len(edges):
        raise ValueError('The Patch boundary could not be joined into exactly one closed wire.')
    maker = (BRepBuilderAPI_MakeFace(planar_spline_boundary_plane(ordered), wire.wrapped, True)
             if spline else BRepBuilderAPI_MakeFace(wire.wrapped, True))
    if not maker.IsDone():
        raise ValueError('Could not construct a planar face from the closed Patch boundary.')
    face = cad.Face(maker.Face())
    if (not face.is_valid or face.geom_type != cad.GeomType.PLANE or face.inner_wires()
            or len(face.edges()) != len(edges) or not math.isfinite(face.area) or face.area <= 1.e-9):
        raise ValueError('The Patch boundary is invalid, degenerate, or self-intersecting.')
    if spline:
        certify_planar_spline_boundary(ordered, face)
    if curved and not _patch_kept_exact_edges(ordered, list(face.outer_wire().edges())):
        raise ValueError('The planar Patch changed a selected boundary curve.')
    normal = _patch_display_normal(face.normal_at() if normal is None else normal, body_location)
    if face.normal_at().dot(normal) < 0.:
        face = cad.Face(TopoDS.Face_s(face.wrapped.Reversed()))
    return SurfaceBody(face, BOUNDARY_PATCH_KIND)


def spatial_patch_boundary(edges, *, body_location=None):
    """Fill one skew four-edge loop with the exact bilinear interpolant."""
    if len(edges) != 4:
        raise ValueError('Spatial Patch needs exactly four connected straight solid edges.')
    ordered = _ordered_patch_boundary(edges)
    corners = tuple(edge.position_at(0.) for edge in ordered)
    sides = tuple(corners[(i + 1) % 4] - point for i, point in enumerate(corners))
    span = max(side.length for side in sides)
    turns = tuple(sides[i - 1].cross(side) for i, side in enumerate(sides))
    accumulator = sum(turns, cad.Vector(0., 0., 0.))
    if accumulator.length <= 1.e-9 * span**2:
        raise ValueError('The Spatial Patch boundary must project to a strictly convex quadrilateral.')
    normal = accumulator.normalized()
    # The Jacobian of the projected bilinear map is affine in (u,v).
    # All four corner signs positive plus a simple convex boundary gives
    # a one-to-one projection and excludes a fold in the spatial patch.
    if any(turn.dot(normal) <= 1.e-9 * span**2 for turn in turns):
        raise ValueError('The Spatial Patch boundary must project to a strictly convex quadrilateral.')
    first_plane = turns[1].normalized()
    if abs((corners[3] - corners[0]).dot(first_plane)) <= max(1.e-7, 1.e-10 * span):
        raise ValueError('The selected boundary is planar. Use Patch Boundary Edges.')
    poles = TColgp_Array2OfPnt(1, 2, 1, 2)
    for (u, v), point in zip(((1, 1), (2, 1), (2, 2), (1, 2)), corners, strict=True):
        poles.SetValue(u, v, point.to_pnt())
    maker = BRepBuilderAPI_MakeFace(Geom_BezierSurface(poles), 0., 1., 0., 1., 1.e-7)
    if not maker.IsDone():
        raise ValueError('Could not build the exact bilinear Spatial Patch.')
    face = cad.Face(maker.Face())
    if (not face.is_valid or face.inner_wires() or not face.outer_wire().is_closed
            or not math.isfinite(face.area) or face.area <= 1.e-9):
        raise ValueError('Could not build the exact bilinear Spatial Patch.')
    result_edges = tuple(face.outer_wire().edges())
    # Some OCC versions keep these degree-one Bézier sides as parametric
    # edges rather than typed Lines. Check the finite locus, not that label.
    matches = [{i for i, candidate in enumerate(result_edges)
                if math.isclose(candidate.length, edge.length, rel_tol=1.e-10, abs_tol=1.e-7)
                and all(candidate.distance_to(cad.Vertex(*edge.position_at(t))) <= 1.e-7
                        for t in (0., .25, .5, .75, 1.))}
               for edge in ordered]
    if len(result_edges) != 4 or any(len(group) != 1 for group in matches) or len(set.union(*matches)) != 4:
        raise ValueError('The Spatial Patch changed a selected boundary edge.')
    sign = _patch_display_normal(normal, body_location)
    if face.normal_at(.5, .5).dot(sign) < 0.:
        face = cad.Face(TopoDS.Face_s(face.wrapped.Reversed()))
    return SurfaceBody(face, BOUNDARY_PATCH_KIND)


def boundary_patch_references(graph, indices, *, curved=False):
    source_id, solid = graph.latest_solid_id, graph.latest_solid
    indices = sorted(indices)
    if solid is None or not (1 if curved else 3) <= len(indices) <= _MAX_BOUNDARY_EDGES:
        raise ValueError('Select straight, circular or elliptical solid edges for one closed planar Patch boundary.'
                         if curved else 'Select 3–64 straight solid edges for one closed planar Patch boundary.')
    refs = [make_reference(source_id, solid, 'edge', index, graph.body_names.get(source_id), body_frame=True)
            for index in indices]
    if not all(ref.get('version') == 3 for ref in refs) or len({ref['body_id'] for ref in refs}) != 1:
        raise ValueError('The selected Patch edges must share one unambiguous solid body.')
    for ref in refs:
        # A dimension/placement may change; an edge topology change requires
        # explicit reselection rather than guessing a surviving subedge.
        ref['track_survivors'] = False
    return source_id, refs


def rebuild_boundary_patch(solid, source_id, selection, names):
    from UI.model.spatial_coons_patch import (
        COONS_SPATIAL_BOUNDARY, HIGH_ORDER_COONS_BOUNDARY, coons_spatial_patch,
    )
    from UI.model.planar_patch_loops import PLANAR_PATCH_LOOPS, patch_with_native_holes
    from UI.model.triangular_patch import TRIANGULAR_PATCH_BOUNDARY, triangular_spatial_patch

    refs = selection.get('edges')
    curved = selection.get(ANALYTIC_PATCH_BOUNDARY) is True
    spatial = selection.get(SPATIAL_PATCH_BOUNDARY) is True
    coons = selection.get(COONS_SPATIAL_BOUNDARY) is True
    high_order = selection.get(HIGH_ORDER_COONS_BOUNDARY) is True
    spline = selection.get(PLANAR_SPLINE_BOUNDARY) is True
    holes = selection.get(PLANAR_PATCH_LOOPS) is True
    triangular = selection.get(TRIANGULAR_PATCH_BOUNDARY) is True
    allowed = ({'edges', HIGH_ORDER_COONS_BOUNDARY} if high_order else
               {'edges', COONS_SPATIAL_BOUNDARY} if coons else
               {'edges', SPATIAL_PATCH_BOUNDARY} if spatial else
               {'edges', PLANAR_SPLINE_BOUNDARY} if spline else
               {'edges', PLANAR_PATCH_LOOPS} if holes else
               {'edges', TRIANGULAR_PATCH_BOUNDARY} if triangular else
               {'edges', ANALYTIC_PATCH_BOUNDARY} if curved else {'edges'})
    if (set(selection) != allowed or not isinstance(refs, list)
            or not (1 if curved or spline or holes else 3) <= len(refs) <= _MAX_BOUNDARY_EDGES
            or not all(isinstance(ref, dict) and ref.get('version') == 3 and ref.get('kind') == 'edge'
                       and ref.get('body_frame') is True and ref.get('track_survivors') is False
                       and isinstance(ref.get('body_id'), str) and ref['body_id'] for ref in refs)
            or len({ref['body_id'] for ref in refs}) != 1 or not hasattr(solid, 'solids') or not solid.solids()):
        raise ValueError('Patch needs a closed boundary of persistent body-local edges from one solid.'
                         if curved or spline or holes else
                         'Patch needs a closed boundary of persistent body-local straight edges from one solid.')
    indices = [resolve_reference(ref, solid, source_id, body_names=names) for ref in refs]
    if len(indices) != len(set(indices)):
        raise ValueError('The Patch boundary cannot contain the same edge twice.')
    edges = list(solid.edges())
    body = solid.solids()[list(names).index(refs[0]['body_id'])]
    selected = [edges[index] for index in indices]
    if triangular:
        return triangular_spatial_patch(selected,body_location=body.location)
    if coons or high_order:
        return coons_spatial_patch(selected,body_location=body.location,higher_order=high_order)
    if spatial:
        return spatial_patch_boundary(selected, body_location=body.location)
    if holes:
        return patch_with_native_holes(selected, body_location=body.location)
    return patch_boundary_edges(selected, body_location=body.location, curved=curved, spline=spline)


def trim_surface_profile(selection):
    profiles = selection.get('profiles')
    if (set(selection) != {'profiles', 'operation'} or selection['operation'] not in ('remove', 'keep')
            or not isinstance(profiles, list) or len(profiles) != 1 or not isinstance(profiles[0], dict)
            or set(profiles[0]) != {'sketch_id', 'profile_key'}
            or any(not isinstance(item, str) or not item for item in profiles[0].values())):
        raise ValueError('Choose one saved planar trim profile and either Keep or Remove.')
    return profiles[0]['sketch_id'], profiles[0]['profile_key']


def trim_planar_surface(surface, sketch, selection):
    """Retain one exact coplanar regularized intersection/difference as a copy."""
    _source, key = trim_surface_profile(selection)
    profile = resolve_closed_planar_profile(sketch, key)
    if not isinstance(surface, SurfaceBody) or surface.face.geom_type != cad.GeomType.PLANE:
        raise ValueError('Planar Trim requires one planar surface body.')
    source = surface.face
    if not source.is_valid or not math.isfinite(source.area) or source.area <= 1.e-9:
        raise ValueError('Planar Trim requires a valid planar surface body.')
    normal = source.normal_at()
    if (normal.cross(profile.normal_at()).length > 1.e-10
            or abs((profile.center() - source.center()).dot(normal)) > 1.e-7):
        raise ValueError('The selected sketch profile and surface must be coplanar.')
    copied = [BRepBuilderAPI_Copy(face.wrapped, True, False) for face in (source, profile)]
    if not all(builder.IsDone() for builder in copied):
        raise ValueError('Could not copy the two inputs without changing their trims.')
    keep = selection['operation'] == 'keep'
    operation = (BRepAlgoAPI_Common if keep else BRepAlgoAPI_Cut)(*(builder.Shape() for builder in copied))
    if not operation.IsDone():
        raise ValueError('The exact planar trim failed.')
    result = operation.Shape()
    # A singleton compound is normal OCC wrapping. Never drop additional
    # faces, leftover edges or vertices to make an ambiguous result fit.
    while not result.IsNull() and result.ShapeType() == TopAbs_COMPOUND:
        children = TopoDS_Iterator(result)
        if not children.More():
            raise ValueError('The trim would leave no surface.')
        first = children.Value()
        children.Next()
        if children.More():
            raise ValueError('The trim would produce multiple results. Choose a region that leaves one face.')
        result = first
    if result.IsNull() or result.ShapeType() != TopAbs_FACE:
        raise ValueError('The trim would not leave one surface face.')
    face = cad.Face(TopoDS.Face_s(result))
    area = face.area
    if (face.geom_type != cad.GeomType.PLANE or not face.is_valid or not face.outer_wire().is_closed
            or any(not wire.is_closed for wire in face.inner_wires()) or not math.isfinite(area) or area <= 1.e-9):
        raise ValueError('The trim would not leave one valid closed planar face.')
    if source.area - area <= max(1.e-9, source.area * 1.e-10):
        raise ValueError('The selected region does not trim the surface.')
    if face.normal_at().dot(normal) < 0.:
        face = cad.Face(TopoDS.Face_s(face.wrapped.Reversed()))
    return SurfaceBody(face, TRIM_SURFACE_KIND)


def rectangular_surface_edges(surface):
    if not isinstance(surface, SurfaceBody):
        raise ValueError('Surface Extend requires one planar rectangular surface.')
    face = surface.face
    if not face.is_valid or face.geom_type != cad.GeomType.PLANE or face.inner_wires():
        raise ValueError('Surface Extend currently requires a planar rectangle without holes.')
    edges = list(face.outer_wire().edges())
    if len(edges) != 4 or any(edge.geom_type != cad.GeomType.LINE for edge in edges):
        raise ValueError('Surface Extend currently requires exactly four straight outer edges.')
    ordered = _ordered_patch_boundary(edges)
    a, b, c, d = (edge.position_at(0) for edge in ordered)
    u, v = b - a, d - a
    if (abs(u.normalized().dot(v.normalized())) > 1.e-10 or (c - (a + u + v)).length > 1.e-7
            or not math.isclose(face.area, u.length * v.length, rel_tol=1.e-9, abs_tol=1.e-9)):
        raise ValueError('Surface Extend currently requires a planar rectangle without holes.')
    return ordered


def _extend_reference_frame(face):
    # Use the exact analytic support plane, not the model bounding box. A
    # rigid placement of that plane does not move the reference in its frame.
    plane = BRepAdaptor_Surface(face.wrapped, True).Plane().Position()
    frame = cad.Plane(plane.Location().Coord(), x_dir=plane.XDirection().Coord(),
                      z_dir=plane.Direction().Coord()).location.inverse()
    return face.moved(frame), frame


def planar_extend_edge_references(surface, source_id):
    edges = rectangular_surface_edges(surface)
    face, transform = _extend_reference_frame(surface.face)
    local_edges = list(face.edges())
    choices = []
    for edge in edges:
        local_edge = edge.moved(transform)
        matches = [i for i, candidate in enumerate(local_edges) if candidate.is_same(local_edge)]
        if len(matches) != 1:
            raise ValueError('The rectangle boundary could not be identified unambiguously.')
        choices.append((edge, make_reference(source_id, face, 'edge', matches[0])))
    return choices


def resolve_planar_extend_edge(surface, source_id, reference):
    if (not isinstance(reference, dict) or reference.get('version') != 2 or reference.get('kind') != 'edge'
            or reference.get('geometry') != 'LINE'):
        raise ValueError('Surface Extend needs a persistent straight boundary reference.')
    ordered = rectangular_surface_edges(surface)
    local_face, transform = _extend_reference_frame(surface.face)
    local = local_face.edges()[resolve_reference(reference, local_face, source_id)]
    matches = [i for i, edge in enumerate(ordered) if edge.moved(transform).is_same(local)]
    if len(matches) != 1:
        raise ValueError('The saved outer edge is missing or ambiguous after rebuild.')
    return ordered, matches[0]


def _extend_rectangle(surface, ordered, shifts, operation):
    if any(not math.isfinite(distance) or not 1.e-7 <= distance <= _MAX_OFFSET_MM for _, distance in shifts):
        raise ValueError('Surface Extend needs a finite positive outward distance.')
    corners = [item.position_at(0) for item in ordered]
    points = corners.copy()
    center = (corners[0] + corners[2]) * .5
    added_area = 0.
    for index, distance in shifts:
        following = (index + 1) % 4
        outward = ((corners[index] + corners[following]) * .5 - center).normalized()
        added_area += distance * ordered[index].length
        for corner in (index, following):
            points[corner] = corners[corner] + outward * distance
    face = cad.Face(cad.Wire.make_polygon(points, close=True))
    original = surface.face
    edges = list(face.edges())
    if (face.geom_type != cad.GeomType.PLANE or not face.is_valid or face.inner_wires()
            or not face.outer_wire().is_closed or len(edges) != 4
            or not math.isclose(face.area, original.area + added_area, rel_tol=1.e-9, abs_tol=1.e-9)):
        raise ValueError('Could not extend the rectangle into one exact planar face.')
    tolerance = 1.e-7
    matched = set()
    for a, b in zip(points, points[1:] + points[:1]):
        matches = [i for i, edge in enumerate(edges) if edge.geom_type == cad.GeomType.LINE
                   and any((edge.position_at(0) - p).length <= tolerance
                           and (edge.position_at(1) - q).length <= tolerance for p, q in ((a, b), (b, a)))]
        if len(matches) != 1 or matches[0] in matched:
            raise ValueError('Could not verify all four exact extended boundary segments.')
        matched.add(matches[0])
    normal = original.normal_at()
    if (face.normal_at().cross(normal).length > 1.e-10
            or abs((face.center() - original.center()).dot(normal)) > tolerance):
        raise ValueError('The extended rectangle did not stay in the original plane.')
    if face.normal_at().dot(normal) < 0.:
        face = cad.Face(TopoDS.Face_s(face.wrapped.Reversed()))
    return SurfaceBody(face, operation)


def planar_extend_surface(surface, source_id, selection, number):
    if set(selection) != {'edge', 'distance'}:
        raise ValueError('Choose one straight outer edge and an outward extension distance.')
    ordered, index = resolve_planar_extend_edge(surface, source_id, selection['edge'])
    return _extend_rectangle(surface, ordered, [(index, number(selection['distance']))], EXTEND_SURFACE_KIND)


def rectangular_extension_band(source, extended, source_id, reference):
    """Native preview of only the new strip on an already validated extension."""
    edges, index = resolve_planar_extend_edge(source, source_id, reference)
    edge = edges[index]
    a, b = edge.position_at(0.), edge.position_at(1.)
    midpoint = (a + b) * .5
    outward = (midpoint - source.face.center()).normalized()
    distance = max((vertex.center() - midpoint).dot(outward) for vertex in extended.face.vertices())
    if not math.isfinite(distance) or distance <= 0.:
        raise ValueError('Could not preview the extended surface strip.')
    offset = outward * distance
    strip = cad.Face(cad.Wire.make_polygon([a, b, b + offset, a + offset], close=True))
    if not strip.is_valid:
        raise ValueError('Could not preview the extended surface strip.')
    return -strip if strip.normal_at().dot(source.face.normal_at()) < 0. else strip


def extend_opposite_surface_edges(surface, source_id, selection, number):
    if set(selection) != {'first_edge', 'second_edge', 'first_distance', 'second_distance'}:
        raise ValueError('Choose two opposite straight outer edges and separate extension distances.')
    ordered, first = resolve_planar_extend_edge(surface, source_id, selection['first_edge'])
    # resolve_planar_extend_edge returns the same deterministic source wire
    # orientation for both references: neither edge is interpreted by UI index.
    _, second = resolve_planar_extend_edge(surface, source_id, selection['second_edge'])
    if (first + 2) % 4 != second:
        raise ValueError('Choose two opposite edges. Adjacent or duplicate edges are not supported.')
    shifts = [(first, number(selection['first_distance'])), (second, number(selection['second_distance']))]
    return _extend_rectangle(surface, ordered, shifts, EXTEND_OPPOSITE_SURFACE_KIND)


def planar_stitch_second_id(parameters):
    identity = parameters.get('second_surface_id')
    if set(parameters) != {'second_surface_id'} or not isinstance(identity, str) or not identity:
        raise ValueError('Planar Stitch needs two distinct planar surface bodies.')
    return identity


_SEAM_EPSILON = 1.e-8


def _checked_planar_stitch_faces(first, second):
    if not all(isinstance(surface, SurfaceBody) for surface in (first, second)):
        raise ValueError('Stitch needs two distinct single-face surface bodies.')
    a, b = first.face, second.face
    if not all(face.geom_type == cad.GeomType.PLANE and face.is_valid and face.outer_wire().is_closed
               and math.isfinite(face.area) and face.area > 1.e-9
               and all(wire.is_closed for wire in face.inner_wires()) for face in (a, b)):
        raise ValueError('Stitch requires two valid planar faces with closed boundaries.')
    return a, b


def _equal_straight_edges(a, b):
    if a.geom_type != cad.GeomType.LINE or b.geom_type != cad.GeomType.LINE:
        return False
    p, q, u, v = (edge.position_at(i) for edge in (a, b) for i in (0, 1))
    return (((p - u).length <= _SEAM_EPSILON and (q - v).length <= _SEAM_EPSILON)
            or ((p - v).length <= _SEAM_EPSILON and (q - u).length <= _SEAM_EPSILON))


def _complete_stitch_seam(a, b):
    edges = [list(face.outer_wire().edges()) for face in (a, b)]
    if any(len(items) > 256 for items in edges):
        raise ValueError('Planar Stitch currently supports at most 256 outer edges per surface.')
    endpoints = [[edge for edge in items if edge.geom_type == cad.GeomType.LINE
                  and edge.length > _SEAM_EPSILON] for items in edges]
    shared = [edge for edge in endpoints[0] for other in endpoints[1] if _equal_straight_edges(edge, other)]
    if len(shared) != 1:
        raise ValueError('The two surfaces must share exactly one complete straight outer edge.')
    return shared[0]


def stitch_planar_surfaces(first, second):
    """Merge two adjacent coplanar faces, with no fitted seams or gap-filling."""
    a, b = _checked_planar_stitch_faces(first, second)
    normal = a.normal_at()
    if (normal.cross(b.normal_at()).length > 1.e-10
            or abs((b.center() - a.center()).dot(normal)) > _SEAM_EPSILON):
        raise ValueError('Planar Stitch requires both surfaces on the same plane.')
    shared = _complete_stitch_seam(a, b)
    copied = [BRepBuilderAPI_Copy(face.wrapped, True, False) for face in (a, b)]
    if not all(builder.IsDone() for builder in copied):
        raise ValueError('Could not copy the source surfaces without changing their boundaries.')
    support_normal = cad.Vector(BRepAdaptor_Surface(a.wrapped).Plane().Axis().Direction().Coord())
    shapes = [builder.Shape() if face.normal_at().dot(support_normal) > 0. else builder.Shape().Reversed()
              for face, builder in zip((a, b), copied)]
    overlap = BRepAlgoAPI_Common(*shapes)
    if not overlap.IsDone() or TopExp_Explorer(overlap.Shape(), TopAbs_FACE).More():
        raise ValueError('Planar Stitch cannot merge surfaces with overlapping interiors.')
    joined = BRepAlgoAPI_Fuse(*shapes)
    if not joined.IsDone():
        raise ValueError('The two exact surfaces could not be joined.')
    joined.SimplifyResult(True, True)
    result = joined.Shape()
    while not result.IsNull() and result.ShapeType() == TopAbs_COMPOUND:
        children = TopoDS_Iterator(result)
        if not children.More():
            raise ValueError('Planar Stitch produced no face.')
        child = children.Value()
        children.Next()
        if children.More():
            raise ValueError('Planar Stitch did not produce one exact face.')
        result = child
    if result.IsNull() or result.ShapeType() != TopAbs_FACE:
        raise ValueError('Planar Stitch did not produce one exact face.')
    face = cad.Face(TopoDS.Face_s(result))
    holes = face.inner_wires()
    if (face.geom_type != cad.GeomType.PLANE or not face.is_valid or not face.outer_wire().is_closed
            or len(holes) != len(a.inner_wires()) + len(b.inner_wires()) or any(not wire.is_closed for wire in holes)
            or not math.isclose(face.area, a.area + b.area, rel_tol=1.e-9, abs_tol=1.e-9)):
        raise ValueError('Planar Stitch did not preserve the exact combined area and trim loops.')
    if face.outer_wire().distance_to(cad.Vertex(*shared.center())) <= _SEAM_EPSILON:
        raise ValueError('The original seam remains on the outer boundary.')
    if face.normal_at().dot(normal) < 0.:
        face = cad.Face(TopoDS.Face_s(face.wrapped.Reversed()))
    return SurfaceBody(face, PLANAR_STITCH_KIND)


def sew_open_shell(first, second, *, source_ids=()):
    """Sew two noncoplanar exact planar faces across one verified full outer edge."""
    a, b = _checked_planar_stitch_faces(first, second)
    normal = a.normal_at()
    if normal.cross(b.normal_at()).length <= 1.e-7:
        raise ValueError('Open Shell Stitch needs two nonparallel planar faces. Use Planar Stitch for coplanar faces.')
    seam = _complete_stitch_seam(a, b)
    copied = [BRepBuilderAPI_Copy(face.wrapped, True, False) for face in (a, b)]
    if not all(builder.IsDone() for builder in copied):
        raise ValueError('Could not copy the source surfaces without changing their boundaries.')
    shapes = [builder.Shape() for builder in copied]

    # Nonparallel planes intersect along a line, but concave trims may
    # intersect on other intervals or at isolated points on that line.
    section = BRepAlgoAPI_Section(*shapes)
    if not section.IsDone():
        raise ValueError('Could not verify the exact intersection of both surfaces.')
    intersection = section.Shape()
    edges = TopExp_Explorer(intersection, TopAbs_EDGE)
    common = cad.Edge(TopoDS.Edge_s(edges.Current())) if edges.More() else None
    if common is not None:
        edges.Next()
    if common is None or edges.More() or not _equal_straight_edges(seam, common):
        raise ValueError('The exact intersection must be only the complete selected seam.')
    common_ends = tuple(common.vertices())
    vertices = TopExp_Explorer(intersection, TopAbs_VERTEX)
    while vertices.More():
        vertex = cad.Vertex(TopoDS.Vertex_s(vertices.Current()))
        if not any(vertex.is_same(end) for end in common_ends):
            raise ValueError('The two faces also touch outside the seam.')
        vertices.Next()

    # Sewing mode on, degenerate analysis on, no free-edge cutting or
    # non-manifold mode. The seam must already coincide before this call.
    sewing = BRepBuilderAPI_Sewing(_SEAM_EPSILON, True, True, False, False)
    sewing.SetLocalTolerancesMode(False)
    for shape in shapes:
        sewing.Add(shape)
    sewing.Perform()
    output = sewing.SewedShape()
    if (output.IsNull() or output.ShapeType() != TopAbs_SHELL or output.Closed()
            or sewing.NbContigousEdges() != 1 or sewing.NbMultipleEdges() or sewing.NbDeletedFaces()):
        raise ValueError('Sewing did not produce one open manifold shell with a single seam.')
    shell = cad.Shell(TopoDS.Shell_s(output))
    faces = list(shell.faces())
    if len(faces) != 2 or not shell.is_valid or shell.solids():
        raise ValueError('Sewing did not produce a valid exact two-face shell.')
    matched = [next((face for face in faces if face.normal_at().cross(source.normal_at()).length <= 1.e-10), None)
               for source in (a, b)]
    for face, source in zip(matched, (a, b)):
        if (face is None or face.geom_type != cad.GeomType.PLANE or not face.outer_wire().is_closed
                or (face.center() - source.center()).length > 1.e-7
                or len(face.edges()) != len(source.edges())
                or len(face.inner_wires()) != len(source.inner_wires())
                or not math.isclose(face.area, source.area, rel_tol=1.e-9, abs_tol=1.e-9)):
            raise ValueError('Sewing could not preserve both exact trimmed source faces.')
    if matched[0].normal_at().dot(normal) < 0.:
        shell = cad.Shell(TopoDS.Shell_s(shell.wrapped.Reversed()))
    oriented_faces = list(shell.faces())
    by_source = tuple(next(face for face in oriented_faces if face.is_same(item)) for item in matched)
    a_edges, b_edges = (list(face.edges()) for face in oriented_faces)
    shared, free = [], []
    for edge in shell.edges():
        owners = sum(any(edge.is_same(candidate) for candidate in group) for group in (a_edges, b_edges))
        if owners == 2:
            shared.append(edge)
        elif owners == 1:
            free.append(edge)
        else:
            raise ValueError('The sewn shell has disconnected topology.')
    if (len(shared) != 1 or not _equal_straight_edges(seam, shared[0])
            or len(free) != sewing.NbFreeEdges() or len(free) != len(a.edges()) + len(b.edges()) - 2):
        raise ValueError('The sewn shell has an unexpected shared or free edge.')
    return SewnSurfaceBody(shell, tuple(free), by_source, tuple(source_ids))


def unstitch_selection(body, identity):
    """Bind the chosen source face to the actual exact or tolerant shell occurrence."""
    if (not isinstance(body, SewnSurfaceBody) or not isinstance(identity, str) or not identity
            or len(body.source_faces) != 2 or len(body.source_ids) != 2 or body.source_ids.count(identity) != 1):
        raise ValueError('The selected face does not belong to this exact sewn two-face shell anymore.')
    data = {'source_face_id': identity}
    if body.operation == TOLERANT_OPEN_SHELL_KIND:
        data['shell_mode'] = 'tolerant'
    elif body.operation == SURFACE_PATTERN_KIND:
        data['shell_mode'] = 'pattern'
    elif body.operation not in (OPEN_SHELL_STITCH_KIND, EXTEND_HINGED_SURFACE_KIND):
        raise ValueError('The selected face does not belong to this exact sewn two-face shell anymore.')
    return data


def unstitch_surface_face(body, selection):
    """Copy the selected occurrence; a tolerant seam uses the face's own UV trim."""
    identity = selection.get('source_face_id')
    if selection != unstitch_selection(body, identity):
        raise ValueError('The selected face does not belong to this exact sewn two-face shell anymore.')
    original = body.source_faces[body.source_ids.index(identity)]
    if sum(face.is_same(original) for face in body.shell.faces()) != 1:
        raise ValueError('Could not identify the exact sewn face to extract.')
    if body.seam_gap_mm is not None:
        from UI.model.tolerant_surface_stitch import exact_face_after_tolerant_unstitch

        face = exact_face_after_tolerant_unstitch(original)
    else:
        copied = BRepBuilderAPI_Copy(original.wrapped, True, False)
        if not copied.IsDone():
            raise ValueError('Could not copy the exact sewn face.')
        face = cad.Face(TopoDS.Face_s(copied.Shape()))
    if (face.wrapped.IsPartner(original.wrapped) or face.geom_type != original.geom_type or not face.is_valid
            or not face.outer_wire().is_closed or len(face.edges()) != len(original.edges())
            or len(face.inner_wires()) != len(original.inner_wires())
            or any(not wire.is_closed for wire in face.inner_wires())
            or not math.isclose(face.area, original.area, rel_tol=1.e-9, abs_tol=1.e-9)
            or face.normal_at().dot(original.normal_at()) < 1. - 1.e-9):
        raise ValueError('Unstitch could not preserve the exact independent face and its boundaries.')
    return SurfaceBody(face, UNSTITCH_SURFACE_KIND)


# In document kernel units (millimetres): accept native OCC fitting only
# within this independently verified limit. The output is a fitted B-spline,
# not an analytically exact interpolant of arbitrary interior constraints.
POINT_PATCH_TOLERANCE_MM = 1.e-4


def _point_patch_keys(selection, point_key):
    from UI.model.triangular_patch import TRIANGULAR_POINT_CONSTRAINTS

    return ({point_key, TRIANGULAR_POINT_CONSTRAINTS}
            if selection.get(TRIANGULAR_POINT_CONSTRAINTS) is True else {point_key})


def interior_patch_point_id(selection):
    point_id = selection.get('point_id')
    if set(selection) != _point_patch_keys(selection, 'point_id') or not isinstance(point_id, str) or not point_id:
        raise ValueError('Choose one persistent construction point for Patch.')
    return point_id


def interior_patch_two_ids(selection):
    points = selection.get('point_ids')
    if (set(selection) != _point_patch_keys(selection, 'point_ids') or not isinstance(points, list) or len(points) != 2
            or any(not isinstance(identity, str) or not identity for identity in points)
            or points[0] == points[1]):
        raise ValueError('Choose two distinct named construction points for Patch.')
    return tuple(points)


def patch_interior_point(boundary, point):
    """Fit a C0 rectangular patch to one off-plane construction point."""
    return _fit_rectangular_point_patch(boundary, (point,), POINT_PATCH_KIND)


def patch_two_interior_points(boundary, first, second):
    """Fit a single bounded C0 rectangle to exactly two off-plane construction points."""
    return _fit_rectangular_point_patch(boundary, (first, second), TWO_POINT_PATCH_KIND)


def _fit_rectangular_point_patch(boundary, points, operation):
    ordered = rectangular_surface_edges(boundary)
    face = boundary.face
    if any(not isinstance(point, cad.Vector) or not all(math.isfinite(value) for value in tuple(point))
           for point in points):
        raise ValueError('Choose valid construction points for Patch.')
    origin = ordered[0].position_at(0)
    axes = (ordered[0].position_at(1) - origin, ordered[-1].position_at(0) - origin)
    sides = tuple(axis.length for axis in axes)
    if min(sides) < 1. or max(sides) > 100. or max(sides) / min(sides) > 5.:
        raise ValueError('Point Patch supports rectangles with 1–100 mm sides and an aspect ratio up to 5:1.')
    normal = face.normal_at()
    for point in points:
        relative = point - origin
        fractions = tuple(relative.dot(axis.normalized()) / side for axis, side in zip(axes, sides))
        if any(not .1 < fraction < .9 for fraction in fractions):
            raise ValueError('The projected construction point must lie inside the middle 80% of the rectangle.')
        height = abs(relative.dot(normal))
        if not .01 <= height <= .25 * min(sides):
            raise ValueError('Set the construction point at least 0.01 mm off the plane and at most one quarter of the shorter side.')
    if len(points) == 2:
        delta = points[1] - points[0]
        planar_distance = (delta - normal * delta.dot(normal)).length
        if planar_distance < .15 * min(sides):
            raise ValueError('The two point projections must be at least 15% of the shorter side apart.')

    copied = BRepBuilderAPI_Copy(face.wrapped, True, False)
    if not copied.IsDone():
        raise ValueError('Could not copy the exact Patch boundary.')
    wire = cad.Face(TopoDS.Face_s(copied.Shape())).outer_wire()
    fill = BRepOffsetAPI_MakeFilling(3, 21, 3, False, 1.e-6, 1.e-5, .01, .1, 8, 9)
    for edge in wire.edges():
        fill.Add(edge.wrapped, GeomAbs_C0, True)
    for point in points:
        fill.Add(point.to_pnt())
    fill.Build()
    if not fill.IsDone() or fill.Shape().IsNull() or fill.Shape().ShapeType() != TopAbs_FACE:
        raise ValueError('OCC could not fit one trimmed face to the boundary and selected points.')
    result = cad.Face(TopoDS.Face_s(fill.Shape()))
    deviation = fill.G0Error()
    if (result.geom_type != cad.GeomType.BSPLINE or not result.is_valid or result.inner_wires()
            or not result.outer_wire().is_closed or not math.isfinite(result.area) or result.area <= face.area
            or not math.isfinite(deviation) or deviation > POINT_PATCH_TOLERANCE_MM):
        raise ValueError('The fitted patch did not meet the verified 0.0001 mm boundary and point tolerance.')
    # OCC's G0 estimate is not sufficient for the final trimmed face:
    # measure each point independently after the kernel has built it.
    errors = tuple(result.distance_to(cad.Vertex(*point)) for point in points)
    if any(not math.isfinite(error) or error > POINT_PATCH_TOLERANCE_MM for error in errors):
        raise ValueError('At least one selected point misses the trimmed patch by more than 0.0001 mm.')
    result_edges = list(result.outer_wire().edges())
    matches = [{i for i, candidate in enumerate(result_edges) if _equal_straight_edges(edge, candidate)}
               for edge in ordered]
    if len(result_edges) != 4 or any(len(items) != 1 for items in matches) or len(set.union(*matches)) != 4:
        raise ValueError('Point Patch could not preserve all four exact straight boundary curves.')
    # A bounded slope check is a conservative additional reject, not a
    # guarantee for arbitrary inputs that a fitted NURBS can never fold.
    if result.normal_at(.5, .5).dot(normal) < 0.:
        result = cad.Face(TopoDS.Face_s(result.wrapped.Reversed()))
    if any(result.normal_at(u, v).dot(normal) <= .1
           for u in (.1, .3, .5, .7, .9) for v in (.1, .3, .5, .7, .9)):
        raise ValueError('The fitted patch has a steep or reversing normal. Move the point closer to the plane.')
    if operation == TWO_POINT_PATCH_KIND:
        return TwoPointPatchBody(result, operation, errors, deviation)
    return SurfaceBody(result, operation)


def planar_internal_trims(surface):
    """Return the closed internal boundaries eligible for this Untrim mode."""
    if not isinstance(surface, SurfaceBody):
        raise ValueError('Untrim requires a planar surface body.')
    face = surface.face
    if not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.PLANE or not face.is_valid:
        raise ValueError('Untrim requires a valid planar surface body.')
    holes = surface.face.inner_wires()
    if not holes:
        raise ValueError('The surface has no internal holes to untrim.')
    if not face.outer_wire().is_closed or any(not wire.is_closed for wire in holes):
        raise ValueError('Untrim requires closed trim boundaries.')
    return holes


def planar_untrim_internal_holes(surface):
    """Create an exact bounded face, keeping the analytic plane and outer trim."""
    planar_internal_trims(surface)
    original = surface.face
    # OCC may attach pcurves while building a face. Give it an independent
    # wire with copied exact curves so it cannot update the source's edges.
    outer = BRepBuilderAPI_Copy(original.outer_wire().wrapped, True, False)
    if not outer.IsDone():
        raise ValueError('Could not copy the original outer boundary.')
    plane = BRepAdaptor_Surface(original.wrapped).Plane()
    build = BRepBuilderAPI_MakeFace(plane, TopoDS.Wire_s(outer.Shape()), True)
    if not build.IsDone():
        raise ValueError('Could not reconstruct the planar surface from its outer boundary.')
    face = cad.Face(build.Face())
    # The analytic support plane does not carry the topological orientation.
    # Match the source orientation so follow-on signed offsets and Thicken
    # act on the same side as they would on the original face.
    if face.normal_at().dot(original.normal_at()) < 0.:
        face = cad.Face(TopoDS.Face_s(face.wrapped.Reversed()))
    if (not face.is_valid or face.inner_wires() or not math.isfinite(face.area)
            or face.area <= original.area or face.normal_at().dot(original.normal_at()) < 1. - 1.e-9):
        raise ValueError('Untrim did not produce a valid expanded planar surface.')
    return SurfaceBody(face, UNTRIM_KIND)


def planar_thicken(surface, thickness, symmetric=False):
    """Extrude the complete trimmed planar face into one exact OCC solid."""
    if not isinstance(surface, SurfaceBody) or surface.face.geom_type != cad.GeomType.PLANE:
        raise ValueError('Thicken requires a planar surface body.')
    if (type(thickness) not in (int, float) or not math.isfinite(thickness)
            or not 1.e-7 <= abs(thickness) <= _MAX_OFFSET_MM):
        raise ValueError('Thickness must be finite and non-zero.')
    if type(symmetric) is not bool or (symmetric and thickness < 0.):
        raise ValueError('Symmetric Thicken needs a positive total thickness.')
    face = surface.face
    if not face.is_valid or face.area <= 0.:
        raise ValueError('The source surface is invalid.')
    normal = face.normal_at()
    profile = face.moved(cad.Pos(*tuple(normal * (-.5 * thickness)))) if symmetric else face
    solid = cad.Solid.extrude(profile, normal * thickness)
    if (not solid.is_valid or len(solid.solids()) != 1
            or not planar_prism_matches(face, solid, thickness)):
        raise ValueError('Thicken could not produce a valid solid with the requested thickness.')
    return solid


def thicken_cut_target(parameters):
    """Return the stable target lineage for an explicit Cut, or None for New Body."""
    common = {'base_id', 'thickness', 'symmetric'}
    if set(parameters) == common:
        return None
    target = parameters.get('target_body')
    if (set(parameters) != common | {'operation', 'target_body'}
            or parameters.get('operation') != 'cut' or not isinstance(target, str)
            or not 1 <= len(target) <= 4096 or not target.strip() or not target.isprintable()):
        raise ValueError('Thicken supports New Body or Cut of one identified body only.')
    return target


def cut_thickened_surface(tool, base, names, target):
    if base is None or not hasattr(base, 'solids') or not base.solids():
        raise ValueError('Thicken Cut requires one existing solid target.')
    originals = list(base.solids())
    # A missing/ambiguous lineage never falls back to an index, bounding
    # box, overlap, or different solid with a similar position.
    index = resolve_solid_body_reference(target, originals, names)
    stock = originals[index]
    # OCC's default Boolean can attach new pcurves/flags to input topology,
    # even when a candidate is rejected. Work on independent exact copies.
    working = [BRepBuilderAPI_Copy(item.wrapped, True, False) for item in (stock, tool)]
    if any(not builder.IsDone() for builder in working):
        raise ValueError('Could not copy the exact solid inputs for Thicken Cut.')
    stock_copy, tool_copy = (cad.Solid(TopoDS.Solid_s(builder.Shape())) for builder in working)
    cut = stock_copy.cut(tool_copy)
    results = (tuple(solid for shape in cut for solid in shape.solids()) if isinstance(cut, list)
               else tuple(cut.solids()) if cut is not None else ())
    if not results:
        raise ValueError('Thicken Cut would remove the entire target body.')
    if len(results) != 1:
        raise ValueError('Thicken Cut would split the target. Choose a cut that leaves one solid.')
    selected = results[0]
    old_volume, new_volume = stock.volume, selected.volume
    if not selected.is_valid or not math.isfinite(new_volume) or new_volume <= 1.e-9:
        raise ValueError('Thicken Cut does not leave a valid solid body.')
    if old_volume - new_volume <= max(1.e-9, old_volume * 1.e-10):
        raise ValueError('The thickened surface does not remove material from the target.')
    output = originals.copy()
    output[index] = selected
    result = cad.Part(output)
    if not result.is_valid:
        raise ValueError('Thicken Cut could not retain a valid solid model.')
    return result


def planar_face_reference(graph, face_index):
    source_id = graph.latest_solid_id
    solid = graph.latest_solid
    if (solid is None or type(face_index) is not int or not 0 <= face_index < len(faces := solid.faces())
            or faces[face_index].geom_type != cad.GeomType.PLANE):
        raise ValueError('Choose a planar face of a parametric solid.')
    reference = make_reference(source_id, solid, 'face', face_index, graph.body_names.get(source_id),
                               body_frame=True)
    if reference.get('version') != 3:
        raise ValueError('The selected face does not have a unique body identity.')
    return source_id, reference


def rebuild_surface_body(source, source_id, parameters, names, number):
    if isinstance(source, SurfaceBody):
        if set(parameters) != {'distance'}:
            raise ValueError('Invalid source surface for the offset.')
        face = source.face
    else:
        reference = parameters.get('face')
        if (not hasattr(source, 'solids') or not source.solids() or set(parameters) != {'distance', 'face'}
                or not isinstance(reference, dict) or reference.get('kind') != 'face'
                or reference.get('version') != 3):
            raise ValueError('The offset needs a referenced planar face or surface body.')
        index = resolve_reference(reference, source, source_id, body_names=names)
        face = source.faces()[index]
    return planar_offset(face, number(parameters['distance']))


def same_solid_after_surface_edit(before, after):
    existing, candidate = before['features'], after['features']
    return (existing != candidate
            and all(before.get(field) == after.get(field) for field in
                    ('parameters', 'parameter_annotations', 'body_materials'))
            and [entry for entry in existing if entry['kind'] not in SURFACE_KINDS]
            == [entry for entry in candidate if entry['kind'] not in SURFACE_KINDS])


def has_surface_manifest(manifest):
    def has_surface(graph):
        return (isinstance(graph, dict) and isinstance(graph.get('features'), list)
                and any(isinstance(item, dict) and isinstance(item.get('kind'), str)
                        and item['kind'] in SURFACE_KINDS
                        for item in graph['features']))

    draft, history, view = (manifest.get(key) for key in ('sketch_draft', 'graph_history', 'view'))
    return (has_surface(manifest.get('feature_graph'))
            or isinstance(draft, dict) and has_surface(draft.get('graph'))
            or isinstance(history, dict) and any(isinstance(history.get(key), list)
                  and any(has_surface(graph) for graph in history[key]) for key in ('undo', 'redo'))
            or isinstance(view, dict) and 'hidden_surface_bodies' in view)


def validate_hidden_surface_bodies(value):
    if not isinstance(value, list) or len(value) > 1024 or any(
            not isinstance(item, str) or not item.strip() or len(item) > 128 or not item.isprintable()
            for item in value):
        raise ValueError('Invalid surface body visibility list.')
    return sorted(set(value))
