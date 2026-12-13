"""Miter supported chamfer planes by intersecting their planar cuts."""
from math import isclose, radians, tan

import build123d as cad

from UI.model.asymmetric_fillet import orthogonal_edge_band
from UI.model.surface_operations import _validate


_UNSUPPORTED = ('Miter requires straight convex edges between perpendicular planar faces '
                'with fully supported bands and square ends.')


def miter_chamfer(shape, groups, reference_faces):
    """Use one exact planar wedge per chosen edge, with no corner patch.

    All wedges are computed on the original stock before any are subtracted.
    The clip planes meet directly at shared corners, even for different
    distances in distinct sets.
    """
    originals = list(shape.solids())
    cutters = [[] for _ in originals]
    for group in groups:
        for index, picked_face in group.picks:
            faces = reference_faces.get(index, ())
            if group.mode == 'equal':
                if not faces:
                    raise ValueError(_UNSUPPORTED)
                side = faces[0]
                first = second = group.distance
            else:
                side = picked_face
                first = group.distance
                second = group.second if group.mode == 'two' else first * tan(radians(group.angle))
                if group.mode == 'two' and group.flip:
                    first, second = second, first
            solid, start, x, y, z, length = orthogonal_edge_band(shape, index, side, first, second,
                                                                reason=_UNSUPPORTED)
            triangle = cad.Face(cad.Wire.make_polygon([start, start + x * first, start + y * second], close=True))
            tool = _validate(cad.Solid.extrude(triangle, z * length))
            if not isclose(tool.volume, length * first * second / 2., rel_tol=5e-8):
                raise ValueError('Miter could not form an exact distance/angle bevel.')
            owner = next(i for i, original in enumerate(originals) if original.is_same(solid))
            cutters[owner].append(tool)
    output = []
    for solid, tools in zip(originals, cutters):
        if not tools:
            output.append(solid)
            continue
        result = solid.cut(*tools)
        if not isinstance(result, cad.Shape) or len(result.solids()) != 1 or result.volume >= solid.volume - 1e-8:
            raise ValueError('Miter must leave exactly one solid with the selected bevels.')
        output.append(_validate(result.solids()[0]))
    return _validate(cad.Part(output))
