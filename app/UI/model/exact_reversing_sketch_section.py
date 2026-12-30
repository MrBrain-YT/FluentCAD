"""Finite exact intersections with one spline that reverses common station."""

from dataclasses import dataclass

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool

from UI.model.bernstein_section_clipping import _stations, restrict_controls
from UI.model.exact_affine_sketch_section import (
    _MAX_COMPOSED_RESULT_DEGREE, _MAX_NATIVE_DEGREE, _MIN_STATION_RUN,
    _MIN_WEIGHT, _TOL, _compose_station, _normal, _points, _read_source,
    _same_denominator,
)
from UI.model.parallel_sweep_native import BezierSpan, _spans, certify_monotone_projection
from UI.model.sweep_curved_rail import _casteljau, _split_controls


EXACT_REVERSING_SKETCH_SECTION = 'curtain_sketch_exact_reversing_spline'
EXACT_REVERSING_SKETCH_ARCHIVE = 849

_SPLINES = (cad.GeomType.BEZIER, cad.GeomType.BSPLINE)
_PARAMETER_GAP = 1.e-8
_MAX_BRANCHES = 8


@dataclass(frozen=True, slots=True)
class _SectionEvent:
    parameter: float
    owner: str
    direction: int = 0
    rank: int = 0

    @property
    def token(self):
        if not self.rank:
            return self.owner
        return f'{self.owner}:{self.rank}:{"+" if self.direction > 0 else "-"}'


@dataclass(frozen=True, slots=True)
class ReversingSketchBranch:
    edge: cad.Edge
    _first: _SectionEvent
    _last: _SectionEvent

    @property
    def endpoints(self):
        return self._first.owner, self._last.owner

    @property
    def role(self):
        return f'{self._first.token}>{self._last.token}'


def _read_crossing_token(token):
    parts = token.split(':')
    if len(parts) != 3:
        return None
    owner, index, direction = parts
    if (owner not in ('guide-start', 'guide-end') or direction not in ('+', '-')
            or index not in tuple(str(n) for n in range(1, 2 * _MAX_BRANCHES + 1))):
        return None
    return owner, int(index), direction == '+'


def valid_reversing_sketch_roles(roles, topology):
    """Check that the archive encodes one possible directed trim sequence."""
    if (not isinstance(roles, list) or not isinstance(topology, list)
            or not 1 <= len(roles) == len(topology) <= _MAX_BRANCHES):
        return False

    counts = {'guide-start': 0, 'guide-end': 0}
    last_exit = None
    for index, (role, branch) in enumerate(zip(roles, topology, strict=True)):
        if (branch != {'closed': False, 'types': ['BEZIER']} or not isinstance(role, str)
                or len(role) > 48):
            return False
        tokens = role.split('>')
        if len(tokens) != 2:
            return False
        for entry, token in zip((True, False), tokens, strict=True):
            if token == 'driver-start' and entry and index == 0:
                continue
            if token == 'driver-end' and not entry and index == len(roles) - 1:
                continue
            crossing = _read_crossing_token(token)
            if crossing is None:
                return False
            owner, rank, positive = crossing
            # A finite guide admits entry at the start in its own positive
            # direction, or entry at the end in its own negative direction.
            if positive != (entry == (owner == 'guide-start')):
                return False
            if entry and last_exit is not None and owner != last_exit:
                # The driver cannot traverse the entire finite guide range
                # in an excluded interval without another retained branch.
                return False
            counts[owner] += 1
            if counts[owner] != rank:
                return False
            if not entry:
                last_exit = owner
    return True


def reversing_sketch_witness(branches):
    """Return canonical data for the exact native branch witness."""
    roles = [branch.role for branch in branches]
    topology = [{'closed': branch.edge.is_closed, 'types': [branch.edge.geom_type.name]}
                for branch in branches]
    if not valid_reversing_sketch_roles(roles, topology):
        raise ValueError('The reversing section lacks a complete directed boundary witness.')
    return roles, topology


def _driver_spans(edge, origin, normal, axis, *, multiple=False):
    spans = _spans((edge,))
    minimum, maximum = (1, 8) if multiple is None else (2, 8) if multiple else (1, 1)
    if (not minimum <= len(spans) <= maximum
            or any(len(span.poles) - 1 > _MAX_NATIVE_DEGREE for span in spans)):
        message = ('The reversing sketch curve needs one to eight bounded native spline spans.'
                   if multiple is None else 'The reversing sketch curve needs two to eight bounded native spline spans.'
                   if multiple else 'The reversing sketch curve needs one bounded native spline span.')
        raise ValueError(message)

    # Even though the common station reverses, a transverse axis must
    # uniquely order the original points and therefore the output branches.
    transverse = np.cross(normal, axis)
    if np.asarray(tuple(spans[-1].poles[-1] - spans[0].poles[0])) @ transverse < 0:
        transverse = -transverse
    controls, witnesses = [], []
    for span in spans:
        poles = np.asarray([tuple(point) for point in span.poles]) - origin
        weights = np.asarray(span.weights)
        if not np.isfinite(poles).all() or not np.isfinite(weights).all() or min(weights) <= 0.:
            raise ValueError('The reversing sketch curve needs finite positive native weights.')
        weights = weights / max(weights)
        if min(weights) < _MIN_WEIGHT or np.max(np.abs(poles @ normal)) > _TOL:
            raise ValueError('The reversing curve must stay in its sketch plane with stable native weights.')
        controls.append(np.column_stack((poles * weights[:, None], weights)))
        witnesses.append(BezierSpan(span.poles, tuple(weights)))
    try:
        certify_monotone_projection(witnesses, cad.Vector(*origin), cad.Vector(*transverse))
    except ValueError as exc:
        raise ValueError('The reversing sketch curve must advance along its transverse axis.') from exc
    return tuple(controls)


def _transverse_cut_events(driver, axis, low, high, forward):
    weights = driver[:, 3]
    numerator = driver[:, :3] @ axis
    events = [_SectionEvent(0., 'driver-start'), _SectionEvent(1., 'driver-end')]
    names = ('guide-start', 'guide-end') if forward else ('guide-end', 'guide-start')
    for boundary, name in zip((low, high), names, strict=True):
        equation = numerator - boundary * weights
        if np.max(np.abs(equation) / weights) <= _TOL:
            raise ValueError('The reversing curve overlaps a finite guide station boundary.')
        if any(abs(equation[index]) <= _TOL * weights[index] for index in (0, -1)):
            raise ValueError('A station boundary coincides with an authored driver endpoint.')
        slope = (len(equation) - 1) * np.diff(equation)
        for rank, parameter in enumerate(_stations(equation), 1):
            denominator = float(_casteljau(weights, parameter))
            residual = float(_casteljau(equation, parameter)) / denominator
            speed = float(_casteljau(slope, parameter)) / denominator
            if abs(residual) > _TOL or abs(speed) <= 8. * _TOL:
                raise ValueError('The reversing curve must cross each finite guide boundary transversely.')
            # Measure direction in authored guide coordinates, independent
            # of either sketch's world-frame normal sign.
            oriented = 1 if (speed > 0.) == forward else -1
            events.append(_SectionEvent(parameter, name, oriented, rank))
    events.sort(key=lambda event: event.parameter)
    if any(b.parameter - a.parameter <= _PARAMETER_GAP for a, b in zip(events, events[1:])):
        raise ValueError('The finite guide boundary events cannot be separated safely.')
    return events


def _certify_interval(controls, axis, low, high, classification):
    """Bound each rational interval by its positive-weight control hulls."""
    pending = [(controls, 0)]
    visited = 0
    while pending:
        rows, depth = pending.pop()
        visited += 1
        values = _points(rows) @ axis
        if classification == 'inside':
            # Allow the verified numeric residual at the exact trim roots.
            proven = min(values) >= low - _TOL and max(values) <= high + _TOL
        elif classification == 'below':
            proven = max(values) <= low + _TOL
        else:
            proven = min(values) >= high - _TOL
        if proven:
            continue
        if depth >= 16 or visited >= 2048:
            raise ValueError('Could not certify the full native interval at the finite guide boundaries.')
        left, right = _split_controls(rows, .5)
        pending.extend(((right, depth + 1), (left, depth + 1)))


def _intersection_controls(guide, driver, low, high, axis, n1, n2, magnitude):
    substitute = _compose_station(guide, driver, low, high, axis)
    first, second, weights = _same_denominator(driver, substitute)
    delta = second - first
    if np.max(np.abs(delta @ axis) / weights) > 3. * _TOL:
        raise ValueError('The exact reversing section does not retain both source stations.')
    projector = (n1 - float(n1 @ n2) * n2) / (magnitude * magnitude)
    result = np.column_stack((first + (delta @ projector)[:, None] * n1, weights))
    if (not np.isfinite(result).all() or len(result) - 1 > _MAX_COMPOSED_RESULT_DEGREE
            or min(weights) <= 0. or min(weights) / max(weights) < _MIN_WEIGHT):
        raise ValueError('The exact reversing section exceeds the stable result weight or degree budget.')
    return result


def _section_frames(driver_edge, driver_normal, guide_edge, guide_normal, *, multiple=False,
                    guide_multiple=False, single_guide_transform=None):
    for edge in (driver_edge, guide_edge):
        if not isinstance(edge, cad.Edge) or edge.is_closed or not edge.is_valid:
            raise ValueError('Choose two finite open native sketch curves.')
    if driver_edge.geom_type not in _SPLINES or guide_edge.geom_type not in (*_SPLINES, cad.GeomType.LINE):
        raise ValueError('Choose one reversing spline and one affine-station native guide.')
    n1, n2 = _normal(driver_normal), _normal(guide_normal)
    cross = np.cross(n1, n2)
    magnitude = float(np.linalg.norm(cross))
    if magnitude <= .01:
        raise ValueError('The reversing section requires two nonparallel sketch planes.')
    axis = cross / magnitude
    origin = np.asarray(tuple(driver_edge.position_at(0.)))
    drivers = _driver_spans(driver_edge, origin, n1, axis, multiple=multiple)
    guides, forward = _read_source(guide_edge, origin, n2, axis)
    if guide_multiple:
        if not 2 <= len(guides) <= 8 or not all(guide.affine for guide in guides):
            raise ValueError('The second spline needs two to eight affine native guide spans.')
        return drivers, guides, forward, axis, n1, n2, magnitude, origin
    if single_guide_transform is not None and len(guides) == 1:
        guide = single_guide_transform(guides[0], axis)
    elif len(guides) == 1 and guides[0].affine:
        guide = guides[0]
    else:
        raise ValueError('The finite guide needs one native affine common-station span.')
    return drivers, guide, forward, axis, n1, n2, magnitude, origin


def _retained_pieces(driver, guide, events, axis, n1, n2, magnitude, origin):
    for start, end in zip(events, events[1:]):
        a, b = start.parameter, end.parameter
        sample = _casteljau(driver, (a + b) * .5)
        station = float(sample[:3] @ axis / sample[3])
        restricted = restrict_controls(driver, a, b)
        if station < guide.low - _TOL or station > guide.high + _TOL:
            _certify_interval(restricted, axis, guide.low, guide.high,
                              'below' if station < guide.low else 'above')
            continue
        if min(station - guide.low, guide.high - station) <= _TOL:
            raise ValueError('The retained interval is indistinguishable from the finite guide boundary.')
        _certify_interval(restricted, axis, guide.low, guide.high, 'inside')
        controls = _intersection_controls(guide.controls, restricted, guide.low, guide.high,
                                          axis, n1, n2, magnitude)
        poles = tuple(cad.Vector(*(p + origin)) for p in _points(controls))
        edge = BezierSpan(poles, tuple(controls[:, 3] / max(controls[:, 3]))).edge()
        if (not edge.is_valid or edge.is_closed or edge.length <= _MIN_STATION_RUN
                or BRep_Tool.Tolerance_s(edge.wrapped) > 1.e-6):
            raise ValueError('The exact reversing section did not create a valid finite native curve.')
        yield edge, start, end


def exact_reversing_sketch_intersection(driver_edge, driver_normal, guide_edge, guide_normal):
    """Compose the finite exact section for a single directed driver span."""
    (driver,), guide, forward, axis, n1, n2, magnitude, origin = _section_frames(
        driver_edge, driver_normal, guide_edge, guide_normal)
    events = _transverse_cut_events(driver, axis, guide.low, guide.high, forward)
    branches = tuple(ReversingSketchBranch(edge, start, end)
                     for edge, start, end in _retained_pieces(driver, guide, events, axis, n1, n2, magnitude, origin))
    if not 1 <= len(branches) <= _MAX_BRANCHES:
        raise ValueError('The reversing section needs a bounded finite set of native branches.')
    reversing_sketch_witness(branches)
    return branches
