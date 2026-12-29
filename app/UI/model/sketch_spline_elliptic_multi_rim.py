"""Certified nearest spline paths through disjoint circular openings of an ellipse."""
from dataclasses import dataclass

import build123d as cad
import numpy as np

from UI.model.sketch_intersection_groups import END_TOLERANCE, SectionGroup
from UI.model.sketch_spline_elliptic_circular_rim import _circle_cut, _circle_level, _trim
from UI.model.sketch_spline_elliptic_closest import (
    _certify_boundary, _elliptic_source_spans, valid_elliptic_spline_witness,
)
from UI.model.sketch_spline_elliptic_knot_rim import _half_crossing, _join_knot_crossings


PLANAR_SPLINE_ELLIPTIC_MULTI_RIM_CLOSEST = 'closest_planar_elliptic_spline_multi_rim'
PLANAR_SPLINE_ELLIPTIC_MULTI_RIM_ARCHIVE = 856
_MULTI_ERROR = 'Could not certify separate circular opening visits in source order.'
_TOL_PARAMETER = 1.e-8


@dataclass(frozen=True, order=True)
class _Station:
    span: int
    parameter: float


@dataclass(frozen=True)
class _Visit:
    opening: int
    entry: _Station
    exit: _Station
    arc: cad.Edge


def _visits_for_circle(spans, rim, index, direction):
    complete = []
    halves = []
    for number, span in enumerate(spans, 1):
        try:
            _certify_boundary(span.poles, np.asarray(span.weights), rim, opening=True)
        except ValueError:
            pass
        else:
            continue
        _, _, level, margin = _circle_level(span, rim)
        if min(level[0], level[-1]) > margin:
            cut = _circle_cut(span, rim, index, direction)
            if cut is None:
                raise ValueError(_MULTI_ERROR)
            complete.append(_Visit(index, _Station(number, cut.left), _Station(number, cut.right), cut.arc))
        elif min(level[0], level[-1]) < -margin and max(level[0], level[-1]) > margin:
            crossing = _half_crossing(span, rim, index, number, direction)
            if crossing is None:
                raise ValueError(_MULTI_ERROR)
            halves.append(crossing)
        else:
            raise ValueError(_MULTI_ERROR)
    if halves:
        if len(halves) != 2 or complete:
            raise ValueError(_MULTI_ERROR)
        entry, exit = halves
        arc = _join_knot_crossings(entry, exit, rim)
        return _Visit(index, _Station(entry.span, entry.station), _Station(exit.span, exit.station), arc)
    if len(complete) > 1:
        raise ValueError(_MULTI_ERROR)
    return complete[0] if complete else None


def _clear_sections(spans, start, stop):
    if start > stop or (start.span == stop.span and stop.parameter - start.parameter <= _TOL_PARAMETER):
        raise ValueError(_MULTI_ERROR)
    parts = []
    for number in range(start.span, stop.span + 1):
        lo = start.parameter if number == start.span else 0.
        hi = stop.parameter if number == stop.span else 1.
        if hi - lo <= _TOL_PARAMETER:
            raise ValueError(_MULTI_ERROR)
        span = spans[number - 1]
        parts.append(span.edge() if lo == 0. and hi == 1. else _trim(span, lo, hi))
    return parts


def elliptic_spline_multiple_rims_projection(source, face):
    """Keep one independently certified directed arc per visited circular hole.

    Visits may consume one native span or cross one adjacent authored knot.
    All other trims, including noncircular holes, must be strictly clear.
    Arc ordering is along the source curve, not the geometric hole index.
    """
    frame, spans, travel = _elliptic_source_spans(source, face)
    direction = frame.axes.x * float(travel[0]) + frame.axes.y * float(travel[1])
    visits = []
    for index, rim in enumerate(frame.openings, 1):
        if rim.major != rim.minor:
            for span in spans:
                _certify_boundary(span.poles, np.asarray(span.weights), rim, opening=True)
            continue
        visit = _visits_for_circle(spans, rim, index, direction)
        if visit is not None:
            visits.append(visit)
    if len(visits) < 2:
        raise ValueError('Choose a spline crossing at least two separate circular openings.')
    visits.sort(key=lambda visit: visit.entry)
    pieces, roles = [], []
    cursor = _Station(1, 0.)
    for visit in visits:
        clear = _clear_sections(spans, cursor, visit.entry)
        pieces.extend((*clear, visit.arc))
        roles.extend(['projected'] * len(clear) + [f'opening:{visit.opening}'])
        cursor = visit.exit
    tail = _clear_sections(spans, cursor, _Station(len(spans), 1.))
    pieces.extend(tail)
    roles.extend(['projected'] * len(tail))
    if (any(not piece.is_valid or piece.length <= END_TOLERANCE
            or (piece.position_at(1.) - piece.position_at(0.)).dot(direction) <= END_TOLERANCE
            for piece in pieces)
            or any((a.position_at(1.) - b.position_at(0.)).length > END_TOLERANCE for a, b in zip(pieces, pieces[1:]))):
        raise ValueError(_MULTI_ERROR)
    result = SectionGroup(tuple((f'section:1:{i}', piece) for i, piece in enumerate(pieces, 1)),
                          ((False, tuple(piece.geom_type.name for piece in pieces)),))
    witness = {'degrees': [len(span.weights) - 1 for span in spans],
               'openings': ['circle' if rim.major == rim.minor else 'ellipse' for rim in frame.openings],
               'visits': [[visit.opening, visit.entry.span, visit.exit.span] for visit in visits]}
    return result, roles, witness


def valid_elliptic_spline_multi_rim_witness(topology, witness, roles):
    if (len(topology) != 1 or topology[0]['closed'] or not isinstance(witness, dict)
            or set(witness) != {'degrees', 'openings', 'visits'}):
        return False
    degrees, openings, visits = witness['degrees'], witness['openings'], witness['visits']
    if (not isinstance(degrees, list) or not 1 <= len(degrees) <= 16
            or not isinstance(openings, list) or not isinstance(visits, list)
            or not 2 <= len(visits) <= len(openings)
            or not valid_elliptic_spline_witness([{'closed': False, 'types': ['BEZIER'] * len(degrees)}],
                                                {'degrees': degrees, 'openings': openings})):
        return False
    order = []
    seen = set()
    cursor = 1
    for visit in visits:
        if (not isinstance(visit, list) or len(visit) != 3
                or any(type(value) is not int for value in visit)):
            return False
        opening, entry, exit = visit
        if (not 1 <= opening <= len(openings) or openings[opening - 1] != 'circle'
                or opening in seen or not cursor <= entry <= exit <= len(degrees) or exit - entry > 1):
            return False
        order.extend(['projected'] * (entry - cursor + 1))
        order.append(f'opening:{opening}')
        seen.add(opening)
        cursor = exit
    order.extend(['projected'] * (len(degrees) - cursor + 1))
    return roles == order and topology[0]['types'] == ['BEZIER' if role == 'projected' else 'CIRCLE' for role in order]
