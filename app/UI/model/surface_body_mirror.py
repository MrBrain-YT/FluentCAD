"""Linked reflection of one trimmed exact surface face."""

import math

import build123d as cad

SURFACE_MIRROR_KIND = 'surface_body_mirror'
INDEPENDENT_SURFACE_MIRROR_ARCHIVE = 630


def surface_mirror_dependencies(parameters):
    from UI.model.entity_mirror import support_dependencies

    if (not isinstance(parameters, dict) or set(parameters) != {'support', 'offset'}
            or type(parameters['offset']) not in (int, float)
            or not -1.e6 <= parameters['offset'] <= 1.e6):
        raise ValueError('Enter a finite surface mirror plane offset.')
    return support_dependencies(parameters['support'])


def validate_independent_surface_mirror(feature, prefix):
    from UI.model.split_body_planes import root_surface_plane_allowed
    from UI.model.surface_construction_axis import SURFACE_PLANE

    support = feature.parameters.get('support')
    if isinstance(support, dict) and support.get('kind') == SURFACE_PLANE:
        identity, = surface_mirror_dependencies(feature.parameters)
        if identity == feature.input_id:
            raise ValueError('Use a different independent surface for the reflection plane.')
        if not all(root_surface_plane_allowed(prefix, key) for key in (feature.input_id, identity)):
            raise ValueError('Both surfaces for this mirror must belong to the root model.')


def _has_coincident_surface_area(original, mirrored):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.Standard import Standard_Failure
    from UI.model.native_face_pattern import _boolean

    a, b = original.bounding_box(), mirrored.bounding_box()
    if any(max(low, other) - min(high, upper) > 1.e-7
           for low, high, other, upper in zip(a.min, a.max, b.min, b.max, strict=True)):
        return False
    try:
        common = _boolean(BRepAlgoAPI_Common, original, mirrored)
        if common is None:
            return False
        properties = GProp_GProps()
        BRepGProp.SurfaceProperties_s(common.wrapped, properties)
        area = properties.Mass()
    except (ValueError, RuntimeError, Standard_Failure) as exc:
        raise ValueError('Could not verify that the mirrored surface has no coincident area.') from exc
    if not math.isfinite(area):
        raise ValueError('Could not verify that the mirrored surface has no coincident area.')
    return area > max(1.e-8, original.area * 1.e-9)


def surface_mirror(source, parameters, results, names):
    from UI.model.entity_mirror import resolve_mirror_plane
    from UI.model.surface_body import SurfaceBody
    from UI.model.surface_construction_axis import SURFACE_PLANE

    surface_mirror_dependencies(parameters)
    if not isinstance(source, SurfaceBody):
        raise ValueError('Choose one exact surface face to mirror.')
    plane = resolve_mirror_plane(parameters['support'], parameters['offset'], results, names, float)
    shape = source.face.mirror(plane)
    if (not isinstance(shape, cad.Face) or not shape.is_valid or shape.geom_type != source.face.geom_type
            or len(shape.edges()) != len(source.face.edges())
            or len(shape.inner_wires()) != len(source.face.inner_wires())
            or not math.isclose(shape.area, source.face.area, rel_tol=1.e-8, abs_tol=1.e-8)):
        raise ValueError('Could not reflect the exact trimmed surface.')
    if parameters['support']['kind'] == SURFACE_PLANE and _has_coincident_surface_area(source.face, shape):
        raise ValueError('The reflection would duplicate an area of the original surface.')
    return SurfaceBody(shape, SURFACE_MIRROR_KIND)
