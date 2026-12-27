"""Certify one bounded rational metric minimum when the full box is not convex."""
from dataclasses import dataclass
import math

import numpy as np
from scipy.optimize import minimize

from UI.model.sketch_bezier_point_projection import _minimum, _snap_box
from UI.model.sketch_rational_bezier_point_projection import _RationalMetric, _UNCERTIFIED

_BOX = (0., 1., 0., 1.)
_MAX_DEPTH = 17
_MAX_BOXES = 1_200
_LOCAL_RADII = (.24, .14, .085)
_ROUNDOFF = 2.e-10


@dataclass(frozen=True)
class IsolatedPointCertificate:
    uv: tuple[float, float]
    bounds: tuple[float, float, float, float]
    local_margin: float
    outside_boxes: int


def _split(net, axis, ratio):
    """Split the homogeneous control net without interpolation or refitting."""
    levels = np.moveaxis(net, axis, 0).copy()
    left, right = np.empty_like(levels), np.empty_like(levels)
    left[0], right[-1] = levels[0], levels[-1]
    for index in range(1, len(levels)):
        levels = (1.-ratio)*levels[:-1] + ratio*levels[1:]
        left[index], right[-index-1] = levels[0], levels[-1]
    return np.moveaxis(left, 0, axis), np.moveaxis(right, 0, axis)


def _crop(net, bounds):
    for axis, (low, high) in enumerate(zip(bounds[::2], bounds[1::2], strict=True)):
        if not 0. <= low < high <= 1.:
            raise ValueError(_UNCERTIFIED)
        if high < 1.:
            net, _ = _split(net, axis, high)
        if low > 0.:
            _, net = _split(net, axis, low/high)
    return net


def _parts(net):
    weights = net[..., 3:]
    if not np.isfinite(net).all() or float(weights.min()) <= 0.:
        raise ValueError(_UNCERTIFIED)
    return net[..., :3]/weights, weights


def _box_bound(net):
    points, _ = _parts(net)
    # In a positive-weight chart every value is a nonnegative affine
    # combination of these Euclidean control points. Its AABB therefore
    # encloses the exact residual surface, including every unseen station.
    low = np.min(points, axis=(0, 1))
    high = np.max(points, axis=(0, 1))
    pad = _ROUNDOFF*(1.+float(np.max(np.abs(points))))
    closest = np.maximum(np.maximum(low-pad, -high-pad), 0.)
    lower = .5*float(closest@closest)-pad
    return lower, high-low


def _complement(bounds):
    u0, u1, v0, v1 = bounds
    return tuple(box for box in ((0., u0, 0., 1.), (u1, 1., 0., 1.), (u0, u1, 0., v0), (u0, u1, v1, 1.))
                 if box[0] < box[1] and box[2] < box[3])


def _exclude_complement(net, bounds, upper):
    work = [(0, _crop(net, box)) for box in _complement(bounds)]
    examined, excluded = 0, 0
    while work:
        depth, piece = work.pop()
        lower, _ = _box_bound(piece)
        examined += 1
        if not math.isfinite(lower) or examined > _MAX_BOXES:
            raise ValueError(_UNCERTIFIED)
        if lower > upper:
            excluded += 1
            continue
        if depth >= _MAX_DEPTH:
            raise ValueError(_UNCERTIFIED)
        # Alternate axes in normalized chart coordinates. Every child
        # lies in the original complement; boundary points are covered.
        left, right = _split(piece, depth % 2, .5)
        work.extend(((depth+1, left), (depth+1, right)))
    return excluded


def _candidate_centers(metric):
    candidates = []
    for start_u in (.16, .5, .84):
        for start_v in (.16, .5, .84):
            result = minimize(metric.objective, (start_u, start_v), jac=True, method='L-BFGS-B',
                              bounds=((0., 1.), (0., 1.)),
                              options={'maxiter': 80, 'ftol': 1.e-15, 'gtol': 1.e-14})
            if np.isfinite(result.x).all() and all(0. <= x <= 1. for x in result.x):
                candidate = _snap_box(result.x)
                if not any(np.linalg.norm(np.asarray(candidate)-point) <= 1.e-6 for _, point in candidates):
                    value = metric.objective(candidate)[0]
                    if math.isfinite(value):
                        candidates.append((value, np.asarray(candidate)))
    return [point for _, point in sorted(candidates, key=lambda row: row[0])[:3]]


def certify_isolated_rational_minimum(metric, world_scale):
    """Prove strict convexity locally and strictly exclude the entire rest."""
    net = np.concatenate((metric.weighted_residual, metric.weight), axis=2)
    for center in _candidate_centers(metric):
        for span in _LOCAL_RADII:
            bounds = tuple(x for coordinate in center for x in (
                max(0., float(coordinate)-span), min(1., float(coordinate)+span)))
            if bounds == _BOX:
                continue
            try:
                local = _RationalMetric.from_nets(*_parts(_crop(net, bounds)))
                margin = local.positivity_margin()
                uv = _minimum(local, margin, world_scale)
                if any((x == 0. and low != 0.) or (x == 1. and high != 1.)
                       for x, low, high in zip(uv, bounds[::2], bounds[1::2], strict=True)):
                    continue  # Cannot isolate a minimizer on an artificial internal cut.
                mapped = tuple(low+x*(high-low) for x, low, high in zip(uv, bounds[::2], bounds[1::2], strict=True))
                value = metric.objective(mapped)[0]
                if not math.isfinite(value):
                    continue
                outside = _exclude_complement(net, bounds, value+_ROUNDOFF*(1.+abs(value)))
                if outside:
                    return IsolatedPointCertificate(mapped, bounds, margin, outside)
            except (ValueError, RuntimeError, np.linalg.LinAlgError):
                continue
    raise ValueError(_UNCERTIFIED)
