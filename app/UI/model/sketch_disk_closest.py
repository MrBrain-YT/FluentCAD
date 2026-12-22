"""Finite nearest-point image of a straight segment on a circular planar disk."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.sketch_trimmed_round_closest import NativeAxes, _curve_arc


PLANAR_DISK_CLOSEST = 'closest_planar_disk_line'
PLANAR_DISK_CLOSEST_ARCHIVE = 324
_TOL = 1.e-7


@dataclass(frozen=True)
class DiskFrame:
    axes: NativeAxes
    radius: float

    @classmethod
    def from_face(cls, face):
        if (not isinstance(face, cad.Face) or not face.is_valid or face.geom_type != cad.GeomType.PLANE
                or face.inner_wires() or not face.outer_wire().is_closed):
            raise ValueError('Closest Point requires one circular planar disk without holes for this boundary path.')
        edges = tuple(face.edges())
        if len(edges) != 1 or edges[0].geom_type != cad.GeomType.CIRCLE or not edges[0].is_closed:
            raise ValueError('Closest Point requires one circular planar disk without holes for this boundary path.')
        circle = BRepAdaptor_Curve(edges[0].wrapped).Circle()
        axes, radius = NativeAxes.of(circle), circle.Radius()
        if (not math.isfinite(radius) or radius <= _TOL
                or axes.normal.cross(face.normal_at()).length > 1.e-10
                or not math.isclose(face.area, math.pi * radius**2, rel_tol=1.e-9, abs_tol=_TOL)):
            raise ValueError('The selected disk has an invalid circular trim.')
        return cls(axes, radius)

    def coordinates(self, world):
        return np.asarray(self.axes.coords(world)[:2], dtype=float)

    def mapped(self, point):
        return self.axes.center + self.axes.x * float(point[0]) + self.axes.y * float(point[1])

    def clamp(self, point):
        length = float(np.linalg.norm(point))
        return point if length <= self.radius else point * (self.radius / length)


def _events(first, delta, radius):
    squared = float(np.dot(delta, delta))
    if squared <= _TOL**2:
        return (0., 1.)
    # Compute the two radial crossings with a geometric rather than expanded
    # quadratic discriminant; this avoids cancellation for remote endpoints.
    midpoint = -float(np.dot(first, delta)) / squared
    closest = first + midpoint * delta
    gap = radius**2 - float(np.dot(closest, closest))
    if gap <= 0.:
        return (0., 1.)  # disjoint or tangent, no finite inside interval.
    halfspan = math.sqrt(gap / squared)
    return tuple(sorted({0., 1., *(t for t in (midpoint - halfspan, midpoint + halfspan) if 0. < t < 1.)}))


def nearest_segment_on_disk(edge, face):
    """The unique minimum on a convex disk is radial clamp in its plane.

    Every regime is proven from the two line/circle roots. Inside the disk
    the image is straight; outside, a directed radial image follows the rim.
    A stationary interval contributes no zero-length edge.
    """
    if edge.geom_type != cad.GeomType.LINE or not edge.is_valid or edge.length <= _TOL:
        raise ValueError('Choose a named straight segment for circular-disk Closest Point.')
    frame = DiskFrame.from_face(face)
    first, last = (frame.coordinates(edge.position_at(t)) for t in (0., 1.))
    delta, radius = last - first, frame.radius
    if not np.isfinite(np.concatenate((first, last, delta))).all():
        raise ValueError('The circular closest projection coordinates are invalid.')
    cuts = _events(first, delta, radius)
    result = []
    for low, high in zip(cuts, cuts[1:]):
        a, b = (first + t * delta for t in (low, high))
        middle = first + (low + high) / 2. * delta
        mapped_a, mapped_b = (frame.clamp(p) for p in (a, b))
        if np.linalg.norm(mapped_b - mapped_a) <= _TOL:
            continue
        if (np.linalg.norm(middle) < radius * (1.-1.e-12)
                or max(np.linalg.norm(a), np.linalg.norm(b)) <= radius):
            piece = cad.Edge.make_line(frame.mapped(mapped_a), frame.mapped(mapped_b))
        else:
            if min(np.linalg.norm(a), np.linalg.norm(b)) <= _TOL:
                raise ValueError('Could not establish a finite angular interval on the disk.')
            begin = math.atan2(a[1], a[0])
            sweep = math.atan2(float(a[0]*b[1] - a[1]*b[0]), float(np.dot(a, b)))
            if abs(sweep) >= math.pi - 1.e-10:
                raise ValueError('Could not establish a finite angular interval on the disk.')
            piece = _curve_arc(frame.axes.center, frame.axes.x, frame.axes.y, radius, begin, sweep, _TOL)
        result.append(piece)
    if not result:
        raise ValueError('Closest Point on the disk projects the segment to a point, not a curve.')
    if (len(result) > 3 or any(not item.is_valid for item in result)
            or any((a.position_at(1.) - b.position_at(0.)).length > _TOL for a, b in zip(result, result[1:]))):
        raise ValueError('Could not construct a connected native circular closest path.')
    for t in sorted({*cuts, *((a+b)/2. for a, b in zip(cuts, cuts[1:]))}):
        witness = cad.Vertex(*edge.position_at(t))
        expected = cad.Vertex(*frame.mapped(frame.clamp(first + t * delta)))
        if (min(item.distance_to(expected) for item in result) > _TOL or face.distance_to(expected) > _TOL
                or abs(min(item.distance_to(witness) for item in result) - face.distance_to(witness)) > _TOL):
            raise ValueError('The circular closest path failed its finite face certificate.')
    return tuple(result)
