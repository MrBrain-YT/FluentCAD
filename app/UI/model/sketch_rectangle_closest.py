"""Finite nearest-point image of a straight segment on a trimmed rectangle."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np

from UI.model.surface_body import SurfaceBody, rectangular_surface_edges


PLANAR_RECTANGLE_CLOSEST = 'closest_planar_rectangle_line'
PLANAR_RECTANGLE_CLOSEST_ARCHIVE = 323
_TOL = 1.e-7


@dataclass(frozen=True)
class RectangleFrame:
    origin: cad.Vector
    u: cad.Vector
    v: cad.Vector
    width: float
    height: float

    @classmethod
    def from_face(cls, face):
        try:
            edges = rectangular_surface_edges(SurfaceBody(face))
        except ValueError as exc:
            raise ValueError('Closest Point requires one rectangular planar face without holes for this boundary path.') from exc
        a, b, _, d = (item.position_at(0.) for item in edges)
        x, y = b - a, d - a
        u, v = x.normalized(), y.normalized()
        if abs(u.dot(v)) > 1.e-10 or x.length <= _TOL or y.length <= _TOL:
            raise ValueError('Choose a nondegenerate rectangular planar support.')
        return cls(a, u, v, x.length, y.length)

    @property
    def bounds(self):
        return np.asarray((self.width, self.height), dtype=float)

    def coordinates(self, point):
        relative = point - self.origin
        return np.asarray((relative.dot(self.u), relative.dot(self.v)), dtype=float)

    def point(self, coordinates):
        return self.origin + float(coordinates[0]) * self.u + float(coordinates[1]) * self.v


def _clip_events(first, last, extent):
    delta = last - first
    cuts = {0., 1.}
    for a, d, bound in zip(first, delta, extent, strict=True):
        if abs(d) <= 1.e-14:
            continue
        for threshold in (0., bound):
            t = (threshold - a) / d
            if 0. < t < 1.:
                cuts.add(float(t))
    return sorted(cuts)


def _merge_collinear(points, *, tolerance=_TOL):
    unique = []
    for p in points:
        if unique and np.linalg.norm(p - unique[-1]) <= tolerance:
            continue
        while len(unique) >= 2:
            a = unique[-1] - unique[-2]
            b = p - unique[-1]
            if (np.dot(a, b) <= 0. or abs(float(a[0] * b[1] - a[1] * b[0])) >
                    1.e-12 * float(np.linalg.norm(a) * np.linalg.norm(b))):
                break
            unique.pop()
        unique.append(p)
    return unique


def nearest_segment_on_rectangle(edge, face):
    """Split at exact clamp regime transitions and keep a directed native path.

    In the orthonormal coordinates of a finite rectangle the squared distance
    is separable. The unique minimizing point clamps each affine source
    coordinate independently. Consequently its entire image is piecewise
    linear, possibly with stationary endpoint intervals, and can be captured
    without approximating any geometry or extending beyond the trim.
    """
    if edge.geom_type != cad.GeomType.LINE or not edge.is_valid or edge.length <= _TOL:
        raise ValueError('Choose a named straight segment for rectangular Closest Point.')
    frame = RectangleFrame.from_face(face)
    first, last = (frame.coordinates(edge.position_at(t)) for t in (0., 1.))
    limits = frame.bounds
    if not np.isfinite(np.concatenate((first, last, limits))).all():
        raise ValueError('The rectangular projection coordinates are invalid.')
    cuts = _clip_events(first, last, limits)
    delta = last - first
    clamped = [np.clip(first + t * delta, 0., limits) for t in cuts]
    unique = _merge_collinear(clamped)
    if len(unique) < 2:
        raise ValueError('Closest Point on the rectangle projects the segment to a point, not a curve.')
    pieces = tuple(cad.Edge.make_line(frame.point(a), frame.point(b))
                   for a, b in zip(unique, unique[1:]))
    if (len(pieces) > 5 or any(not item.is_valid or item.geom_type != cad.GeomType.LINE for item in pieces)
            or not math.isclose(sum(item.length for item in pieces),
                                sum(np.linalg.norm(b - a) for a, b in zip(unique, unique[1:])),
                                rel_tol=1.e-10, abs_tol=_TOL)):
        raise ValueError('Could not construct the native rectangular closest path.')
    # The affine proof accounts for the full input, including a stationary
    # clamp interval. Independently validate the BREP against both supports.
    for t in sorted({*cuts, *((a+b)/2. for a, b in zip(cuts, cuts[1:]))}):
        witness = cad.Vertex(*edge.position_at(t))
        expected = frame.point(np.clip(first + t * delta, 0., limits))
        point = cad.Vertex(*expected)
        if (min(item.distance_to(point) for item in pieces) > _TOL
                or face.distance_to(point) > _TOL
                or abs(min(item.distance_to(witness) for item in pieces) - face.distance_to(witness)) > _TOL):
            raise ValueError('The rectangular closest path failed its finite face certificate.')
    return pieces
