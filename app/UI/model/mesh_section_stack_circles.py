"""Verified analytic circles in a stack without silently changing nearby profiles."""
from dataclasses import dataclass
import math

import numpy as np

from UI.model.mesh_section_fit import fit_mesh_section_curve


@dataclass(frozen=True)
class StationCircle:
    contour: int
    center: tuple[float, float]
    radius: float
    deviation: float

    def preview(self, segments=96):
        theta = np.linspace(0., 2. * math.pi, segments + 1)
        points = np.asarray(self.center) + self.radius * np.column_stack((np.cos(theta), np.sin(theta)))
        points[-1] = points[0]
        return points


def _cross(a, b):
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


def _edge_distance(p, q, a, b):
    """Minimum squared distance from N points to N segments."""
    edge = b - a
    length2 = np.einsum('ij,ij->i', edge, edge)
    # Broadcast the single source segment where necessary. All section
    # edge endpoints are finite, distinct points from the reviewed kernel.
    first, second = p - a, q - a
    def point_squared(offset):
        t = np.clip(np.einsum('ij,ij->i', offset, edge) / length2, 0., 1.)
        delta = offset - t[:, None] * edge
        return np.einsum('ij,ij->i', delta, delta)
    return np.minimum(point_squared(first), point_squared(second))


def contour_clearance(left, right, *, cancelled=None):
    """True distance between two piecewise linear boundaries in a local chart."""
    stopped = cancelled or (lambda: False)
    first, second = (np.asarray(item, dtype=np.float64) for item in (left, right))
    if (first.ndim != 2 or second.ndim != 2 or first.shape[1] != 2 or second.shape[1] != 2
            or len(first) < 2 or len(second) < 2 or not (np.isfinite(first).all() and np.isfinite(second).all())):
        raise ValueError('Choose valid section boundaries for circle fitting.')
    anchor = first[0].copy()
    first, second = first - anchor, second - anchor
    a, b = second[:-1], second[1:]
    right_vec = b - a
    if np.any(np.linalg.norm(right_vec, axis=1) == 0.) or np.any(np.linalg.norm(np.diff(first, axis=0), axis=1) == 0.):
        raise ValueError('Choose valid section boundaries for circle fitting.')
    span = max(1., float(np.max(np.abs(first))), float(np.max(np.abs(second))))
    tolerance = 64. * np.spacing(span) * span
    result = np.inf
    for p, q in zip(first[:-1], first[1:], strict=True):
        if stopped():
            return None
        vec = q - p
        s, t = _cross(vec, a - p), _cross(vec, b - p)
        u, v = _cross(right_vec, p - a), _cross(right_vec, q - a)
        first_crosses = ((s <= tolerance) & (t >= -tolerance)) | ((s >= -tolerance) & (t <= tolerance))
        second_crosses = ((u <= tolerance) & (v >= -tolerance)) | ((u >= -tolerance) & (v <= tolerance))
        overlap = ((np.minimum(a, b) <= np.maximum(p, q)) & (np.maximum(a, b) >= np.minimum(p, q))).all(axis=1)
        if np.any(first_crosses & second_crosses & overlap):
            return 0.
        p_world, q_world = np.broadcast_to(p, a.shape), np.broadcast_to(q, a.shape)
        errors = np.minimum(_edge_distance(p_world, q_world, a, b), _edge_distance(a, b, p_world, q_world))
        result = min(result, float(errors.min()))
    return max(0., math.sqrt(result) - 64. * np.spacing(span))


def reviewed_station_circles(paths, tolerance, *, cancelled=None):
    """Keep polygonal contours when fitting fails or would alter topology."""
    if type(tolerance) not in (int, float) or not math.isfinite(tolerance) or not 0. <= tolerance <= 1000.:
        raise ValueError('Choose a supported circle fitting tolerance.')
    if not tolerance:
        return (), 0
    stopped = cancelled or (lambda: False)
    potential = {}
    for i, raw in enumerate(paths):
        if stopped():
            return None
        if not 9 <= len(raw) <= 129 or not np.array_equal(raw[0], raw[-1]):
            continue
        try:
            fit = fit_mesh_section_curve(raw, 0, len(raw) - 2, 'circle', tolerance)
        except ValueError:
            continue
        if fit.radius is None or fit.deviation > min(tolerance, fit.radius * .05):
            continue
        radial = np.asarray(raw) - np.asarray(fit.points[0])
        angles = np.unwrap(np.arctan2(radial[:, 1], radial[:, 0]))
        if np.max(np.abs(np.diff(angles))) > math.pi / 3.:
            continue
        potential[i] = StationCircle(i, fit.points[0], fit.radius, fit.deviation)
    rejected = set()
    for i, candidate in potential.items():
        for j, other in enumerate(paths):
            if stopped():
                return None
            if i == j or j in potential and j < i:
                continue
            distance = contour_clearance(paths[i], other, cancelled=stopped)
            if distance is None:
                return None
            motion = candidate.deviation + (potential[j].deviation if j in potential else 0.)
            margin = max(1.e-9, 128. * np.spacing(max(candidate.radius, *(abs(x) for x in candidate.center))))
            if distance <= motion + margin:
                rejected.add(i)
                if j in potential:
                    rejected.add(j)
    return tuple(circle for i, circle in potential.items() if i not in rejected), len(rejected)


def station_review_paths(station):
    projected = {circle.contour: circle.preview() for circle in station.circles}
    return tuple(projected[i] if i in projected else np.asarray(raw) for i, raw in enumerate(station.paths))
