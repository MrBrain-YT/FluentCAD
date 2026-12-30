"""Reversing exact sketch intersection on a piecewise affine guide."""

from bisect import bisect_right
from dataclasses import dataclass, replace
import math

from UI.model.bernstein_section_clipping import _stations, restrict_controls
from UI.model.exact_reversing_sketch_section import (
    EXACT_REVERSING_SKETCH_SECTION, _MAX_BRANCHES, _PARAMETER_GAP, _TOL, _SectionEvent, _certify_interval,
    _points, _retained_pieces, _section_frames, valid_reversing_sketch_roles,
)
from UI.model.exact_multi_reversing_sketch_section import EXACT_MULTI_PROJECTIVE_SKETCH_SECTION, EXACT_MULTI_REVERSING_SKETCH_SECTION
from UI.model.exact_projective_reversing_sketch_section import EXACT_PROJECTIVE_REVERSING_SKETCH_SECTION
from UI.model.parallel_sweep_native import _spans
from UI.model.sweep_curved_rail import _casteljau


EXACT_PAIRED_REVERSING_SKETCH_SECTION = 'curtain_sketch_exact_reversing_both_knot_paths'
EXACT_PAIRED_REVERSING_SKETCH_ARCHIVE = 851
EXACT_ALIGNED_REVERSING_SKETCH_SECTION = 'curtain_sketch_exact_reversing_aligned_knot_paths'
EXACT_ALIGNED_REVERSING_SKETCH_ARCHIVE = 852
EXACT_PIECEWISE_PROJECTIVE_SKETCH_SECTION = 'curtain_sketch_exact_projective_both_knot_paths'
EXACT_PIECEWISE_PROJECTIVE_SKETCH_ARCHIVE = 858
EXACT_ALIGNED_PROJECTIVE_SKETCH_SECTION = 'curtain_sketch_exact_projective_aligned_knot_paths'
EXACT_ALIGNED_PROJECTIVE_SKETCH_ARCHIVE = 859
REVERSING_SKETCH_MODES = (EXACT_REVERSING_SKETCH_SECTION, EXACT_MULTI_REVERSING_SKETCH_SECTION,
                          EXACT_PAIRED_REVERSING_SKETCH_SECTION, EXACT_ALIGNED_REVERSING_SKETCH_SECTION,
                          EXACT_PROJECTIVE_REVERSING_SKETCH_SECTION, EXACT_MULTI_PROJECTIVE_SKETCH_SECTION, EXACT_PIECEWISE_PROJECTIVE_SKETCH_SECTION,
                          EXACT_ALIGNED_PROJECTIVE_SKETCH_SECTION)

_MAX_PIECES = 64
_DIGITS = tuple(str(value) for value in range(1, 9))


def reversing_sketch_mode(driver, guide):
    """Select a finite recipe only when authoring, never on a saved replay."""
    if len(_spans((guide,))) > 1:
        return EXACT_PAIRED_REVERSING_SKETCH_SECTION
    return EXACT_MULTI_REVERSING_SKETCH_SECTION if len(_spans((driver,))) > 1 else EXACT_REVERSING_SKETCH_SECTION


@dataclass(frozen=True, slots=True)
class PairedReversingSketchBranch:
    pieces: tuple
    spans: tuple[tuple[int, int], ...]
    span_counts: tuple[int, int]
    _first: _SectionEvent
    _last: _SectionEvent

    @property
    def role(self):
        path = ','.join(f'{driver}.{guide}' for driver, guide in self.spans)
        nx, ny = self.span_counts
        return f'{self._first.token}>{self._last.token}|{path}/{nx}.{ny}'


def _seams(guides, forward):
    names = ['guide-start', *(f'guide-knot-{i}' for i in range(1, len(guides))), 'guide-end']
    if not forward:
        names.reverse()
    stations = (guides[0].low, *(guide.high for guide in guides))
    if any(b - a <= 8. * _TOL for a, b in zip(stations, stations[1:])):
        raise ValueError('The physical guide knots are too close to distinguish.')
    return stations, names


class AlignedReversingKnotRequired(ValueError):
    """Authoring may choose the separately versioned verified shared-knot recipe."""


def _station_slope(controls, axis, threshold, index):
    values = controls[:, :3] @ axis - threshold * controls[:, 3]
    neighbor = 1 if index == 0 else -2
    delta = values[neighbor] - values[index] if index == 0 else values[index] - values[neighbor]
    return (len(values) - 1) * float(delta) / controls[index, 3]


def _aligned_events(drivers, axis, stations, names, forward):
    if len(drivers) < 2:
        return {}
    magnitude = max(1., *(abs(value) for value in stations),
                    *(abs(float(v)) for driver in drivers for v in _points(driver) @ axis))
    equality = min(1.e-10, max(2.e-12, 48. * math.ulp(magnitude)))
    aligned = {}
    for ix, (left, right) in enumerate(zip(drivers, drivers[1:]), 1):
        a, b = _points(left)[-1], _points(right)[0]
        for station, name in zip(stations[1:-1], names[1:-1], strict=True):
            if max(abs(float(a @ axis) - station), abs(float(b @ axis) - station)) > equality:
                continue
            before, after = _station_slope(left, axis, station, -1), _station_slope(right, axis, station, 0)
            if (max(abs(float((a - b) @ axis)), float(math.dist(a, b))) > 4. * equality
                    or min(abs(before), abs(after)) <= 8. * _TOL or (before > 0.) != (after > 0.)):
                raise ValueError('Aligned source knots need a certified two-sided transverse crossing.')
            direction = 1 if (before > 0.) == forward else -1
            aligned[ix] = ('aligned-' + name, direction)
            break
    return aligned


def _events(driver, axis, stations, names, forward, index, total, counts, aligned):

    weights = driver[:, 3]
    numerator = driver[:, :3] @ axis
    limits = (aligned.get(index - 1), aligned.get(index))
    fallback = ('driver-start' if index == 1 else 'driver-knot',
                'driver-end' if index == total else 'driver-knot')
    events = [_SectionEvent(float(i), *(value or (fallback[i], 0))) for i, value in enumerate(limits)]
    for threshold, name in zip(stations, names, strict=True):
        equation = numerator - threshold * weights
        coincident = tuple(i for i, at in enumerate(limits) if at and at[0] == 'aligned-' + name)
        for endpoint, pole in enumerate((0, -1)):
            if abs(equation[pole]) <= 4. * _TOL * weights[pole] and endpoint not in coincident:
                raise ValueError('A guide boundary or guide knot coincides with a driver endpoint or knot.')
        derivative = (len(equation) - 1) * (equation[1:] - equation[:-1])
        endpoint_noise = {}
        for endpoint in coincident:
            pole = 0 if endpoint == 0 else -1
            variation = min(_PARAMETER_GAP / 8., 8. * abs(equation[pole] / derivative[pole]))
            endpoint_noise[endpoint] = max(2.e-11, variation)
        for parameter in _stations(equation):
            # One certified shared knot is represented by the two original
            # span endpoints, not an extra root at roundoff distance.
            if any(abs(parameter - i) <= noise for i, noise in endpoint_noise.items()):
                continue
            denominator = float(_casteljau(weights, parameter))
            error = float(_casteljau(equation, parameter)) / denominator
            slope = float(_casteljau(derivative, parameter)) / denominator
            if abs(error) > _TOL or abs(slope) <= 8. * _TOL:
                raise ValueError('The reversing curve must cross each guide knot and boundary without tangency.')
            direction = 1 if (slope > 0.) == forward else -1
            if name in counts:
                counts[name] += 1
                event = _SectionEvent(parameter, name, direction, counts[name])
            else:
                event = _SectionEvent(parameter, name, direction)
            events.append(event)
            if len(events) > _MAX_PIECES + 1:
                raise ValueError('The guide knot crossing exceeds the finite event budget.')
    events.sort(key=lambda event: event.parameter)
    if any(b.parameter - a.parameter <= _PARAMETER_GAP for a, b in zip(events, events[1:])):
        raise ValueError('The finite guide knot events cannot be separated safely.')
    return events


def _interior(event):
    return event.owner == 'driver-knot' or event.owner.startswith(('guide-knot-', 'aligned-guide-knot-'))


def _can_join(previous, edge, start, driver_index, guide_index):
    last_driver, last_guide = previous.spans[-1]
    if previous._last.owner != start.owner:
        return False
    if start.owner == 'driver-knot':
        correct_pair = (driver_index, guide_index) == (last_driver + 1, last_guide)
    else:
        crossed = int(start.owner.rsplit('-', 1)[1])
        expected = (crossed, crossed + 1) if start.direction > 0 else (crossed + 1, crossed)
        advance = 1 if start.owner.startswith('aligned-') else 0
        correct_pair = (driver_index == last_driver + advance and (last_guide, guide_index) == expected
                        and previous._last.direction == start.direction)
    return correct_pair and (edge.position_at(0.) - previous.pieces[-1].position_at(1.)).length <= 3. * _TOL


def exact_paired_reversing_sketch_intersection(driver_edge, driver_normal, guide_edge, guide_normal, *,
                                               aligned_knots=False):
    """Keep contiguous native pieces through verified knots of either source."""
    drivers, guides, forward, axis, n1, n2, magnitude, origin = _section_frames(
        driver_edge, driver_normal, guide_edge, guide_normal, multiple=None, guide_multiple=True)
    return _paired_branches(drivers, guides, forward, axis, n1, n2, magnitude, origin,
                            aligned_knots=aligned_knots)


def _paired_branches(drivers, guides, forward, axis, n1, n2, magnitude, origin, *, aligned_knots=False):
    stations, names = _seams(guides, forward)
    low, high = stations[0], stations[-1]
    aligned = _aligned_events(drivers, axis, stations, names, forward)
    if aligned and not aligned_knots:
        raise AlignedReversingKnotRequired('A guide knot coincides with an original driver knot.')
    if aligned_knots and not aligned:
        raise ValueError('The original aligned spline knots no longer meet.')
    counts = {'guide-start': 0, 'guide-end': 0}
    totals = len(drivers), len(guides)
    branches = []
    piece_count = 0
    for ix, driver in enumerate(drivers, 1):
        events = _events(driver, axis, stations, names, forward, ix, totals[0], counts, aligned)
        for start, end in zip(events, events[1:]):
            middle = _casteljau(driver, (start.parameter + end.parameter) * .5)
            station = float(middle[:3] @ axis / middle[3])
            if station < low - _TOL or station > high + _TOL:
                _certify_interval(restrict_controls(driver, start.parameter, end.parameter), axis,
                                  low, high, 'below' if station < low else 'above')
                continue
            j = bisect_right(stations, station) - 1
            if not 0 <= j < len(guides) or min(station - stations[j], stations[j + 1] - station) <= _TOL:
                raise ValueError('A crossing interval has no unique original guide span.')
            iy = j + 1 if forward else len(guides) - j
            (edge, _, _), = _retained_pieces(driver, guides[j], (start, end), axis, n1, n2, magnitude, origin)
            piece_count += 1
            if piece_count > _MAX_PIECES:
                raise ValueError('The paired guide section exceeds the finite native piece budget.')
            previous = branches[-1] if branches else None
            if _interior(start):
                if previous is None or not _can_join(previous, edge, start, ix, iy):
                    raise ValueError('The exact section could not be joined at its original source knot.')
                branches[-1] = replace(previous, pieces=(*previous.pieces, edge),
                                       spans=(*previous.spans, (ix, iy)), _last=end)
            else:
                if previous is not None and _interior(previous._last):
                    raise ValueError('The exact section unexpectedly ends at an original source knot.')
                branches.append(PairedReversingSketchBranch((edge,), ((ix, iy),), totals, start, end))
    if not 1 <= len(branches) <= _MAX_BRANCHES or _interior(branches[-1]._last):
        raise ValueError('The reversing section needs a bounded finite set of native branches.')
    paired_reversing_sketch_witness(branches, aligned_knots=aligned_knots)
    return tuple(branches)


def _pair(text):
    driver, period, guide = text.partition('.')
    if period and driver in _DIGITS and guide in _DIGITS:
        return int(driver), int(guide)
    return None


def _aligned_jump(a, b):
    return a[0] + 1 == b[0] and abs(a[1] - b[1]) == 1


def _decode(path, *, aligned_knots):
    body, slash, limits = path.partition('/')
    counts = _pair(limits)
    if not slash or counts is None or counts[1] < 2:
        return None
    parts = body.split(',')
    if not 1 <= len(parts) <= _MAX_PIECES:
        return None
    pairs = tuple(_pair(part) for part in parts)
    if any(pair is None or pair[0] > counts[0] or pair[1] > counts[1] for pair in pairs):
        return None
    if any(not (a[0] == b[0] and abs(a[1] - b[1]) == 1 or a[0] + 1 == b[0] and a[1] == b[1]
                or aligned_knots and _aligned_jump(a, b))
           for a, b in zip(pairs, pairs[1:])):
        return None
    return pairs, counts


def _endpoint_matches(token, pair, counts):
    kind = token.split(':', 1)[0]
    return (kind == 'driver-start' and pair[0] == 1
            or kind == 'driver-end' and pair[0] == counts[0]
            or kind == 'guide-start' and pair[1] == 1
            or kind == 'guide-end' and pair[1] == counts[1])


def valid_paired_reversing_sketch_roles(roles, topology, *, aligned_knots=False):
    if (not isinstance(roles, list) or not isinstance(topology, list)
            or not 1 <= len(roles) == len(topology) <= _MAX_BRANCHES):
        return False
    tails, total, count = [], None, 0
    previous_driver = 1
    has_aligned = False
    for role, branch in zip(roles, topology, strict=True):
        if not isinstance(role, str) or len(role) > 4 * _MAX_PIECES + 64:
            return False
        crossings, sep, path = role.partition('|')
        decoded = _decode(path, aligned_knots=aligned_knots) if sep else None
        tokens = crossings.split('>')
        if decoded is None or len(tokens) != 2:
            return False
        pairs, counts = decoded
        count += len(pairs)
        if (count > _MAX_PIECES or (total is not None and total != counts)
                or pairs[0][0] < previous_driver
                or branch != {'closed': False, 'types': ['BEZIER'] * len(pairs)}
                or not _endpoint_matches(tokens[0], pairs[0], counts)
                or not _endpoint_matches(tokens[1], pairs[-1], counts)):
            return False
        has_aligned |= any(_aligned_jump(a, b) for a, b in zip(pairs, pairs[1:]))
        tails.append(crossings)
        total, previous_driver = counts, pairs[-1][0]
    return has_aligned == aligned_knots and valid_reversing_sketch_roles(
        tails, [{'closed': False, 'types': ['BEZIER']}] * len(tails))


def paired_reversing_sketch_witness(branches, *, aligned_knots=False):
    roles = [branch.role for branch in branches]
    topology = [{'closed': False, 'types': [edge.geom_type.name for edge in branch.pieces]} for branch in branches]
    if not valid_paired_reversing_sketch_roles(roles, topology, aligned_knots=aligned_knots):
        raise ValueError('The reversing section lacks a complete two-source knot path witness.')
    return roles, topology
