"""One exact tangent semicircle between two finite parallel sketch segments."""
import math

import build123d as cad


def _supports(plane, edges, tolerance):
    if len(edges) != 2 or any(edge.geom_type != cad.GeomType.LINE for edge in edges):
        raise ValueError('A parallel fillet needs two straight segments.')
    a, b = [plane.to_local_coords(edge.position_at(0)) for edge in edges]
    u, v = [plane.to_local_coords(edge.position_at(1)) - start for edge, start in zip(edges, (a, b))]
    if (min(u.length, v.length) <= tolerance or max(abs(a.Z), abs(b.Z), abs(u.Z), abs(v.Z)) > tolerance
            or u.cross(v).length > u.length * v.length * 1e-8):
        raise ValueError('The selected supports are not two planar parallel lines.')
    if (b - a).cross(u.normalized()).length <= 2 * tolerance:
        raise ValueError('Coincident lines cannot have a parallel fillet.')
    return a, b, u, v


def parallel_fillet_picks(plane, edges, picks, tolerance):
    if len(picks) != 2:
        raise ValueError('Click the first fillet station, then the part of the second line to keep.')
    a, b, u, v = _supports(plane, edges, tolerance)
    first, second = [plane.to_local_coords(point) for point in picks]
    station = (first - a).dot(u) / u.dot(u)
    at = a + u * station
    along = (second - at).dot(u.normalized())
    if abs(along) <= tolerance:
        raise ValueError('Click away from the contact station on the second line.')
    direction = 1 if along > 0 else -1
    end_a = 0 if direction > 0 else 1
    end_b = 0 if direction * u.dot(v) > 0 else 1
    return (end_a, end_b), station


def build_parallel_fillet(plane, edges, ends, station, tolerance):
    a, b, u, v = _supports(plane, edges, tolerance)
    if not math.isfinite(station):
        raise ValueError('The first fillet station must be finite.')
    first = a + u * station
    other = (first - b).dot(v) / v.dot(v)
    second = b + v * other
    for value, vector in ((station, u), (other, v)):
        if not tolerance < value * vector.length < vector.length - tolerance:
            raise ValueError('The fillet station must be inside both finite parallel lines.')

    retain = u.normalized() * (1 if ends[0] == 0 else -1)
    retained_second = v.normalized() * (1 if ends[1] == 0 else -1)
    if retain.dot(retained_second) < 1. - 1e-8:
        raise ValueError('The two kept ends must face the same direction along the supports.')
    radius = (first - second).length * .5
    halfway = (first + second) * .5 - retain * radius
    arc = cad.Edge.make_three_point_arc(*(plane.from_local_coords(point) for point in (first, halfway, second)))
    start_ray = plane.from_local_coords(first + retain) - plane.from_local_coords(first)
    if (abs(arc.radius - radius) > tolerance or arc.tangent_at(0).dot(start_ray) > -1. + 1e-8
            or arc.tangent_at(1).dot(start_ray) < 1. - 1e-8):
        raise ValueError('Could not verify an exact tangent parallel fillet.')
    cuts = [(value, 1.) if end == 0 else (0., value) for end, value in zip(ends, (station, other))]
    return arc, tuple(cuts)
