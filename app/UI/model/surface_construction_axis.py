"""Persistent independent surface witnesses for construction geometry."""
import build123d as cad

from UI.model.sketch_projection_support import resolve_surface_support_reference, surface_support_reference
from UI.model.surface_body import SurfaceBody


SURFACE_AXIS_ARCHIVE = 617
SURFACE_NORMAL_AXIS = 'axis_surface_normal_through_point'
SURFACE_TWO_PLANES_AXIS = 'axis_surface_two_planes'
CURVED_SURFACE_AXIS_ARCHIVE = 618
SURFACE_CENTER_AXIS = 'axis_surface_center'
SURFACE_CURVED_NORMAL_AXIS = 'axis_surface_curved_normal'
PLANAR_SURFACE_AXIS_METHODS = (SURFACE_NORMAL_AXIS, SURFACE_TWO_PLANES_AXIS)
CURVED_SURFACE_AXIS_METHODS = (SURFACE_CENTER_AXIS, SURFACE_CURVED_NORMAL_AXIS)
SURFACE_AXIS_METHODS = (*PLANAR_SURFACE_AXIS_METHODS, *CURVED_SURFACE_AXIS_METHODS)
SURFACE_SKETCH_PLANE = 'sketch_plane_on_surface'
SURFACE_SKETCH_ARCHIVE = 619
SURFACE_OFFSET_ARCHIVE = 620
SURFACE_OFFSET_DISTANCE = 'offset_from_surface'
SURFACE_OFFSET_TO_OBJECT = 'offset_from_surface_to_object'
SURFACE_OFFSET_METHODS = (SURFACE_OFFSET_DISTANCE, SURFACE_OFFSET_TO_OBJECT)
SURFACE_SUPPORT_CONSTRUCTION_ARCHIVE = 621
SURFACE_MIDPLANE = 'midplane_with_surface'
SURFACE_THREE_PLANES_POINT = 'point_three_planes_with_surface'
SURFACE_ANGLE_ARCHIVE = 622
SURFACE_ANGLE_PLANE = 'angle_plane_from_surface'
SURFACE_TANGENT_ARCHIVE = 623
SURFACE_TANGENT_PLANE = 'tangent_plane_on_surface'
SURFACE_EDGE_CONSTRUCTION_ARCHIVE = 624
SURFACE_PERPENDICULAR_PLANE = 'perpendicular_plane_on_surface'
SURFACE_EDGE_PLANE_POINT = 'point_at_edge_and_surface_plane'
SURFACE_PLANE = 'surface_plane'
SURFACE_CURVED_FACE = 'surface_curved_face'
_BAD = 'Choose a visible independent planar surface for this construction axis.'


def planar_surface_selection(display):
    source = display.native
    if not isinstance(source, SurfaceBody) or not source.face.is_valid or source.face.geom_type != cad.GeomType.PLANE:
        raise ValueError(_BAD)
    return {'kind': SURFACE_PLANE, 'reference': surface_support_reference(display.identity, source, 0)}


def curved_surface_selection(display, allowed):
    source = display.native
    if not isinstance(source, SurfaceBody) or not source.face.is_valid or source.face.geom_type not in allowed:
        raise ValueError('Choose a visible independent analytic curved surface for this construction axis.')
    return {'kind': SURFACE_CURVED_FACE, 'reference': surface_support_reference(display.identity, source, 0)}


def resolve_curved_surface(selection, results, allowed):
    if (not isinstance(selection, dict) or set(selection) != {'kind', 'reference'}
            or selection['kind'] != SURFACE_CURVED_FACE or not isinstance(reference := selection['reference'], dict)
            or not isinstance(identifier := reference.get('feature_id'), str)
            or not isinstance(result := results.get(identifier), SurfaceBody)):
        raise ValueError('The selected independent curved surface is no longer available.')
    face, _ = resolve_surface_support_reference(reference, result)
    if face.geom_type not in allowed or face.area <= 1.e-9:
        raise ValueError('The selected independent curved surface changed its native support.')
    return face


def surface_axis_dependencies(references):
    for selection in references:
        if isinstance(selection, dict) and selection.get('kind') in (SURFACE_PLANE, SURFACE_CURVED_FACE):
            ref = selection.get('reference')
            if isinstance(ref, dict) and isinstance(identity := ref.get('feature_id'), str):
                yield identity


def mixed_planar_support_dependencies(references):
    for ref in references:
        if isinstance(ref, dict) and ref.get('kind') in (SURFACE_PLANE, 'face'):
            if isinstance(record := ref.get('reference'), dict) and isinstance(key := record.get('feature_id'), str):
                yield key


def resolve_planar_surface_face(selection, results):
    if (not isinstance(selection, dict) or set(selection) != {'kind', 'reference'}
            or selection['kind'] != SURFACE_PLANE or not isinstance(reference := selection['reference'], dict)
            or reference.get('geometry') != 'PLANE' or not isinstance(identifier := reference.get('feature_id'), str)
            or not isinstance(result := results.get(identifier), SurfaceBody)):
        raise ValueError(_BAD)
    face, _ = resolve_surface_support_reference(reference, result)
    if face.geom_type != cad.GeomType.PLANE or face.area <= 1.e-9:
        raise ValueError(_BAD)
    return face


def resolve_planar_surface(selection, results):
    face = resolve_planar_surface_face(selection, results)
    return cad.Plane(origin=face.center(), x_dir=cad.Plane(face).x_dir, z_dir=face.normal_at())
