"""Radius points along one straight edge, independent of OCC edge orientation."""
import math

from build123d import GeomType

ARC_RADIUS_LAW = 'arc_radius_law'
ARC_RADIUS_ARCHIVE = 277


def arc_radius_archive_used(args):
    used = False
    for group in args.get('edge_groups') or ():
        if isinstance(group, dict) and ARC_RADIUS_LAW in group:
            if group[ARC_RADIUS_LAW] is not True or group.get('end_radius') is None or 'chord_length' in group:
                raise ValueError('Invalid circular-arc radius law.')
            used = True
    return used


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


def circular_endpoints(shape, edge):
    from OCP.BRepAdaptor import BRepAdaptor_Curve

    if edge.geom_type != GeomType.CIRCLE:
        raise ValueError('This radius law requires a native circular arc.')
    curve = BRepAdaptor_Curve(edge.wrapped)
    sweep = curve.LastParameter() - curve.FirstParameter()
    vertices = list(edge.vertices())
    owners = [unit for unit in shape.solids() if any(e.is_same(edge) for e in unit.edges())]
    if len(owners) != 1 or len(vertices) != 2 or not 1.e-6 < sweep < math.tau - 1.e-6:
        raise ValueError('Use an open circular arc on one solid with two distinct ends.')
    local = [tuple(v.moved(owners[0].location.inverse()).center()) for v in vertices]
    eps = max(1.e-8, edge.length * 1.e-9)
    axis = next((i for i in range(3) if abs(local[0][i] - local[1][i]) > eps), None)
    if axis is None:
        raise ValueError('The radius law arc has indistinguishable ends.')
    order = sorted(range(2), key=lambda i: local[i][axis])
    return tuple(tuple(vertices[i].center()) for i in order)


def arc_station_positions(shape, index, start, end, percentages):
    edge = shape.edges()[index]
    vertex = tuple(edge.position_at(0.))
    reverse = math.dist(vertex, start) > math.dist(vertex, end)
    return [tuple(edge.position_at(1. - p/100. if reverse else p/100.)) for p in percentages]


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


def radius_point_endpoints(shape, index, *, circular=False):
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet

    edge = shape.edges()[index]
    endpoints = circular_endpoints(shape, edge) if circular else straight_fillet_endpoints(edge)
    single_edge_contour(BRepFilletAPI_MakeFillet(shape.wrapped), edge)
    return endpoints


def add_point_radius_law(builder, edge, start_radius, end_radius, points, *, curved_source=None):
    from OCP.BRep import BRep_Tool
    from OCP.TColgp import TColgp_Array1OfPnt2d
    from OCP.gp import gp_Pnt2d

    start, end = (circular_endpoints(curved_source, edge) if curved_source is not None
                  else straight_fillet_endpoints(edge))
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
