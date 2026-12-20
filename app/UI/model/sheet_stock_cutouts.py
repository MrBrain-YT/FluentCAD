"""Recognize complete native circles, rectangles, and obrounds in rectangular stock."""
from dataclasses import dataclass
from math import atan2, degrees, hypot, isclose, pi, remainder

import build123d as cad

from UI.model.sheet_edge_flange import existing_base_cutouts

# A separate finite budget from later Unfold operations, keeping drawing and
# DXF output bounded and the native overlap checks responsive.
MAX_STOCK_CUTOUTS = 32


@dataclass(frozen=True)
class StockCutouts:
    circles: tuple
    rectangles: tuple
    slots: tuple

    def records(self):
        for x, y, radius in self.circles:
            yield dict(x=x, y=y, diameter=2.*radius)
        for x, y, width, height, angle in self.rectangles:
            yield dict(x=x, y=y, width_x=width, width_y=height, angle=remainder(angle, 360.))
        for x, y, length, width, angle in self.slots:
            yield dict(x=x, y=y, slot_length=length, slot_width=width, angle=remainder(angle, 360.))


def _map_point(point, bounds, axis):
    x0, _, y0, _ = bounds
    return (point.X - x0, point.Y - y0) if axis == 0 else (point.Y - y0, point.X - x0)


def _distance(a, b):
    return hypot(a[0] - b[0], a[1] - b[1])


def _endpoints(edge, bounds, axis):
    return tuple(_map_point(edge.position_at(t), bounds, axis) for t in (0., 1.))


def _pair_matches(pair, target, tolerance):
    return (max(_distance(a, b) for a, b in zip(pair, target, strict=True)) <= tolerance
            or max(_distance(a, b) for a, b in zip(pair, reversed(target), strict=True)) <= tolerance)


def native_obround(sketch, wire, bounds, axis):
    translated = sketch.plane.to_local_coords(wire)
    arcs = [edge for edge in translated.edges() if edge.geom_type == cad.GeomType.CIRCLE]
    lines = [edge for edge in translated.edges() if edge.geom_type == cad.GeomType.LINE]
    invalid = 'Existing cutouts must be complete circles, rectangles, or straight obround slots.'
    if len(arcs) != 2 or len(lines) != 2 or len(translated.edges()) != 4:
        raise ValueError(invalid)
    center_a, center_b = (_map_point(edge.arc_center, bounds, axis) for edge in arcs)
    length = _distance(center_a, center_b)
    r = arcs[0].radius
    tolerance = max(1.e-7, 1.e-9 * max(length, r))
    if (length <= tolerance or r <= tolerance or abs(r - arcs[1].radius) > tolerance
            or any(abs(edge.length - pi*r) > tolerance for edge in arcs)
            or any(abs(edge.length - length) > tolerance for edge in lines)):
        raise ValueError(invalid)
    dx, dy = (b-a for a,b in zip(center_a, center_b, strict=True))
    ux, uy = dx / length, dy / length
    nx, ny = -uy, ux

    def shift(point, along, cross):
        return point[0] + ux*along + nx*cross, point[1] + uy*along + ny*cross

    ends = {}
    for edge, center, outward in zip(arcs, (center_a, center_b), (-r, r), strict=True):
        pair = tuple(shift(center, 0., sign*r) for sign in (-1, 1))
        middle = _map_point(edge.position_at(.5), bounds, axis)
        if (not _pair_matches(_endpoints(edge, bounds, axis), pair, tolerance)
                or _distance(middle, shift(center, outward, 0.)) > tolerance):
            raise ValueError(invalid)
        ends[center] = pair
    sides = tuple(zip(ends[center_a], ends[center_b], strict=True))
    if not any(all(_pair_matches(_endpoints(line, bounds, axis), target, tolerance)
                       for line, target in zip(lines, order, strict=True))
                   for order in (sides, tuple(reversed(sides)))):
        raise ValueError(invalid)
    if not isclose(cad.Face(translated).area, pi*r*r + 2.*r*length, rel_tol=1.e-7, abs_tol=1.e-10):
        raise ValueError(invalid)
    x, y = ((a+b)*.5 for a,b in zip(center_a, center_b, strict=True))
    return x, y, length + 2.*r, 2.*r, degrees(atan2(uy, ux))


def classify_stock_cutouts(sketch, profile, bounds, axis):
    if type(axis) is not int or axis not in (0, 1):
        raise ValueError('Choose the stock direction before locating its cutouts.')
    wires = tuple(profile.inner_wires())
    if len(wires) > MAX_STOCK_CUTOUTS:
        raise ValueError('Parallel bends support at most 32 existing stock cutouts.')
    slots, standard = [], []
    for wire in wires:
        types = tuple(edge.geom_type for edge in wire.edges())
        if len(types) == 4 and types.count(cad.GeomType.CIRCLE) == 2:
            slots.append(native_obround(sketch, wire, bounds, axis))
        else:
            standard.append(wire)
    circles, rectangles, _ = existing_base_cutouts(sketch, profile, bounds,
                                                  ('x-max', 'y-max')[axis], wires=standard)
    return StockCutouts(circles, rectangles, tuple(sorted(slots)))
