"""Conservative proof for a two-sided regular open Bézier-based offset."""
import math

import build123d as cad
import numpy as np


def regular_spline_candidate(edges, refs):
    if not 1 <= len(refs) <= 16 or any(name not in edges for name, _ in refs):
        return False
    source = [edges[name] for name, _ in refs]
    return (any(edge.geom_type == cad.GeomType.BEZIER for edge in source)
            and all(edge.geom_type in (cad.GeomType.LINE, cad.GeomType.BEZIER) and not edge.is_closed
                    for edge in source))


def _bisect_poles(poles):
    first, last = [], []
    while len(poles) > 1:
        first.append(poles[0])
        last.append(poles[-1])
        poles = (poles[:-1] + poles[1:]) * .5
    return np.asarray([*first, poles[0]]), np.asarray([poles[0], *reversed(last)])


def _prove_speed_and_curvature(poles, across, distance):
    degree = len(poles) - 1
    v = degree * np.diff(poles, axis=0)
    a = (degree - 1) * np.diff(v, axis=0)
    pending = [(v, a, 0)]
    while pending:
        flow, acceleration, depth = pending.pop()
        minimum_speed = float(np.min(flow @ across))
        top_acceleration = float(np.max(np.linalg.norm(acceleration, axis=1)))
        # Derivative controls enclose their Bézier derivative functions.
        # Positive chord speed certifies no fold. |a|/|v|² bounds curvature;
        # away from the curvature limit both offset tangents keep that sign.
        if minimum_speed > 1e-8 and distance * top_acceleration < .995 * minimum_speed**2:
            continue
        if depth == 7:
            raise ValueError('This spline distance cannot be certified regular on both sides. Use a smaller distance.')
        pending.extend((x, y, depth + 1) for x, y in zip(_bisect_poles(flow), _bisect_poles(acceleration)))


def prove_regular_offset_chain(plane, edges, refs, distance, tolerance):
    if not math.isfinite(distance) or distance <= tolerance or not regular_spline_candidate(edges, refs):
        raise ValueError('Choose an open straight/Bézier chain and a positive two-sided distance.')
    local = [plane.to_local_coords(edges[name]) for name, _ in refs]
    local = [edge.reversed() if reverse else edge for edge, (_, reverse) in zip(local, refs)]
    chord = local[-1].position_at(1) - local[0].position_at(0)
    if chord.length <= tolerance:
        raise ValueError('A regular two-sided spline chain cannot close on itself.')
    direction = chord.normalized()
    for a, b in zip(local, local[1:]):
        if (a.position_at(1) - b.position_at(0)).length > tolerance or a.tangent_at(1).dot(b.tangent_at(0)) < 1. - 1e-8:
            raise ValueError('Both spline sides need a tangent chain without corners or gaps.')
    across = np.asarray(tuple(direction))
    for edge in local:
        if edge.geom_type == cad.GeomType.LINE:
            if edge.tangent_at(.5).dot(direction) <= 1e-8:
                raise ValueError('A straight segment turns back along the regular spline chain.')
            continue
        adaptor = edge.geom_adaptor()
        if abs(adaptor.FirstParameter()) > 1e-9 or abs(adaptor.LastParameter() - 1.) > 1e-9:
            raise ValueError('Both spline sides need complete authored Bézier segments.')
        curve = adaptor.Bezier()
        if curve.IsRational() or not 2 <= curve.Degree() <= 5:
            raise ValueError('Both spline sides need polynomial Bézier segments of degree two through five.')
        points = np.asarray([curve.Pole(i).Coord() for i in range(1, curve.NbPoles() + 1)])
        _prove_speed_and_curvature(points if edge.is_forward else points[::-1], across, distance)
