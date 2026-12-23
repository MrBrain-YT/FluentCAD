"""Exact mitered walls of straight, closed convex Surface Extrude shells."""
from dataclasses import dataclass
import math

import build123d as cad

AXIAL_WALL_KIND = 'thicken_axial_surface_shell'
AXIAL_WALL_ARCHIVE = 471
_WALL_MODES = ('outward', 'inward', 'symmetric')
_TOL = 1.e-7
_AREA_TOL = 1.e-8


@dataclass(frozen=True)
class AxialPolygon:
    rim: tuple
    travel: tuple

    def moved(self, placement):
        def locate(point):
            return cad.Vertex(*point).moved(placement).center()

        start = locate(self.rim[0])
        end = locate(cad.Vector(*self.rim[0]) + cad.Vector(*self.travel))
        return AxialPolygon(tuple(tuple(locate(p)) for p in self.rim), tuple(end - start))


def axial_polygon_from_edges(edges, direction):
    if (len(edges) < 3 or any(edge.geom_type != cad.GeomType.LINE for edge in edges)
            or any((edge.end_point() - following.start_point()).length > _TOL
                   for edge, following in zip(edges, (*edges[1:], edges[0]), strict=True))):
        return None
    return AxialPolygon(tuple(tuple(edge.start_point()) for edge in edges), tuple(direction))


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _minus(a, b):
    return a[0] - b[0], a[1] - b[1]


def _pairs(vertices):
    return zip(vertices, (*vertices[1:], vertices[0]), strict=True)


def _area(vertices):
    return .5 * math.fsum(_cross(start, stop) for start, stop in _pairs(vertices))


def _convex_directions(vertices):
    result = []
    for i, (a, b) in enumerate(_pairs(vertices)):
        delta = _minus(b, a)
        length = math.hypot(*delta)
        if length < _TOL or any(_cross(delta, _minus(p, a)) <= _TOL * length for j, p in enumerate(vertices)
                                if j not in (i, (i + 1) % len(vertices))):
            raise ValueError('Thicken Extruded Shell needs a strictly convex straight-sided rim.')
        result.append((delta[0] / length, delta[1] / length))
    return tuple(result)


def axial_wall_section(body):
    """Revalidate authored provenance against actual native shell topology."""
    from UI.model.surface_body import SewnSurfaceBody

    source = getattr(body, 'axial_polygon', None)
    if (not isinstance(body, SewnSurfaceBody) or not isinstance(source, AxialPolygon)
            or body.shell.wrapped.Closed() or not body.shell.is_valid or not 3 <= len(source.rim) <= 24):
        raise ValueError('Thicken Extruded Shell needs a straight closed polygon extruded with constant travel.')
    vertices = tuple(cad.Vector(*point) for point in source.rim)
    travel = cad.Vector(*source.travel)
    if not _TOL <= travel.length <= 1.e8:
        raise ValueError('The exact shell travel is outside the supported range.')
    frame = cad.Plane(origin=vertices[0], x_dir=vertices[1] - vertices[0], z_dir=travel)
    native = tuple(body.shell.faces())
    if (len(native) != len(vertices) or len(body.free_edges) != 2 * len(vertices)
            or any(face.geom_type != cad.GeomType.PLANE or len(face.edges()) != 4 or face.inner_wires()
                   for face in native)):
        raise ValueError('The shell no longer has one exact extruded face for each rim segment.')
    expected = tuple(point for a in vertices for point in (a, a + travel))
    actual = tuple(v.center() for v in body.shell.vertices())
    if len(actual) != len(expected) or any(sum((a-p).length <= _TOL for a in actual) != 1 for p in expected):
        raise ValueError('The shell no longer has the original two matching polygon rims.')
    section = tuple(tuple(frame.to_local_coords(p))[:2] for p in vertices)
    if any(abs(frame.to_local_coords(p).Z) > _TOL for p in vertices):
        raise ValueError('The extruded shell generators do not share one exact start plane.')
    if _area(section) < 0.:
        section = tuple(reversed(section))
    return frame, travel, section, _convex_directions(section)


def _offset_polygon(section, directions, amount):
    if amount == 0.:
        return section
    offsets = [(p[0] + amount*d[1], p[1] - amount*d[0]) for p, d in zip(section, directions, strict=True)]
    corners = []
    for i, (current, tangent) in enumerate(zip(offsets, directions, strict=True)):
        previous, prior_tangent = offsets[i-1], directions[i-1]
        divisor = _cross(prior_tangent, tangent)
        if abs(divisor) <= 1.e-8:
            raise ValueError('A shell miter is too close to parallel.')
        station = _cross(_minus(current, previous), tangent) / divisor
        corner = (previous[0] + station * prior_tangent[0], previous[1] + station * prior_tangent[1])
        if not all(math.isfinite(c) and abs(c) <= 1.e8 for c in corner):
            raise ValueError('A shell miter exceeds the native surface wall range.')
        corners.append(corner)
    new_directions = _convex_directions(corners)
    if any(sum(a*b for a, b in zip(old, new, strict=True)) < 1. - 1.e-8
           for old, new in zip(directions, new_directions, strict=True)):
        raise ValueError('The shell wall consumes an edge or closes the hollow interior.')
    return tuple(corners)


def axial_wall_settings(settings):
    from UI.model.axial_concave_wall import CONCAVE_AXIAL_WALL_MODE
    from UI.model.axial_open_wall import OPEN_AXIAL_WALL_MODE
    from UI.model.axial_wall_boolean import axial_wall_operation

    if not isinstance(settings, dict):
        raise ValueError('Invalid exact shell wall settings.')
    default = {'base_id', 'thickness', 'side'}
    op, _ = axial_wall_operation(settings)
    if op != 'new_body':
        default |= {'operation', 'target_body'}
    custom_mode = settings.get('section') in (OPEN_AXIAL_WALL_MODE, CONCAVE_AXIAL_WALL_MODE)
    if (set(settings) != (default | {'section'} if custom_mode else default)
            or settings['side'] not in _WALL_MODES
            or (settings['base_id'] is not None and not isinstance(settings['base_id'], str))
            or type(settings['thickness']) not in (float, int, str)):
        raise ValueError('Invalid exact shell wall settings.')
    return settings['base_id'], settings['side']


def axial_wall_family(body):
    from UI.model.axial_concave_wall import CONCAVE_AXIAL_WALL_MODE, simple_closed_wall_section
    from UI.model.axial_open_wall import AxialOpenChain, OPEN_AXIAL_WALL_MODE, open_wall_section

    if isinstance(getattr(body, 'axial_polygon', None), AxialOpenChain):
        open_wall_section(body)
        return OPEN_AXIAL_WALL_MODE
    section = simple_closed_wall_section(body)
    if section[-1]:
        return CONCAVE_AXIAL_WALL_MODE
    axial_wall_section(body)
    return None


def thicken_axial_shell(body, thickness, side):
    if not math.isfinite(thickness) or not _TOL <= thickness <= 1.e7 or side not in _WALL_MODES:
        raise ValueError('Enter a positive finite shell wall thickness.')
    frame, travel, section, directions = axial_wall_section(body)
    inner_offset, outer_offset = {'inward': (-thickness, 0.), 'outward': (0., thickness),
                                  'symmetric': (-thickness*.5, thickness*.5)}[side]
    inner = _offset_polygon(section, directions, inner_offset)
    outer = _offset_polygon(section, directions, outer_offset)
    inner_area, outer_area = _area(inner), _area(outer)
    if (inner_area < _AREA_TOL or outer_area - inner_area < _AREA_TOL
            or any(_cross(_minus(b, a), _minus(point, a)) <= _TOL * math.hypot(*_minus(b, a))
                   for a, b in _pairs(outer) for point in inner)):
        raise ValueError('The shell wall consumes an edge or closes the hollow interior.')

    def wire(section):
        points = [frame.from_local_coords(cad.Vector(*p, 0.)) for p in section]
        return cad.Wire.make_polygon(points, close=True)

    ring = cad.Face(wire(outer), [wire(tuple(reversed(inner)))])
    solid = cad.Solid.extrude(ring, travel)
    expected_volume = (outer_area - inner_area) * travel.length
    if (not solid.is_valid or len(solid.solids()) != 1 or len(solid.faces()) != 2 * len(outer) + 2
            or not math.isclose(solid.volume, expected_volume, rel_tol=3.e-8, abs_tol=_AREA_TOL)
            or not math.isclose(ring.area, outer_area-inner_area, rel_tol=3.e-8, abs_tol=_AREA_TOL)):
        raise ValueError('Could not build a single exact hollow surface wall.')
    return solid
