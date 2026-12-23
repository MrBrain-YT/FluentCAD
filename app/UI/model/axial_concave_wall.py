"""Miter a closed non-convex straight extrusion without filling its recesses."""
import math

import build123d as cad

from UI.model.axial_open_wall import _assert_simple, _shift_point, _touches
from UI.model.axial_surface_range import native_axial_range_source
from UI.model.axial_surface_wall import _AREA_TOL, _TOL, _area, _cross, _minus, _pairs

CONCAVE_AXIAL_WALL_ARCHIVE = 474
CONCAVE_AXIAL_WALL_MODE = 'simple_closed_chain'


def simple_closed_wall_section(body):
    _source, closed, points, travel, _slots = native_axial_range_source(body)
    if not closed or len(points) < 3:
        raise ValueError('A mitered hollow wall needs a closed polygonal shell.')
    basis = cad.Plane(origin=points[0], x_dir=points[1]-points[0], z_dir=travel)
    local = tuple(basis.to_local_coords(point) for point in points)
    if any(abs(point.Z) > _TOL for point in local):
        raise ValueError('The extruded shell generators do not share one exact start plane.')
    section = tuple((point.X, point.Y) for point in local)
    if _area(section) < 0.:
        section = tuple(reversed(section))
    turns, directions = [], []
    for a, b in _pairs(section):
        delta = _minus(b, a)
        length = math.hypot(*delta)
        if length <= _TOL:
            raise ValueError('A shell miter needs two finite non-zero edges.')
        directions.append((delta[0]/length, delta[1]/length))
    for i, line in enumerate(directions):
        turn = _cross(directions[i-1], line)
        if abs(turn) <= 1.e-8:
            raise ValueError('A shell miter is too close to parallel.')
        turns.append(turn)
    if _area(section) <= _AREA_TOL:
        raise ValueError('A mitered hollow wall needs a closed polygonal shell.')
    _assert_simple(section)
    return basis, travel, section, tuple(directions), any(turn < 0. for turn in turns)


def _miter_closed(rim, directions, distance):
    if not distance:
        return rim
    output = []
    for i, point in enumerate(rim):
        first, second = directions[i-1], directions[i]
        a, b = _shift_point(point, first, distance), _shift_point(point, second, distance)
        t = _cross(_minus(b, a), second) / _cross(first, second)
        result = a[0]+t*first[0], a[1]+t*first[1]
        if not all(math.isfinite(value) and abs(value) <= 1.e8 for value in result):
            raise ValueError('A shell miter exceeds the native surface wall range.')
        output.append(result)
    if any(math.fsum(x*y for x, y in zip(_minus(b, a), d, strict=True)) <= _TOL
           for (a, b), d in zip(_pairs(output), directions, strict=True)):
        raise ValueError('The shell wall consumes an edge or closes the hollow interior.')
    try:
        _assert_simple(output)
    except ValueError as error:
        raise ValueError('A concave miter overlaps another wall or closes the cavity.') from error
    return tuple(output)


def _inside(point, outline):
    """Parity classification after independently excluding boundary contacts."""
    inside = False
    x, y = point
    for (a, b), (c, d) in _pairs(outline):
        if (b > y) != (d > y) and a + (y-b)*(c-a)/(d-b) > x:
            inside = not inside
    return inside


def thicken_simple_closed_shell(body, thickness, side):
    modes = {'inward': (-1., 0.), 'outward': (0., 1.), 'symmetric': (-.5, .5)}
    if not math.isfinite(thickness) or not _TOL <= thickness <= 1.e7 or side not in modes:
        raise ValueError('Enter a positive finite shell wall thickness.')
    frame, travel, section, directions, _ = simple_closed_wall_section(body)
    low, high = modes[side]
    inner = _miter_closed(section, directions, thickness * low)
    outer = _miter_closed(section, directions, thickness * high)
    if (any(_touches(a, b) for a in _pairs(inner) for b in _pairs(outer))
            or any(not _inside(point, outer) for point in inner)):
        raise ValueError('The inner rim crosses the outer rim or no longer bounds a cavity.')
    inner_area, outer_area = _area(inner), _area(outer)
    if inner_area <= _AREA_TOL or outer_area - inner_area <= _AREA_TOL:
        raise ValueError('The shell wall consumes an edge or closes the hollow interior.')
    # The signed offset areas are verified both by a boundary-area sum
    # and by the per-edge trapezoid sums. Checking until no loops cross
    # is essential; signed areas alone can appear valid after a fold.
    expected = thickness * .5 * math.fsum(math.hypot(*_minus(b, a)) for rim in (inner, outer)
                                           for a, b in _pairs(rim))
    if not math.isclose(outer_area-inner_area, expected, rel_tol=3.e-8, abs_tol=_AREA_TOL):
        raise ValueError('The concave shell wall failed its independent section-area check.')

    def wire(points):
        return cad.Wire.make_polygon([frame.from_local_coords(cad.Vector(*p, 0.)) for p in points], close=True)

    face = cad.Face(wire(outer), [wire(tuple(reversed(inner)))])
    solid = cad.Solid.extrude(face, travel)
    if (not face.is_valid or len(face.inner_wires()) != 1 or not solid.is_valid
            or len(solid.solids()) != 1 or len(solid.faces()) != len(outer)+len(inner)+2
            or not math.isclose(face.area, expected, rel_tol=3.e-8, abs_tol=_AREA_TOL)
            or not math.isclose(solid.volume, expected * travel.length, rel_tol=3.e-8, abs_tol=_AREA_TOL)):
        raise ValueError('Could not build a single exact hollow surface wall.')
    return solid
