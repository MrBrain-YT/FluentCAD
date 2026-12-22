"""Finite line projection onto a native strictly convex polygonal planar face."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np

from UI.model.convex_surface_stitch import convex_planar_boundary
from UI.model.sketch_rectangle_closest import _merge_collinear
from UI.model.surface_body import SurfaceBody


PLANAR_CONVEX_CLOSEST = 'closest_planar_convex_line'
PLANAR_CONVEX_CLOSEST_ARCHIVE = 325
_TOL = 1.e-7


def _det(a, b):
    return float(a[0] * b[1] - a[1] * b[0])


@dataclass(frozen=True)
class PolygonFrame:
    origin: cad.Vector
    x_axis: cad.Vector
    y_axis: cad.Vector
    vertices: np.ndarray

    @classmethod
    def from_face(cls, face):
        try:
            _, _, corners = convex_planar_boundary(SurfaceBody(face))
        except ValueError as exc:
            raise ValueError('Closest Point requires one strictly convex planar polygon without holes for this boundary path.') from exc
        origin = corners[0]
        x = (corners[1] - origin).normalized()
        y = face.normal_at().cross(x).normalized()
        points = np.asarray([((point-origin).dot(x), (point-origin).dot(y)) for point in corners], dtype=float)
        # One supporting halfplane per directed edge. Normalize orientation
        # rather than relying on native face traversal order.
        area = sum(_det(a, b) for a, b in zip(points, np.roll(points, -1, axis=0), strict=True)) / 2.
        if area < 0:
            points = points[::-1].copy()
        edges = np.roll(points, -1, axis=0) - points
        for anchor, direction in zip(points, edges, strict=True):
            distances = np.asarray([_det(direction, point-anchor) / np.linalg.norm(direction) for point in points])
            if np.min(distances) < -_TOL:
                raise ValueError('The polygon does not have a certified convex supporting boundary.')
        return cls(origin, x, y, points)

    @property
    def directions(self):
        return np.roll(self.vertices, -1, axis=0) - self.vertices

    def coordinates(self, world):
        p = world - self.origin
        return np.asarray((p.dot(self.x_axis), p.dot(self.y_axis)), dtype=float)

    def point(self, coordinates):
        return self.origin + self.x_axis * float(coordinates[0]) + self.y_axis * float(coordinates[1])

    def nearest(self, point):
        """Return the unique convex nearest point using its boundary segments."""
        anchors = self.vertices
        vectors = self.directions
        if all(_det(direction, point-anchor) >= -1.e-12 for anchor, direction in zip(anchors, vectors, strict=True)):
            return point
        squares = np.sum(vectors * vectors, axis=1)
        parameters = np.clip(np.sum((point-anchors)*vectors, axis=1)/squares, 0., 1.)
        feet = anchors + parameters[:, None] * vectors
        values = np.sum((feet - point)**2, axis=1)
        nearest = feet[int(np.argmin(values))]
        # Ties are allowed only where adjacent features meet at the same
        # unique point. Do not select different feet by enumeration order.
        near = feet[np.abs(values-np.min(values)) <= max(1.e-14, float(np.min(values)) * 1.e-13)]
        if any(np.linalg.norm(candidate-nearest) > _TOL for candidate in near):
            raise ValueError('Could not establish a unique polygon nearest point.')
        return nearest

    def events(self, first, last):
        """All possible changes of the active closest feature.

        The Voronoi decomposition of a strictly convex polygon consists of
        its interior, outward edge strips bounded by perpendicular endpoint
        rays, and outward vertex cones. Every relevant boundary is thus
        among the edge's supporting line and its two endpoint perpendiculars.
        Their intersections with a line can be computed without sampling.
        """
        delta = last-first
        times = {0., 1.}
        for a, direction in zip(self.vertices, self.directions, strict=True):
            halfplanes = ((_det(direction, first-a), _det(direction, delta)),
                          (np.dot(direction, first-a), np.dot(direction, delta)),
                          (np.dot(direction, first-a-direction), np.dot(direction, delta)))
            for value, slope in halfplanes:
                if abs(slope) <= 1.e-15:
                    continue
                t = -float(value/slope)
                if 0. < t < 1.:
                    times.add(t)
        return tuple(sorted(times))


def nearest_segment_on_convex_polygon(edge, face):
    if edge.geom_type != cad.GeomType.LINE or not edge.is_valid or edge.length <= _TOL:
        raise ValueError('Choose a named straight segment for convex-polygon Closest Point.')
    frame = PolygonFrame.from_face(face)
    first, last = (frame.coordinates(edge.position_at(t)) for t in (0., 1.))
    delta = last-first
    if not np.isfinite(np.concatenate((first, last))).all():
        raise ValueError('The polygon projection coordinates are invalid.')
    times = frame.events(first, last)
    projected = [frame.nearest(first+t*delta) for t in times]
    # Each active-feature region is convex and its nearest-point map is
    # affine. The midpoint check prevents numerical degeneracy at nearly
    # simultaneous breakpoints from fabricating a false regime transition.
    for t0, t1, a, b in zip(times[:-1], times[1:], projected[:-1], projected[1:], strict=True):
        midpoint = frame.nearest(first+(t0+t1)*.5*delta)
        if np.linalg.norm(midpoint-(a+b)*.5) > _TOL:
            raise ValueError('The polygon nearest path does not have a certified affine region decomposition.')
    points = _merge_collinear(projected)
    if len(points) < 2:
        raise ValueError('Closest Point on the polygon projects the segment to a point, not a curve.')
    pieces = tuple(cad.Edge.make_line(frame.point(a), frame.point(b)) for a, b in zip(points, points[1:]))
    if (len(pieces) > 16 or any(piece.geom_type != cad.GeomType.LINE or not piece.is_valid for piece in pieces)
            or not math.isclose(sum(piece.length for piece in pieces),
                                sum(np.linalg.norm(b-a) for a,b in zip(points, points[1:])),
                                rel_tol=1.e-10, abs_tol=_TOL)):
        raise ValueError('The convex-polygon closest path exceeds its native edge limit or is invalid.')
    for t in sorted({*times, *((a+b)/2. for a,b in zip(times,times[1:]))}):
        witness = cad.Vertex(*edge.position_at(t))
        expected = cad.Vertex(*frame.point(frame.nearest(first+t*delta)))
        if (min(item.distance_to(expected) for item in pieces) > _TOL or face.distance_to(expected) > _TOL
                or abs(min(item.distance_to(witness) for item in pieces)-face.distance_to(witness)) > _TOL):
            raise ValueError('The polygon closest path failed its finite face certificate.')
    return pieces
