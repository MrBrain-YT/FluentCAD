"""Linked reflection of one trimmed exact surface face."""

import math

import build123d as cad

SURFACE_MIRROR_KIND = 'surface_body_mirror'


def surface_mirror_dependencies(parameters):
    from UI.model.entity_mirror import support_dependencies

    if (not isinstance(parameters, dict) or set(parameters) != {'support', 'offset'}
            or type(parameters['offset']) not in (int, float)
            or not -1.e6 <= parameters['offset'] <= 1.e6):
        raise ValueError('Enter a finite surface mirror plane offset.')
    return support_dependencies(parameters['support'])


def surface_mirror(source, parameters, results, names):
    from UI.model.entity_mirror import resolve_mirror_plane
    from UI.model.surface_body import SurfaceBody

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
    return SurfaceBody(shape, SURFACE_MIRROR_KIND)
