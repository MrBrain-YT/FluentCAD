"""Reconcile a complete knot-line table before certifying the T-spline basis."""
from collections import defaultdict
from dataclasses import dataclass
from math import ulp

from UI.model.form_plane import MIN_KNOT_GAP
from UI.model.form_plane_t_mesh import MAX_T_SEGMENTS, MAX_T_SPANS


# Normalized chart coordinates. Keep rounding corrections far below the
# minimum separation of two distinct valid stations, including on fine meshes.
# Allow one unit of roundoff on [0, 1] so .50000001 - .5 is still in range.
ENDPOINT_TOLERANCE = 1.e-8 + ulp(1.)


@dataclass(frozen=True)
class EndpointCorrection:
    axis: str
    station: float
    side: str
    requested: float
    knot: float


def line_key(line):
    return line['axis'], line['at'], line['from'], line['to']


def _validate(lines, knots):
    if not isinstance(lines, list) or not 1 <= len(lines) <= MAX_T_SEGMENTS + 1:
        raise ValueError('Enter a nonempty T-mesh segment table within the line limit.')
    for line in lines:
        if (not isinstance(line, dict) or set(line) != {'axis', 'at', 'from', 'to'}
                or type(line['axis']) is not str or line['axis'] not in ('u', 'v')
                or any(type(line[k]) not in (int, float) for k in ('at', 'from', 'to'))
                or not 0 < line['at'] < 1 or not 0 <= line['from'] < line['to'] <= 1):
            raise ValueError('Choose a finite internal knot line with ordered endpoints.')
    # Never choose between indistinguishable parallel stations, or shift one
    # onto a base line. These checks also bound the number of possible cuts.
    for axis, original in knots.items():
        extra = {line['at'] for line in lines if line['axis'] != axis}
        stations = sorted(original | extra)
        if original & extra:
            raise ValueError('Choose a partial line distinct from the original knot lines.')
        if (len(stations) > MAX_T_SPANS + 1
                or any(b - a < MIN_KNOT_GAP for a, b in zip(stations, stations[1:]))):
            raise ValueError('Separate T-mesh knots by at least 0.0001 and use at most 32 spans per direction.')


def merge_lines(lines):
    """Combine collinear overlapping or adjacent ranges without mutating the draft."""
    merged = []
    for line in sorted(lines, key=line_key):
        if (merged and line_key(line)[:2] == line_key(merged[-1])[:2]
                and line['from'] <= merged[-1]['to']):
            merged[-1]['to'] = max(merged[-1]['to'], line['to'])
        else:
            merged.append(dict(line))
    return merged


def _cuts(line, lines, knots, *, through=False):
    axis, at, _, _ = line_key(line)
    cuts = knots[axis].copy()
    for other in lines:
        if other['axis'] == axis:
            continue
        lo, hi = other['from'], other['to']
        if through:
            crosses = lo < at < hi
        else:
            crosses = max(lo - at, at - hi) <= ENDPOINT_TOLERANCE
        if crosses:
            cuts.add(other['at'])
    return cuts


def _complete_corners(lines, knots):
    """Two perpendicular ends alone form an L. One must continue to make a T."""
    ends = defaultdict(list)
    for line in lines:
        for side in ('from', 'to'):
            point = (line[side], line['at']) if line['axis'] == 'u' else (line['at'], line[side])
            ends[point].append((line, side))
    changes = []
    for (u, v), pair in ends.items():
        if len(pair) == 1:
            continue
        options = []
        for line, side in pair:
            cuts = _cuts(line, lines, knots, through=True)
            here = line[side]
            stop = max(x for x in cuts if x < here) if side == 'from' else min(x for x in cuts if x > here)
            options.append((abs(stop - here), line, side, stop))
        if abs(options[0][0] - options[1][0]) <= ENDPOINT_TOLERANCE:
            raise ValueError(f'Ambiguous corner at U={u:.10g}, V={v:.10g}. Extend one of the two lines.')
        changes.append(min(options, key=lambda item: item[0]))
    # Decide every continuation on the same skeleton, independent of row order.
    for _, line, side, stop in changes:
        line[side] = stop
    return merge_lines(lines) if changes else lines


def reconcile_lines(base, lines):
    """Return canonical rows and all rounding discrepancies on the merged lines."""
    knots = {'u': set(base.u_knots), 'v': set(base.v_knots)}
    _validate(lines, knots)
    merged = merge_lines(lines)
    corrected = []
    corrections = []
    for line in merged:
        cuts = _cuts(line, merged, knots)
        axis, at, lo, hi = line_key(line)
        left = max(x for x in cuts if x - lo <= ENDPOINT_TOLERANCE)
        right = min(x for x in cuts if hi - x <= ENDPOINT_TOLERANCE)
        if left >= right:
            raise ValueError('Rounding would collapse a T-mesh segment. Choose two distinct endpoints.')
        for side, old, new in (('from', lo, left), ('to', hi, right)):
            if 0. < abs(old - new) <= ENDPOINT_TOLERANCE:
                corrections.append(EndpointCorrection(axis, at, side, old, new))
        corrected.append({**line, 'from': left, 'to': right})
    return _complete_corners(merge_lines(corrected), knots), tuple(corrections)


def longer_intervals(base, lines, line):
    """Additional single-line trials, shortest first, for a rejected insertion."""
    knots = {'u': set(base.u_knots), 'v': set(base.v_knots)}
    cuts = _cuts(line, lines, knots, through=True)
    lo, hi = line['from'], line['to']
    options = sorted((lo - a + b - hi, a, b) for a in cuts if a <= lo
                     for b in cuts if b >= hi and (a, b) != (lo, hi))
    for _, left, right in options:
        yield merge_lines([{**row, 'from': left, 'to': right} if row is line else row for row in lines])
