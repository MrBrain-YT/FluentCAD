"""One reviewed exact circular or elliptical continuation to a finite line."""

from dataclasses import dataclass
import math

import build123d as cad

from UI.model.conic_spline_point import _within_conic_trim
from UI.model.curve_spans import make_curve_edge, native_curve
from UI.model.extended_line_point import (
    MAX_EXTENSION, ExtendedLineReview, StraightExtension, pinned_extension_edges,
)


POINT_EXTENDED_ARC_LINE = 'point_extended_arc_finite_line'
EXTENDED_ARC_LINE_ARCHIVE = 604
MAX_TURN = math.radians(120.)
_ARCS = frozenset((cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE))
_UNSTABLE = 'The selected arc has no unambiguous bounded continuation to the finite straight edge.'


@dataclass(frozen=True)
class ArcExtension:
    path: cad.Edge
    travel: float
    endpoint: str
    degrees: float


def _continuation_options(arc, curve, lo, hi, angle, point, tolerance):
    # The intervals are defined in the native conic parameter. The names
    # refer to the authored directed edge rather than to increasing u.
    backward, forward = (lo - angle) % math.tau, (angle - hi) % math.tau
    for side, turn in (('low', backward), ('high', forward)):
        if not 1.e-9 < turn <= MAX_TURN + 1.e-10:
            continue
        low = side == 'low'
        which = 'start' if low == arc.is_forward else 'end'
        bounds = (lo - turn, lo) if low else (hi, hi + turn)
        exact = make_curve_edge(curve, *bounds)
        endpoints = (exact.position_at(0.), exact.position_at(1.))
        connection = arc.position_at(0. if which == 'start' else 1.)
        if not (exact.geom_type == arc.geom_type and exact.is_valid
                and math.isfinite(exact.length) and tolerance < exact.length <= MAX_EXTENSION
                and any((a - connection).length <= tolerance and (b - point).length <= tolerance
                        for a, b in (endpoints, endpoints[::-1]))):
            raise ValueError(_UNSTABLE)
        yield ArcExtension(exact, -exact.length if which == 'start' else exact.length,
                           which, math.degrees(turn))


def review_extended_arc_line(first, second, *, expected_endpoint=None):
    from UI.model.construction_geometry import _conic_curve_and_frame, point_through_line_and_conic

    if not all(isinstance(edge, cad.Edge) and edge.is_valid for edge in (first, second)):
        raise ValueError('Select one trimmed circular or elliptical arc and one straight edge.')
    arc, line = (second, first) if first.geom_type == cad.GeomType.LINE else (first, second)
    if arc.geom_type not in _ARCS or line.geom_type != cad.GeomType.LINE or len(line.vertices()) != 2 or arc.is_closed:
        raise ValueError('Select one trimmed circular or elliptical arc and one straight edge.')
    support, lo, hi = native_curve(arc)
    _, frame, major, minor = _conic_curve_and_frame(arc)
    if (not all(math.isfinite(value) for value in (lo, hi, major, minor)) or abs(lo) > 1.e4 or abs(hi) > 1.e4
            or not 1.e-8 < hi - lo < math.tau - 1.e-8 or minor < 1.e-5 or not support.IsPeriodic()):
        raise ValueError(_UNSTABLE)
    full = make_curve_edge(support, 0., math.tau)
    # This operation always keeps the line finite. The analytic full support
    # can yield zero, one or two points on it; never choose the nearer hit.
    point = point_through_line_and_conic(line, full)
    center = cad.Vector(frame.Location().Coord())
    x, y = (cad.Vector(direction.Coord()) for direction in (frame.XDirection(), frame.YDirection()))
    local = point - center
    angle = math.atan2(local.dot(y) / minor, local.dot(x) / major)
    start, end = line.position_at(0.), line.position_at(1.)
    direction = (end - start).normalized()
    tangent = (-major * math.sin(angle) * x + minor * math.cos(angle) * y).normalized()
    if tangent.cross(direction).length <= 1.e-6:
        raise ValueError(_UNSTABLE)
    scale = max(abs(value) for vector in (start, end, center, point) for value in vector)
    tolerance = max(1.e-7, 48. * math.ulp(scale))
    if (tolerance > 1.e-4 or _within_conic_trim(angle, lo, hi)
            or arc.distance_to(cad.Vertex(point)) <= tolerance):
        raise ValueError('Both finite edges already meet. Use Point Through Two Edges.'
                         if tolerance <= 1.e-4 else _UNSTABLE)
    options = sorted(_continuation_options(arc, support, lo, hi, angle, point, tolerance),
                     key=lambda item: abs(item.travel))
    if not options or (len(options) == 2 and
                       abs(abs(options[0].travel) - abs(options[1].travel)) <= tolerance):
        raise ValueError(_UNSTABLE)
    extension = options[0]
    if expected_endpoint is not None and extension.endpoint != expected_endpoint:
        raise ValueError('The arc would now extend from its other end. Review the point again.')
    finite = StraightExtension(start, end, 0.)
    return (ExtendedLineReview(point, (extension, finite), finite_only=(1,)) if arc is first else
            ExtendedLineReview(point, (finite, extension), finite_only=(0,)))


def build_extended_arc_line_point(kind, params, results, names):
    if (kind != 'datum_point' or set(params) != {'method', 'references', 'extend_edges', 'arc_endpoint'}
            or params['arc_endpoint'] not in ('start', 'end')):
        raise ValueError('Invalid extended-edge point recipe.')
    edges = pinned_extension_edges(params['references'], results, names)
    review = review_extended_arc_line(*edges, expected_endpoint=params['arc_endpoint'])
    return review.authorize(params['extend_edges'])
