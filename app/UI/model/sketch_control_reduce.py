"""Approximate degree reduction with preserved endpoints and a deviation bound."""
from math import comb

import numpy as np
from scipy.interpolate import BSpline

from UI.model.nurbs import nurbs_data


def _bezier_spans(curve, breaks):
    """Split at all distinct interior knots without changing the source curve."""
    for knot in breaks[1:-1]:
        count = np.count_nonzero(curve.t == knot)
        if count < curve.k:
            curve = curve.insert_knot(knot, int(curve.k - count))
    return np.asarray([curve.c[i * curve.k:i * curve.k + curve.k + 1]
                       for i in range(len(breaks) - 1)])


def _bernstein_product(a, b):
    """Product of scalar Bernstein coefficients with vector Bernstein coefficients."""
    p, q = len(a) - 1, len(b) - 1
    result = np.zeros((p + q + 1, b.shape[1]))
    for i, a_i in enumerate(a):
        for j, b_j in enumerate(b):
            result[i + j] += a_i * b_j * (comb(p, i) * comb(q, j) / comb(p + q, i + j))
    return result


def _half(control):
    """Split Bernstein coefficients at the midpoint by de Casteljau."""
    left, right = [control[0]], [control[-1]]
    while len(control) > 1:
        control = .5 * (control[:-1] + control[1:])
        left.append(control[0])
        right.append(control[-1])
    return np.asarray(left), np.asarray(right[::-1])


def _bound_piece(numerator, weights, maximum, depth=0):
    # The normalized Bernstein basis is nonnegative, so the positive denominator
    # is bounded below by its smallest coefficient. The norm is convex.
    high = float(np.max(np.linalg.norm(numerator, axis=1)) / min(weights))
    if high <= maximum:
        return high
    ends = np.linalg.norm(numerator[[0, -1]], axis=1) / weights[[0, -1]]
    if depth >= 9 or np.max(ends) > maximum:
        raise ValueError('Reducing the degree exceeds the selected deviation limit.')
    left, right = _half(numerator)
    w_left, w_right = _half(weights)
    return max(_bound_piece(left, w_left, maximum, depth + 1),
               _bound_piece(right, w_right, maximum, depth + 1))


def reduce_control_degree(points, degree, knots, weights, tolerance):
    """Fit cubic poles, keeping both ends and their first derivatives.

    The output is nonrational. Its reported bound covers parameter-matched
    Euclidean deviation over the full interval, not just displayed samples.
    """
    if not np.isfinite(tolerance) or not 1e-8 <= tolerance <= 1e6:
        raise ValueError('Enter a deviation limit between 0.00000001 and 1000000 mm.')
    points, degree, knots, weights = nurbs_data(points, degree, knots, weights)
    if degree <= 3:
        raise ValueError('Choose an independent spline above degree 3.')
    # Translate away large coordinate offsets and normalize both the knot domain
    # and common rational weight scale for a better conditioned solve/check.
    origin = points[0]
    local = points - origin
    start, end = knots[0], knots[-1]
    normal_knots = (knots - start) / (end - start)
    breaks, multiplicities = np.unique(normal_knots, return_counts=True)
    if (np.any(np.diff(breaks) < 1e-8) or np.any(np.max(weights) / weights > 1e8)
            or np.max(np.abs(local)) > 1e8):
        raise ValueError('The spline data is too ill-conditioned for bounded degree reduction.')
    weights = weights / np.max(weights)
    source = BSpline(normal_knots, np.column_stack((local * weights[:, None], weights)), degree)
    repeated = np.clip(multiplicities[1:-1] - (degree - 3), 1, 3)
    target_knots = np.r_[np.zeros(4), np.repeat(breaks[1:-1], repeated), np.ones(4)]
    size = len(target_knots) - 4
    poles = np.empty((size, points.shape[1]))
    position = source([0., 1.])
    derivative = source([0., 1.], 1)
    ends = position[:, :-1] / position[:, -1:]
    tangents = (derivative[:, :-1] - ends * derivative[:, -1:]) / position[:, -1:]
    poles[0], poles[-1] = local[0], local[-1]
    poles[1] = poles[0] + tangents[0] * (target_knots[4] / 3)
    poles[-2] = poles[-1] - tangents[1] * ((1. - target_knots[-5]) / 3)
    if size > 4:
        nodes, quadrature = np.polynomial.legendre.leggauss(12)
        spans = np.diff(breaks)
        samples = (breaks[:-1, None] + spans[:, None] * (1. + nodes) / 2).ravel()
        importance = np.sqrt(spans[:, None] * quadrature).ravel()
        values = source(samples)
        samples = BSpline.design_matrix(samples, target_knots, 3).toarray()
        residual = values[:, :-1] / values[:, -1:] - samples[:, :2] @ poles[:2] - samples[:, -2:] @ poles[-2:]
        design = samples[:, 2:-2] * importance[:, None]
        try:
            coordinates, _, rank, singular = np.linalg.lstsq(design, residual * importance[:, None], rcond=1e-10)
        except np.linalg.LinAlgError as error:
            raise ValueError('Could not fit a stable cubic spline.') from error
        if rank != size - 4 or singular[-1] < singular[0] * 1e-8:
            raise ValueError('Could not fit a stable cubic spline.')
        poles[2:-2] = coordinates

    target = BSpline(target_knots, poles, 3)
    # P/W - Q = (P - WQ)/W in homogeneous coordinates. Bound its numerator
    # after lifting both terms to the same Bernstein degree on each knot span.
    bound = 0.
    # Include roundoff headroom for coefficient arithmetic and the world-space
    # reconstruction of the new controls. Fail closed near the requested limit.
    headroom = 256 * np.finfo(float).eps * (max(1., np.max(np.abs(points)))
                                             + max(1., np.max(np.abs(poles))) / min(weights))
    if not np.all(np.isfinite(poles)) or headroom >= tolerance:
        raise ValueError('Cannot verify the requested deviation limit for these coordinates.')
    for rational, cubic in zip(_bezier_spans(source, breaks), _bezier_spans(target, breaks)):
        w = rational[:, -1]
        numerator = _bernstein_product(np.ones(4), rational[:, :-1]) - _bernstein_product(w, cubic)
        bound = max(bound, _bound_piece(numerator, w, tolerance - headroom))
    deployed_knots = start + (end - start) * target_knots
    deployed_knots[:4], deployed_knots[-4:] = start, end
    for original, normalized in zip(np.unique(knots), breaks):
        deployed_knots[target_knots == normalized] = original
    result = nurbs_data(poles + origin, 3, deployed_knots, np.ones(size))
    return result, bound + headroom


def reduce_control_graph(graph, sketch_id, index, tolerance):
    from UI.model.sketch_control_refine import control_refinement_source, replace_control_frame

    params, entity, old = control_refinement_source(graph, sketch_id, index)
    data, bound = reduce_control_degree(*old, tolerance)
    return replace_control_frame(graph, sketch_id, params, entity, old, data), bound
