"""One exact G1 elliptic round on a supported orthogonal solid edge."""
from math import isclose, isfinite, pi

import build123d as cad

from UI.model.full_round_cap import _covered, _patch
from UI.model.surface_operations import _positive, _validate


_UNSUPPORTED = ('Asymmetric Fillet needs a straight convex edge between perpendicular planar faces '
                'with a fully supported band and square ends.')


def _members(shape, edge_index, first_face):
    edges, faces = list(shape.edges()), list(shape.faces())
    if (type(edge_index) is not int or not 0 <= edge_index < len(edges)
            or type(first_face) is not int or not 0 <= first_face < len(faces)):
        raise ValueError('Select a valid straight edge and its first face.')
    edge, first = edges[edge_index], faces[first_face]
    owners = [solid for solid in shape.solids() if any(e.is_same(edge) for e in solid.edges())]
    if len(owners) != 1 or edge.geom_type != cad.GeomType.LINE:
        raise ValueError(_UNSUPPORTED)
    solid, = owners
    adjacent = [face for face in solid.faces() if any(e.is_same(edge) for e in face.edges())]
    if (len(adjacent) != 2 or not any(f.is_same(first) for f in adjacent)
            or any(face.geom_type != cad.GeomType.PLANE for face in adjacent)):
        raise ValueError(_UNSUPPORTED)
    second = next(f for f in adjacent if not f.is_same(first))
    return solid, edge, first, second


def _curvature_edge(start, x, y, size, weight):
    if not isfinite(weight) or not .25 <= weight <= 2.:
        raise ValueError('Tangency Weight must be between 0.25 and 2.')
    fraction = .08 + .12 * weight
    # The first and last three poles are collinear. Each end has a
    # nonzero first derivative and zero normal curvature (G2 to its plane).
    return cad.Edge.make_bezier(start + y * size, start + y * (size * (1. - fraction)),
                               start + y * (size * (1. - 2. * fraction)),
                               start + x * (size * (1. - 2. * fraction)),
                               start + x * (size * (1. - fraction)), start + x * size)


def asymmetric_fillet(shape, edge_index, first_face, first_size, second_size):
    return _edge_round(shape, edge_index, first_face, first_size, second_size)


def curvature_fillet(shape, edge_index, first_face, size, weight=1.):
    return _edge_round(shape, edge_index, first_face, size, size, weight=weight)


def orthogonal_edge_band(shape, edge_index, first_face, first_size, second_size, *, reason=_UNSUPPORTED):
    """Prove full native rectangular stock and planar supports around an edge."""
    try:
        solid, edge, first, second = _members(shape, edge_index, first_face)
    except ValueError as exc:
        raise ValueError(reason) from exc
    _positive(first_size, 'First setback')
    _positive(second_size, 'Second setback')
    x, y = -second.normal_at().normalized(), -first.normal_at().normalized()
    if abs(x.dot(y)) > 1e-8:
        raise ValueError(reason)
    z = x.cross(y).normalized()
    start, stop = sorted((cad.Vector(v) for v in edge.vertices()), key=lambda p: p.dot(z))
    length = (stop - start).dot(z)
    tolerance = max(1e-6, length * 1e-8)
    if length <= tolerance or abs(length - edge.length) > tolerance:
        raise ValueError(reason)
    depths = [(cad.Vector(vertex) - start).dot(z) for vertex in solid.vertices()]
    if min(depths) < -tolerance or max(depths) > length + tolerance:
        raise ValueError(reason)

    along_first = x * first_size
    along_second = y * second_size
    if (not _covered(first, _patch(start, stop, along_first), 2, length * first_size)
            or not _covered(second, _patch(start, stop, along_second), 2, length * second_size)):
        raise ValueError(reason)
    band = cad.Solid.make_box(first_size, second_size, length, cad.Plane(start, x_dir=x, z_dir=z))
    if not _covered(solid, band, 3, first_size * second_size * length):
        raise ValueError(reason)
    # Ends must be actual planar boundary faces. An extrema-only surface or
    # a taper at an end cannot be represented by this straight extrusion.
    for point, normal in ((start, -z), (stop, z)):
        end = cad.Face(cad.Wire.make_polygon(
            [point, point + along_first, point + along_first + along_second, point + along_second], close=True))
        if not any(face.geom_type == cad.GeomType.PLANE and face.normal_at().dot(normal) > 1 - 1e-8
                   and _covered(face, end, 2, first_size * second_size) for face in solid.faces()):
            raise ValueError(reason)

    return solid, start, x, y, z, length


def _edge_round(shape, edge_index, first_face, first_size, second_size, *, weight=None):

    solid, start, x, y, z, length = orthogonal_edge_band(
        shape, edge_index, first_face, first_size, second_size)
    along_first, along_second = x * first_size, y * second_size
    plane = cad.Plane(start + along_first + along_second, x_dir=x, z_dir=z)
    if weight is not None:
        profile = _curvature_edge(start, x, y, first_size, weight)
    elif first_size == second_size:
        profile = cad.Edge.make_circle(first_size, plane, start_angle=180, end_angle=270)
    else:
        profile = cad.Edge.make_ellipse(first_size, second_size, plane, start_angle=180, end_angle=270)
    corner = cad.Face(cad.Wire((cad.Edge.make_line(start, start + along_second), profile,
                                cad.Edge.make_line(start + along_first, start))))
    cutter = _validate(cad.Solid.extrude(corner, z * length))
    expected_loss = ((1. - pi / 4.) * first_size * second_size if weight is None else corner.area) * length
    if not isclose(cutter.volume, expected_loss, rel_tol=5e-8):
        raise ValueError('Fillet failed to form the exact section cut.')
    remaining = solid.cut(cutter)
    if not isinstance(remaining, cad.Shape) or len(remaining.solids()) != 1:
        raise ValueError('Fillet must preserve the original solid.')
    rounded = _validate(remaining)
    if not isclose(solid.volume - rounded.volume, expected_loss, rel_tol=5e-8):
        raise ValueError('Fillet could not retain the reviewed edge geometry.')
    return _validate(cad.Part([rounded.solids()[0] if member.is_same(solid) else member
                               for member in shape.solids()]))
