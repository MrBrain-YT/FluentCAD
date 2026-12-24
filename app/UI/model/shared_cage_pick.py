"""Ray-picking against the displayed control cage, never the smooth B-rep."""

from dataclasses import dataclass

import numpy as np

from UI.model.form_shared_box import shared_face_chart


@dataclass(frozen=True)
class CageCellHit:
    side: int
    row: int
    col: int
    position: tuple


class SharedCageFacePicker:
    """Return one uniquely frontmost control cell, including warped quads."""

    def __init__(self, chart):
        keys = []
        triangles = []
        for side in range(6):
            rows = np.asarray(shared_face_chart(chart, side).control_rows, dtype=float)
            nrows, ncols, _ = rows.shape
            for j in range(nrows - 1):
                for i in range(ncols - 1):
                    a, b = rows[j, i], rows[j, i + 1]
                    c, d = rows[j + 1, i + 1], rows[j + 1, i]
                    keys.append((side, j, i))
                    # Triangulate the control polygon for picking only.
                    # Both triangles map back to one cage-cell identity.
                    triangles.extend(((a, b, c), (a, c, d)))
        v = np.asarray(triangles)
        self.keys = tuple(keys)
        self.start = v[:, 0]
        self.first = v[:, 1] - self.start
        self.second = v[:, 2] - self.start
        self.area_scale = np.linalg.norm(self.first, axis=1) * np.linalg.norm(self.second, axis=1)
        self.distance_tol = max(1.e-7, 1.e-10 * max(chart.size))

    def pick(self, origin, ray):
        origin, ray = np.asarray(origin, dtype=float), np.asarray(ray, dtype=float)
        if (origin.shape != (3,) or ray.shape != (3,) or not np.isfinite(origin).all()
                or not np.isfinite(ray).all()):
            return None
        magnitude = float(np.linalg.norm(ray))
        if not np.isfinite(magnitude) or magnitude <= 1.e-12:
            return None
        ray = ray / magnitude
        cross = np.cross(ray, self.second)
        determinant = np.einsum('ij,ij->i', self.first, cross)
        nonparallel = (self.area_scale > 1.e-16) & (np.abs(determinant) > self.area_scale * 1.e-11)
        # Keep barycentric tests inclusive so hits along a real cell seam
        # are seen by both candidates and refused, rather than index-tied.
        inv = np.divide(1., determinant, out=np.zeros_like(determinant), where=nonparallel)
        offset = origin - self.start
        u = inv * np.einsum('ij,ij->i', offset, cross)
        side_cross = np.cross(offset, self.first)
        v = inv * (side_cross @ ray)
        depth = inv * np.einsum('ij,ij->i', self.second, side_cross)
        hit = (nonparallel & np.isfinite(depth) & (depth >= 0.) & (u >= -1.e-9) & (v >= -1.e-9)
               & (u + v <= 1. + 1.e-9))
        if not np.any(hit):
            return None
        first = float(np.min(depth[hit]))
        front = np.flatnonzero(hit & (np.abs(depth - first) <= self.distance_tol))
        near = set(front // 2)
        if len(near) != 1:
            return None
        # The silhouette may meet an edge-on neighbor that has no ray
        # intersection of its own. Reject the shared boundary even then,
        # but allow the internal diagonal triangulating this same quad.
        external_edge = np.where(front % 2 == 0, v[front], u[front])
        if np.any(external_edge <= 1.e-8) or np.any(1. - u[front] - v[front] <= 1.e-8):
            return None
        cell, = near
        return CageCellHit(*self.keys[cell], tuple(origin + first * ray))
