"""Conservative bidirectional surface-deviation certificate for indexed meshes."""
from dataclasses import dataclass
import math

import numpy as np
from scipy.spatial import cKDTree


MAX_CERTIFIED_TRIANGLES = 25_000
_MAX_CELLS = 75_000
_MAX_DEPTH = 9


class SurfaceDeviationUncertified(ValueError):
    """A valid candidate could not be proven inside the requested bound."""


def validate_surface_limit(limit):
    if type(limit) not in (int,float) or not math.isfinite(limit) or not 1.e-6<=limit<=1.e6:
        raise ValueError('Enter a surface deviation from 0.000001 to 1,000,000 mm.')


@dataclass(frozen=True)
class SurfaceDeviation:
    source_to_result: float
    result_to_source: float

    @property
    def maximum(self):
        return max(self.source_to_result, self.result_to_source)


def _point_distances(points, targets):
    """All 3 query vertices against each candidate closed convex triangle."""
    a, b, c = targets.transpose(1, 0, 2)
    ab, ac = b - a, c - a
    origins = points[None, :, :] - a[:, None, :]
    normal = np.cross(ab, ac)
    scale2 = np.einsum('ij,ij->i', normal, normal)
    if np.any(scale2 <= 0.):
        raise ValueError('A degenerate facet cannot certify surface deviation.')
    dist = np.einsum('ikj,ij->ik', origins, normal)
    cross_ab = np.cross(ab[:, None, :], origins)
    cross_ac = np.cross(origins, ac[:, None, :])
    v = np.einsum('ikj,ij->ik', cross_ab, normal) / scale2[:, None]
    u = np.einsum('ikj,ij->ik', cross_ac, normal) / scale2[:, None]
    # Exclude numerically ambiguous edges from the plane-only branch.
    local_scale = np.maximum(np.einsum('ij,ij->i', ab, ab), np.einsum('ij,ij->i', ac, ac))
    robust = scale2 > (local_scale * 1.e-8) ** 2
    interior = robust[:, None] & (u > 1.e-10) & (v > 1.e-10) & (u + v < 1. - 1.e-10)
    best = np.where(interior, dist * dist / scale2[:, None], np.inf)
    for start, end in ((a, b), (b, c), (c, a)):
        edge = end - start
        length2 = np.einsum('ij,ij->i', edge, edge)
        delta = points[None, :, :] - start[:, None, :]
        t = np.clip(np.einsum('ikj,ij->ik', delta, edge) / length2[:, None], 0., 1.)
        vector = delta - t[:, :, None] * edge[:, None, :]
        best = np.minimum(best, np.einsum('ikj,ikj->ik', vector, vector))
    return np.sqrt(best)


def _triangle_key(triangle):
    # Identical triangles get an exact zero bound even with reversed winding.
    return tuple(sorted(tuple(row) for row in triangle))


def _directed(source, target, limit, cancelled):
    index = cKDTree(target.mean(axis=1))
    target_keys = {_triangle_key(triangle) for triangle in target}
    scale = max(1., float(np.abs(source).max()), float(np.abs(target).max()))
    rounding = scale * np.finfo(float).eps * 256.
    nodes, bound = 0, 0.
    k = min(len(target), 10)
    for triangle in source:
        if cancelled is not None and cancelled():
            return None
        if _triangle_key(triangle) in target_keys:
            continue
        stack = [(triangle, 0)]
        while stack:
            cell, depth = stack.pop()
            nodes += 1
            if nodes > _MAX_CELLS:
                raise SurfaceDeviationUncertified('Could not certify surface deviation within the comparison budget.')
            if nodes % 64 == 0 and cancelled is not None and cancelled():
                return None
            _, candidates = index.query(cell[0] + (cell - cell[0]).mean(axis=0), k=k)
            candidates = target[np.atleast_1d(candidates)]
            # Distance to one convex triangle is convex. If all cell
            # vertices fall within its distance tube, every point does.
            upper = float(_point_distances(cell, candidates).max(axis=1).min()) + rounding
            if upper <= limit:
                bound = max(bound, upper)
                continue
            if depth >= _MAX_DEPTH:
                raise SurfaceDeviationUncertified('Could not certify the result within the requested surface deviation.')
            a, b, c = cell
            ab, bc, ca = a + (b - a) / 2., b + (c - b) / 2., c + (a - c) / 2.
            stack.extend((np.stack(rows), depth + 1) for rows in
                         ((a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca)))
    return bound


def certify_surface_deviation(source, result, limit, *, cancelled=None):
    """Prove both sides using conservative bounds; uncertainty is a rejection."""
    validate_surface_limit(limit)
    if max(source.triangle_count, result.triangle_count) > MAX_CERTIFIED_TRIANGLES:
        raise ValueError('Surface deviation certification supports up to 25,000 triangles per mesh.')
    if cancelled is not None and cancelled():
        return None
    before, after = source.points[source.faces], result.points[result.faces]
    forward = _directed(before, after, limit, cancelled)
    if forward is None:
        return None
    reverse = _directed(after, before, limit, cancelled)
    return None if reverse is None else SurfaceDeviation(forward, reverse)
