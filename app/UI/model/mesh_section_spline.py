"""Fit an editable cubic NURBS with a certified bound to a contour interval."""

import numpy as np


_MAX_SPANS = 12
_MAX_SAMPLES = 512
_MAX_REFINEMENT = 3
_FAILED = 'The section spline cannot meet this tolerance with at most 12 cubic spans.'


def _split(poles, t):
    lerp = lambda a, b: (1. - t) * a + t * b
    a, b, c = lerp(poles[:-1], poles[1:])
    d, e = lerp(a, b), lerp(b, c)
    f = lerp(d, e)
    return np.asarray((poles[0], a, d, f)), np.asarray((f, e, c, poles[-1]))


def _subspan(poles, start, end):
    if start == 0. and end == 1.:
        return poles
    if end < 1.:
        poles, _ = _split(poles, end)
    if start > 0.:
        _, poles = _split(poles, start / end)
    return poles


def _certificate(poles, distance_limit, depth=_MAX_REFINEMENT):
    """Bound a cubic vector's norm by its Bézier control hull throughout."""
    bound = float(np.linalg.norm(poles, axis=1).max())
    if not depth or bound <= distance_limit:
        return bound
    left, right = _split(poles, .5)
    return max(_certificate(left, distance_limit, depth - 1),
               _certificate(right, distance_limit, depth - 1))


def _poles(samples, t, indices, axis, eps):
    u = t[indices]
    p = samples[indices]
    slopes = np.diff(p, axis=0) / np.diff(u)[:, None]
    tangent = np.empty_like(p)
    tangent[0], tangent[-1] = slopes[0], slopes[-1]
    if len(indices) > 2:
        tangent[1:-1] = (p[2:] - p[:-2]) / (u[2:] - u[:-2])[:, None]
    # Preserve a shared tangent at each knot while ensuring the axial
    # projection of every Bézier control polygon runs in contour order.
    along = slopes @ axis
    limits = np.concatenate((along[:1], np.minimum(along[:-1], along[1:]), along[-1:]))
    projection = tangent @ axis
    ratios = np.minimum(1., limits / np.maximum(projection, eps))
    tangent *= ratios[:, None]
    interval = np.diff(u)[:, None] / 3.
    return np.stack((p[:-1], p[:-1] + tangent[:-1] * interval,
                     p[1:] - tangent[1:] * interval, p[1:]), axis=1)


def _span_bound(samples, t, index, stop, poles, limit):
    largest = (0., index)
    duration = t[stop] - t[index]
    for i in range(index, stop):
        part = _subspan(poles, (t[i] - t[index]) / duration, (t[i+1] - t[index]) / duration)
        a, b = samples[i], samples[i+1]
        linear = np.asarray((a, a + (b - a) / 3., b - (b - a) / 3., b))
        # Sample and cubic are compared at corresponding times. The sup norm
        # of this difference is a valid bound in both directions, including
        # between all original input vertices.
        bound = _certificate(part - linear, limit)
        if bound > largest[0]:
            largest = (bound, i)
    return largest


def _replacement_station(indices, samples, t, estimates, limit):
    order = sorted(range(len(estimates)), key=lambda k: estimates[k][0], reverse=True)
    for k in order:
        e, worst = estimates[k]
        a, b = indices[k:k+2]
        if e <= limit:
            break
        if b - a <= 1:
            continue
        choices = [i for i in (worst, worst+1) if a < i < b]
        # At a peak both neighboring vertices can be in the span. Pick the
        # one farthest from the synchronized interpolation of the span ends.
        def deviation(i):
            straight = samples[a] + ((t[i] - t[a]) / (t[b] - t[a])) * (samples[b] - samples[a])
            return float(np.linalg.norm(samples[i] - straight)), -abs(i - (a+b)/2.)

        new = max(choices, key=deviation)
        return k + 1, new
    return None


def section_spline(samples, tolerance):
    """Return control points, knots, preview and conservative deviation.

    Only intervals monotonic along their endpoint chord are supported. This
    makes the fitted curve simple and avoids inventing loops near turns.
    """
    if not 3 <= len(samples) <= _MAX_SAMPLES:
        raise ValueError('A section spline needs 3–512 contour vertices.')
    a = samples[0]
    local = samples - a
    chord = local[-1]
    length = float(np.linalg.norm(chord))
    eps = max(1.e-10, 64. * np.spacing(max(1., float(np.max(np.abs(samples))))))
    if length <= eps:
        raise ValueError('The selected interval has coincident endpoints.')
    axis = chord / length
    steps = np.diff(local, axis=0)
    if np.any(steps @ axis <= eps):
        raise ValueError('The spline interval must progress along its endpoint chord without turning back.')
    chord_length = np.r_[0., np.cumsum(np.linalg.norm(steps, axis=1))]
    t = chord_length / chord_length[-1]
    mid = int(np.argmin(np.abs(t[1:-1] - .5))) + 1
    indices = [0, mid, len(samples)-1]
    min_limit = tolerance - 4. * eps
    if min_limit <= 0.:
        raise ValueError(_FAILED)
    while True:
        spans = _poles(local, t, indices, axis, eps)
        estimates = [_span_bound(local, t, int(start), int(end), controls, min_limit)
                     for start, end, controls in zip(indices[:-1], indices[1:], spans, strict=True)]
        bound = max(value for value, _ in estimates)
        if bound <= min_limit:
            break
        insertion = _replacement_station(indices, local, t, estimates, min_limit)
        if insertion is None or len(indices) - 1 >= _MAX_SPANS:
            raise ValueError(_FAILED)
        at, vertex = insertion
        indices.insert(at, vertex)
    # Shared endpoints and a consistent tangent define an initially C1
    # curve. Multiplicity 3 leaves both sides independently editable later.
    controls = np.vstack((spans[0, :1], spans[:, 1:].reshape(-1, 2))) + a
    controls[0], controls[-1] = samples[0], samples[-1]
    knots = (0.,) * 4 + tuple(value for k in indices[1:-1] for value in (float(t[k]),) * 3) + (1.,) * 4
    s = np.linspace(0., 1., 25)
    b = np.column_stack(((1.-s)**3, 3.*s*(1.-s)**2, 3.*s*s*(1.-s), s**3))
    preview = np.vstack([*(b[:-1] @ span for span in spans), spans[-1, -1:]]) + a
    preview[0], preview[-1] = samples[0], samples[-1]
    return tuple(tuple(map(float, xy)) for xy in controls), knots, preview, bound + 4. * eps
