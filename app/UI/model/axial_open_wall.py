"""Exact capped walls of an open straight extrusion path with mitered folds."""
from dataclasses import dataclass
import math

import build123d as cad

from UI.model.axial_surface_wall import _AREA_TOL, _TOL, _area, _cross, _minus, _pairs

OPEN_AXIAL_WALL_ARCHIVE = 472
OPEN_AXIAL_WALL_MODE = 'open_chain'


@dataclass(frozen=True)
class AxialOpenChain:
    rim: tuple
    travel: tuple
    nominal: tuple

    def moved(self, placement):
        def locate(point):
            return cad.Vertex(*point).moved(placement).center()

        origin = cad.Vector(*self.rim[0])
        shifted = locate(origin)
        return AxialOpenChain(tuple(tuple(locate(p)) for p in self.rim),
                              tuple(locate(origin + cad.Vector(*self.travel)) - shifted),
                              tuple(locate(origin + cad.Vector(*self.nominal)) - shifted))


def axial_open_chain_from_edges(edges, direction, normal):
    if (not 2 <= len(edges) <= 24 or any(edge.geom_type != cad.GeomType.LINE for edge in edges)
            or any((a.end_point() - b.start_point()).length > _TOL for a, b in zip(edges, edges[1:]))):
        return None
    return AxialOpenChain(tuple(tuple(edge.start_point()) for edge in edges) + (tuple(edges[-1].end_point()),),
                          tuple(direction), tuple(normal))


def open_wall_section(body):
    from UI.model.surface_body import SewnSurfaceBody

    source = getattr(body, 'axial_polygon', None)
    reason = 'Thicken Extruded Shell needs a straight open chain extruded with constant travel.'
    if (not isinstance(body, SewnSurfaceBody) or not isinstance(source, AxialOpenChain)
            or body.shell.wrapped.Closed() or not body.shell.is_valid or not 3 <= len(source.rim) <= 25):
        raise ValueError(reason)
    vertices = tuple(cad.Vector(*point) for point in source.rim)
    travel, reference = cad.Vector(*source.travel), cad.Vector(*source.nominal)
    if (not _TOL <= travel.length <= 1.e8 or not .999999 <= reference.length <= 1.000001
            or travel.normalized().cross(reference).length > 1.e-8):
        raise ValueError(reason)
    frame = cad.Plane(origin=vertices[0], x_dir=vertices[1] - vertices[0], z_dir=reference)
    witnesses = tuple(v.center() for v in body.shell.vertices())
    native_faces = tuple(body.shell.faces())
    points = len(vertices)
    if (len(native_faces) != points - 1 or len(body.free_edges) != 2*points or len(witnesses) != 2*points
            or any(face.geom_type != cad.GeomType.PLANE or face.inner_wires() or len(face.edges()) != 4
                   for face in native_faces)):
        raise ValueError(reason)
    # Check complete source-to-face incidence rather than just the overall box:
    # every authored segment and its two extended generators must occur together.
    mapped = set()
    for first, second in zip(vertices, vertices[1:]):
        corners = (first, second, first + travel, second + travel)
        matches = [i for i, face in enumerate(native_faces) if all(
            sum((native.center()-p).length <= _TOL for native in face.vertices()) == 1 for p in corners)]
        if len(matches) != 1 or matches[0] in mapped:
            raise ValueError(reason)
        mapped.add(matches[0])
    if any(abs(frame.to_local_coords(point).Z) > _TOL for point in vertices):
        raise ValueError(reason)
    points = tuple(tuple(frame.to_local_coords(p))[:2] for p in vertices)
    tangents = []
    for a, b in zip(points, points[1:]):
        d = _minus(b, a)
        length = math.hypot(*d)
        if length <= _TOL:
            raise ValueError(reason)
        tangents.append((d[0]/length, d[1]/length))
    if any(abs(_cross(a, b)) <= 1.e-8 for a, b in zip(tangents, tangents[1:])):
        raise ValueError('Open shell miters require distinct, nonparallel adjacent directions.')
    return frame, travel, points, tuple(tangents)


def _shift_point(point, tangent, offset):
    return point[0] + offset * tangent[1], point[1] - offset * tangent[0]


def _shift_chain(points, tangents, offset):
    if not offset:
        return points
    out = [_shift_point(points[0], tangents[0], offset)]
    for vertex, previous, following in zip(points[1:-1], tangents[:-1], tangents[1:], strict=True):
        start, stop = _shift_point(vertex, previous, offset), _shift_point(vertex, following, offset)
        distance = _cross(_minus(stop, start), following) / _cross(previous, following)
        out.append((start[0] + previous[0]*distance, start[1] + previous[1]*distance))
    out.append(_shift_point(points[-1], tangents[-1], offset))
    if not all(math.isfinite(coord) and abs(coord) <= 1.e8 for p in out for coord in p):
        raise ValueError('A shell miter exceeds the native surface wall range.')
    return tuple(out)


def _touches(first, second):
    a, b = first
    c, d = second
    if any(max(a[k], b[k]) < min(c[k], d[k]) - _TOL or max(c[k], d[k]) < min(a[k], b[k]) - _TOL
           for k in (0, 1)):
        return False
    ab, cd = _minus(b, a), _minus(d, c)
    values = (_cross(ab, _minus(c, a)), _cross(ab, _minus(d, a)),
              _cross(cd, _minus(a, c)), _cross(cd, _minus(b, c)))
    for (low, high), length in ((sorted(values[:2]), math.hypot(*ab)), (sorted(values[2:]), math.hypot(*cd))):
        if low > length*_TOL or high < -length*_TOL:
            return False
    return True


def _assert_simple(boundary):
    edges = tuple(_pairs(boundary))
    size = len(edges)
    for first, a in enumerate(edges):
        for second, b in enumerate(edges[first+2:], first+2):
            if (first, second) != (0, size-1) and _touches(a, b):
                raise ValueError('The open shell wall crosses itself or closes a narrow gap.')


def thicken_open_axial_shell(body, thickness, side):
    if not math.isfinite(thickness) or not _TOL <= thickness <= 1.e7 or side not in ('inward', 'outward', 'symmetric'):
        raise ValueError('Enter a positive finite shell wall thickness.')
    frame, travel, points, tangents = open_wall_section(body)
    low, high = {'inward': (-thickness, 0.), 'outward': (0., thickness),
                 'symmetric': (-.5*thickness, .5*thickness)}[side]
    first, second = _shift_chain(points, tangents, low), _shift_chain(points, tangents, high)
    widths = []
    for left, right, certain in zip(zip(first, first[1:]), zip(second, second[1:]), tangents, strict=True):
        along = [math.fsum(x*y for x, y in zip(_minus(b, a), certain, strict=True)) for a, b in (left, right)]
        if min(along) <= _TOL:
            raise ValueError('The open shell wall consumes an edge at a miter.')
        widths.append(sum(along) * .5)
    outline = first + tuple(reversed(second))
    _assert_simple(outline)
    projected_area = thickness * math.fsum(widths)
    if not math.isclose(abs(_area(outline)), projected_area, rel_tol=3.e-8, abs_tol=_AREA_TOL):
        raise ValueError('The open shell wall area does not agree with its mitered strips.')
    bound = cad.Wire.make_polygon([frame.from_local_coords(cad.Vector(*point, 0.)) for point in outline], close=True)
    section = cad.Face(bound)
    wall = cad.Solid.extrude(section, travel)
    if (not wall.is_valid or len(wall.solids()) != 1 or len(wall.faces()) != len(outline) + 2
            or not math.isclose(section.area, projected_area, rel_tol=3.e-8, abs_tol=_AREA_TOL)
            or not math.isclose(wall.volume, projected_area * travel.length, rel_tol=3.e-8, abs_tol=_AREA_TOL)):
        raise ValueError('Could not build one exact open-chain wall with flat end caps.')
    return wall
