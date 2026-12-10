"""Radius points along one straight edge, independent of OCC edge orientation."""
import math

from build123d import GeomType

MAX_RADIUS_POINTS = 12
POINT_SPACING = .01  # percentage points, also the editor's resolution


def straight_fillet_endpoints(edge):
    if edge.geom_type != GeomType.LINE or edge.length <= 1e-6:
        raise ValueError('Radius points require one straight edge without a tangent chain.')
    endpoints = [tuple(vertex.center()) for vertex in edge.vertices()]
    if len(endpoints) != 2:
        raise ValueError('Radius points require an edge with two distinct ends.')
    # Choose the lower coordinate on the first axis that actually separates
    # the ends, ignoring numerical noise on coordinates that should coincide.
    epsilon = max(1e-8, edge.length * 1e-9)
    axis = next((i for i in range(3) if abs(endpoints[0][i] - endpoints[1][i]) > epsilon), None)
    if axis is None:
        raise ValueError('Radius points require an edge with two distinct ends.')
    return tuple(sorted(endpoints, key=lambda point: point[axis]))


def validated_radius_points(points):
    if len(points) > MAX_RADIUS_POINTS:
        raise ValueError(f'Use at most {MAX_RADIUS_POINTS} intermediate radius points.')
    for position, radius in points:
        if not math.isfinite(position) or not POINT_SPACING <= position <= 100 - POINT_SPACING:
            raise ValueError('Radius point positions must be between 0.01% and 99.99%.')
        if not math.isfinite(radius) or radius <= 1e-6:
            raise ValueError('Every radius point must have a positive radius.')
    ordered = tuple(sorted(points))
    if any(b[0] - a[0] < POINT_SPACING - 1e-9 for a, b in zip(ordered, ordered[1:])):
        raise ValueError('Give each radius point a different position.')
    return ordered


def single_edge_contour(builder, edge):
    builder.Add(edge.wrapped)
    contour = builder.Contour(edge.wrapped)
    if not contour or builder.NbEdges(contour) != 1:
        raise ValueError('Radius points require one straight edge without a tangent chain.')
    return contour


def radius_point_endpoints(shape, index):
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet

    edge = shape.edges()[index]
    endpoints = straight_fillet_endpoints(edge)
    single_edge_contour(BRepFilletAPI_MakeFillet(shape.wrapped), edge)
    return endpoints


def add_point_radius_law(builder, edge, start_radius, end_radius, points):
    from OCP.BRep import BRep_Tool
    from OCP.TColgp import TColgp_Array1OfPnt2d
    from OCP.gp import gp_Pnt2d

    start, end = straight_fillet_endpoints(edge)
    contour = single_edge_contour(builder, edge)
    vertex = BRep_Tool.Pnt_s(builder.FirstVertex(contour))
    first = vertex.X(), vertex.Y(), vertex.Z()
    spans = ((0., start_radius), *((position / 100, radius) for position, radius in points),
             (1., end_radius))
    if math.dist(first, start) > math.dist(first, end):
        spans = tuple((1. - position, radius) for position, radius in reversed(spans))
    law = TColgp_Array1OfPnt2d(1, len(spans))
    for i, (position, radius) in enumerate(spans, 1):
        law.SetValue(i, gp_Pnt2d(position, radius))
    builder.SetRadius(law, contour, 1)
