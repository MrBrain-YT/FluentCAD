"""Locate an original straight rail or circular rim of a native round trim."""
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve2d
from OCP.GeomAbs import GeomAbs_Line


def _edge_parameter_stations(edge, wall):
    pcurve = BRepAdaptor_Curve2d(edge.wrapped, wall.wrapped)
    if pcurve.GetType() != GeomAbs_Line:
        return None
    low, high = pcurve.FirstParameter(), pcurve.LastParameter()
    if not math.isfinite(low) or not math.isfinite(high) or low >= high:
        return None
    stations = (pcurve.Value(low).Coord(), pcurve.Value(high).Coord())
    return stations if all(math.isfinite(v) for station in stations for v in station) else None


def native_rectangular_edge(face, wire, *, axis, target, span, angular_radius, point, tolerance):
    """Match the finite native pcurve and require a unique physical endpoint owner."""
    eps = tolerance / angular_radius, tolerance
    kind = cad.GeomType.LINE if axis == 0 else cad.GeomType.CIRCLE
    candidates = []
    for edge in wire.edges():
        if edge.geom_type != kind or edge.is_closed:
            continue
        stations = _edge_parameter_stations(edge, face)
        if stations is None or any(abs(station[axis] - target) > eps[axis] for station in stations):
            continue
        ordered = sorted(station[1 - axis] for station in stations)
        if all(abs(a - b) <= eps[1 - axis] for a, b in zip(ordered, span, strict=True)):
            candidates.append(edge)
    witness = cad.Vertex(*point)
    nearby = [edge for edge in face.edges() if edge.distance_to(witness) <= tolerance]
    if (len(candidates) != 1 or len(nearby) != 1 or not nearby[0].is_same(candidates[0])
            or len(candidates[0].vertices()) != 2
            or any((vertex.center() - point).length <= 4. * tolerance for vertex in candidates[0].vertices())):
        raise ValueError('The ellipse endpoint has no single verified native wall edge.')
    return candidates[0]
