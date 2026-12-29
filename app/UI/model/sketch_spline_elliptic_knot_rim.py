"""Exact circular nearest interval spanning a genuine inner source spline knot."""
from dataclasses import dataclass

import build123d as cad
import numpy as np
from scipy.optimize import brentq

from UI.model.sketch_intersection_groups import END_TOLERANCE, SectionGroup
from UI.model.sketch_spline_elliptic_circular_rim import _angular_interval, _circle_level, _directed_circle_piece, _trim
from UI.model.sketch_spline_elliptic_closest import _certify_boundary, _elliptic_source_spans, _strictly_positive, valid_elliptic_spline_witness
from UI.model.sketch_spline_polygon_closest import _derivative, _evaluate


PLANAR_SPLINE_ELLIPTIC_KNOT_RIM_CLOSEST = 'closest_planar_elliptic_spline_knot_rim'
PLANAR_SPLINE_ELLIPTIC_KNOT_RIM_ARCHIVE = 855
_KNOT_ERROR = 'Could not certify one circular opening interval across an original spline knot.'
_TOL = 1.e-7


@dataclass(frozen=True)
class _Crossing:
    span: int
    opening: int
    entering: bool
    station: float
    start: np.ndarray
    end: np.ndarray
    sense: float


def _half_crossing(span, rim, index, number, direction):
    weights = np.asarray(span.weights)
    try:
        _certify_boundary(span.poles, weights, rim, opening=True)
    except ValueError:
        pass
    else:
        return None

    h, weights, level, margin = _circle_level(span, rim)
    first, last = float(level[0]), float(level[-1])
    if min(first, last) >= -margin or max(first, last) <= margin:
        raise ValueError(_KNOT_ERROR)
    entering = first > 0.
    slope = _derivative(level)
    _strictly_positive(_derivative(slope), margin, _KNOT_ERROR)
    try:
        station = brentq(lambda t: float(_evaluate(level, t)), 0., 1., xtol=2.e-15)
    except ValueError as exc:
        raise ValueError(_KNOT_ERROR) from exc
    if (not 1.e-8 < station < 1. - 1.e-8
            or (1. if entering else -1.) * float(_evaluate(slope, station)) >= -margin):
        raise ValueError(_KNOT_ERROR)
    lo, hi = (station, 1.) if entering else (0., station)
    a, b, sign = _angular_interval(h, weights, direction, rim, lo, hi, margin)
    boundary, knot = (a, b) if entering else (b, a)
    if (abs(np.linalg.norm(boundary) - 1.) * rim.major > _TOL
            or not _TOL < np.linalg.norm(knot) * rim.major < rim.major - _TOL):
        raise ValueError(_KNOT_ERROR)
    return _Crossing(number, index, entering, station, a, b, sign)



def _join_knot_crossings(entry, exit, rim):
    if (not entry.entering or exit.entering or entry.span + 1 != exit.span
            or entry.opening != exit.opening or entry.sense != exit.sense):
        raise ValueError(_KNOT_ERROR)
    # The rational spans may use different weights at the knot; their
    # divided point, not the homogeneous numerator, must be identical.
    if np.linalg.norm(entry.end - exit.start) * rim.major > _TOL:
        raise ValueError(_KNOT_ERROR)
    arc = _directed_circle_piece(rim, entry.start, exit.end, entry.sense)
    angle = np.arctan2(entry.end[1], entry.end[0])
    knot = rim.point((np.cos(angle) * rim.major, np.sin(angle) * rim.major))
    if arc.distance_to(cad.Vertex(*knot)) > _TOL:
        raise ValueError(_KNOT_ERROR)
    return arc

def elliptic_spline_knot_rim_projection(source, face):
    """Retain original spans outside the rim, and emit one arc across their knot.

    The accepted interval has exactly one strictly interior knot with safe,
    matching radial feet. Each adjacent span has one unique simple crossing.
    All other openings and all other spans must remain strictly clear.
    """
    frame, spans, direction = _elliptic_source_spans(source, face)
    world_direction = frame.axes.x * float(direction[0]) + frame.axes.y * float(direction[1])
    crossings = []
    for number, span in enumerate(spans, 1):
        distinct = []
        for index, rim in enumerate(frame.openings, 1):
            if rim.major == rim.minor:
                cut = _half_crossing(span, rim, index, number, world_direction)
                if cut is not None:
                    distinct.append(cut)
            else:
                _certify_boundary(span.poles, np.asarray(span.weights), rim, opening=True)
        if len(distinct) > 1:
            raise ValueError(_KNOT_ERROR)
        crossings.extend(distinct)
        if len(crossings) > 2:
            raise ValueError(_KNOT_ERROR)
    if len(crossings) != 2:
        raise ValueError(_KNOT_ERROR)
    entry, exit = crossings
    arc = _join_knot_crossings(entry, exit, frame.openings[entry.opening - 1])
    pieces = [span.edge() for span in spans[:entry.span - 1]]
    pieces.extend((_trim(spans[entry.span - 1], 0., entry.station), arc,
                   _trim(spans[exit.span - 1], exit.station, 1.)))
    pieces.extend(span.edge() for span in spans[exit.span:])
    if (any(not piece.is_valid or piece.length <= END_TOLERANCE
            or (piece.position_at(1.) - piece.position_at(0.)).dot(world_direction) <= END_TOLERANCE
            for piece in pieces)
            or any((previous.position_at(1.) - current.position_at(0.)).length > END_TOLERANCE
                   for previous, current in zip(pieces, pieces[1:]))):
        raise ValueError(_KNOT_ERROR)
    signatures = tuple(piece.geom_type.name for piece in pieces)
    group = SectionGroup(tuple((f'section:1:{i}', piece) for i, piece in enumerate(pieces, 1)),
                         ((False, signatures),))
    roles = ['projected'] * len(pieces)
    roles[entry.span] = f'opening:{entry.opening}'
    witness = {'degrees': [len(span.weights) - 1 for span in spans],
               'openings': ['circle' if edge.major == edge.minor else 'ellipse' for edge in frame.openings],
               'entry_span': entry.span, 'exit_span': exit.span, 'opening': entry.opening}
    return group, roles, witness

def valid_elliptic_spline_knot_rim_witness(topology, witness, roles):
    if (len(topology) != 1 or topology[0]['closed'] or not isinstance(witness, dict)
            or set(witness) != {'degrees', 'openings', 'entry_span', 'exit_span', 'opening'}):
        return False
    degrees, openings = witness['degrees'], witness['openings']
    entry, exit, opening = witness['entry_span'], witness['exit_span'], witness['opening']
    if (not isinstance(degrees, list) or not 2 <= len(degrees) <= 16 or not isinstance(openings, list)
            or type(entry) is not int or type(exit) is not int or not 1 <= entry < exit <= len(degrees)
            or exit != entry + 1 or type(opening) is not int or not 1 <= opening <= len(openings)
            or openings[opening - 1] != 'circle'
            or not valid_elliptic_spline_witness([{'closed': False, 'types': ['BEZIER'] * len(degrees)}],
                                                {'degrees': degrees, 'openings': openings})):
        return False
    remaining = len(degrees) - exit + 1
    return (topology[0]['types'] == ['BEZIER'] * entry + ['CIRCLE'] + ['BEZIER'] * remaining
            and roles == ['projected'] * entry + [f'opening:{opening}'] + ['projected'] * remaining)
