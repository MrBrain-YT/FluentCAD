"""One exact rim interval on a circular opening in finite elliptical material."""
from dataclasses import dataclass
import math

import numpy as np
from scipy.optimize import brentq
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.curve_spans import make_curve_edge
from UI.model.sketch_conic_round_closest import _det_product
from UI.model.sketch_intersection_groups import END_TOLERANCE, SectionGroup
from UI.model.sketch_spline_elliptic_closest import (
    _certify_boundary, _elliptic_source_spans, _EPS, _split, _strictly_positive, valid_elliptic_spline_witness,
)
from UI.model.sketch_spline_polygon_closest import _derivative, _evaluate
from UI.model.sketch_trimmed_round_closest import _curve_arc
from UI.model.variable_ring_loft import bernstein_product


PLANAR_SPLINE_ELLIPTIC_RIM_CLOSEST = 'closest_planar_elliptic_spline_circular_rim'
PLANAR_SPLINE_ELLIPTIC_RIM_ARCHIVE = 854
_RIM_ERROR = 'Could not certify one directed circular rim interval of the elliptical spline projection.'
_TOL = 1.e-7


@dataclass(frozen=True)
class CircularRimInterval:
    index: int
    left: float
    right: float
    arc: object


def _window(values, lo, hi):
    prefix, _ = _split(values, hi)
    return _split(prefix, lo / hi)[1]


def _crossings(level, margin):
    """Two simple interior roots bracketed by the unique strict minimum."""
    derivative = _derivative(level)
    if min(level[0], level[-1]) <= margin or derivative[0] >= -margin or derivative[-1] <= margin:
        raise ValueError(_RIM_ERROR)
    _strictly_positive(_derivative(derivative), margin, _RIM_ERROR)
    try:
        minimum = brentq(lambda t: float(_evaluate(derivative, t)), 0., 1., xtol=2.e-15)
        value = lambda t: float(_evaluate(level, t))
        if value(minimum) >= -margin:
            raise ValueError(_RIM_ERROR)
        lo = brentq(value, 0., minimum, xtol=2.e-15)
        hi = brentq(value, minimum, 1., xtol=2.e-15)
    except ValueError as exc:
        raise ValueError(_RIM_ERROR) from exc
    if (min(lo, hi - lo, 1. - hi) <= 1.e-8
            or float(_evaluate(derivative, lo)) >= -margin
            or float(_evaluate(derivative, hi)) <= margin):
        raise ValueError(_RIM_ERROR)
    return lo, hi


def _circle_cut(span, rim, index, world_direction):
    weights = np.array(span.weights)
    try:
        _certify_boundary(span.poles, weights, rim, opening=True)
    except ValueError:
        pass
    else:
        return None

    h, weights, level, margin = _circle_level(span, rim)
    lo, hi = _crossings(level, margin)
    a, b, sign = _angular_interval(h, weights, world_direction, rim, lo, hi, margin)
    if not all(abs(np.linalg.norm(end) - 1.) * rim.major <= _TOL for end in (a, b)):
        raise ValueError(_RIM_ERROR)
    arc = _directed_circle_piece(rim, a, b, sign)
    return CircularRimInterval(index, lo, hi, arc)


def _circle_level(span, rim):
    weights = np.array(span.weights)
    radius = rim.major
    normalized = np.array([rim.xy(p) for p in span.poles]) / radius
    h = normalized * weights[:, None]
    u2, v2 = (np.array(bernstein_product(axis, axis)) for axis in h.T)
    w2 = np.array(bernstein_product(weights, weights))
    margin = 1024. * _EPS * max(1., float(np.max(np.abs(u2) + np.abs(v2) + w2)))
    return h, weights, u2 + v2 - w2, margin



def _angular_interval(h, weights, world_direction, rim, lo, hi, margin):
    # In the open half-plane on one side of the directed chord through the
    # hole centre, an angularly monotone rim arc shorter than pi can also
    # be certified monotone in the whole chain's station.
    direction = np.array([rim.axes.x.dot(world_direction), rim.axes.y.dot(world_direction)])
    side = direction[0] * h[:, 1] - direction[1] * h[:, 0]
    middle = float(_evaluate(side, (lo + hi) * .5))
    sign = math.copysign(1., middle)
    _strictly_positive(sign * _window(side, lo, hi), margin, _RIM_ERROR)
    speed = _det_product(h, (len(h) - 1) * np.diff(h, axis=0))
    _strictly_positive(-sign * _window(speed, lo, hi), margin, _RIM_ERROR)
    a, b = [np.asarray(_evaluate(h, t)) / float(_evaluate(weights, t)) for t in (lo, hi)]
    return a, b, -sign


def _directed_circle_piece(rim, a, b, direction):
    radius = rim.major
    start = math.atan2(a[1], a[0])
    sweep = math.atan2(a[0] * b[1] - a[1] * b[0], a @ b)
    if direction * sweep <= _TOL / radius or abs(sweep) >= math.pi - 1.e-9:
        raise ValueError(_RIM_ERROR)
    return _curve_arc(rim.axes.center, rim.axes.x, rim.axes.y, radius, start, sweep, _TOL)

def _trim(span, lo, hi):
    bezier = BRepAdaptor_Curve(span.edge().wrapped).Bezier()
    bezier.Segment(lo, hi)
    return make_curve_edge(bezier)


def elliptic_spline_circular_rim_projection(source, face):
    """Preserve exact projected Béziers and one exact circular inner rim arc.

    This narrower construction needs one simple crossing pair on one native
    span. Outer ellipse crossings, contacts, elliptic hole crossings and
    crossings needing more than one rim interval remain unsupported.
    """
    frame, spans, direction = _elliptic_source_spans(source, face)
    world_direction = frame.axes.x * float(direction[0]) + frame.axes.y * float(direction[1])
    pieces = []
    roles = []
    visited = None
    for span_number, span in enumerate(spans, 1):
        interval = None
        for index, opening in enumerate(frame.openings, 1):
            if opening.major != opening.minor:
                _certify_boundary(span.poles, np.asarray(span.weights), opening, opening=True)
                continue
            cut = _circle_cut(span, opening, index, world_direction)
            if cut is not None:
                if visited is not None or interval is not None:
                    raise ValueError('This elliptical spline mode supports one crossed circular opening interval.')
                interval = cut
        if interval is None:
            pieces.append(span.edge())
            roles.append('projected')
            continue
        visited = (span_number, interval.index)
        pieces.extend((_trim(span, 0., interval.left), interval.arc, _trim(span, interval.right, 1.)))
        roles.extend(('projected', f'opening:{interval.index}', 'projected'))
    if visited is None:
        raise ValueError('The spline must cross a circular opening in the elliptical face.')
    if (any(not piece.is_valid or piece.length <= END_TOLERANCE for piece in pieces)
            or any((previous.position_at(1.) - current.position_at(0.)).length > END_TOLERANCE
                   for previous, current in zip(pieces, pieces[1:]))
            or any((edge.position_at(1.) - edge.position_at(0.)).dot(world_direction) <= END_TOLERANCE
                   for edge in pieces)):
        raise ValueError(_RIM_ERROR)
    group = SectionGroup(tuple((f'section:1:{i}', edge) for i, edge in enumerate(pieces, 1)),
                         ((False, tuple(edge.geom_type.name for edge in pieces)),))
    active_span, active_opening = visited
    witness = {'degrees': [len(span.weights) - 1 for span in spans],
               'openings': ['circle' if edge.major == edge.minor else 'ellipse' for edge in frame.openings],
               'span': active_span, 'opening': active_opening}
    return group, roles, witness


def elliptic_spline_with_circular_rim(source, face):
    group, roles, _ = elliptic_spline_circular_rim_projection(source, face)
    return group, tuple(roles)


def valid_elliptic_spline_rim_witness(topology, witness, roles):
    if (len(topology) != 1 or topology[0]['closed'] or not isinstance(witness, dict)
            or set(witness) != {'span', 'opening', 'degrees', 'openings'}):
        return False
    degrees, openings = witness['degrees'], witness['openings']
    span, opening = witness['span'], witness['opening']
    if (not isinstance(degrees, list) or not 1 <= len(degrees) <= 16
            or not isinstance(openings, list)
            or type(span) is not int or not 1 <= span <= len(degrees)
            or type(opening) is not int or not 1 <= opening <= len(openings)
            or openings[opening - 1] != 'circle'
            or not valid_elliptic_spline_witness([{'closed': False, 'types': ['BEZIER'] * len(degrees)}],
                                                {'degrees': degrees, 'openings': openings})):
        return False
    expected = ['BEZIER'] * span + ['CIRCLE'] + ['BEZIER'] * (len(degrees) - span + 1)
    expected_roles = ['projected'] * span + [f'opening:{opening}'] + ['projected'] * (len(degrees) - span + 1)
    return topology[0]['types'] == expected and roles == expected_roles
