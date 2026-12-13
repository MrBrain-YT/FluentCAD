"""Exact point and normal-plane stations on one oriented analytic CAD edge."""
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.GeomAPI import GeomAPI_ProjectPointOnCurve
from OCP.gp import gp_Pnt, gp_Vec

from UI.model.curve_spans import native_curve
from UI.model.sketch_projection_curves import projectable_sketch_curves

from UI.model.geometry_references import make_reference, resolve_reference


OLD_PATH_TYPES = frozenset((cad.GeomType.LINE, cad.GeomType.CIRCLE))
NATIVE_PATH_TYPES = OLD_PATH_TYPES | {cad.GeomType.ELLIPSE, cad.GeomType.BEZIER, cad.GeomType.BSPLINE}


def _require_path_edge(edge, *, extended=False):
    if (not isinstance(edge, cad.Edge) or edge.geom_type not in (NATIVE_PATH_TYPES if extended else OLD_PATH_TYPES)
            or edge.is_closed or not math.isfinite(edge.length) or edge.length <= 1e-8):
        raise ValueError('Select one finite open line, arc, ellipse or spline path.' if extended
                         else 'Select one open straight edge or circular arc for the path.')
    if (edge.position_at(0) - edge.position_at(1)).length <= 1e-8:
        raise ValueError('The path must have two distinct endpoints.')


def path_plane_references(shape, feature_id, body_names, edge_index, *, extended=False):
    edges = list(shape.edges())
    if type(edge_index) is not int or not 0 <= edge_index < len(edges):
        raise ValueError('Select one open straight edge or circular arc for the path.')
    edge = edges[edge_index]
    _require_path_edge(edge, extended=extended)
    position = edge.position_at(0)
    endpoints = [vertex for vertex in edge.vertices() if (vertex.center() - position).length <= 1e-7]
    vertices = list(shape.vertices())
    matches = [index for index, vertex in enumerate(vertices)
               if any(vertex.is_same(endpoint) for endpoint in endpoints)]
    if len(matches) != 1:
        raise ValueError('The start vertex of the path is missing or ambiguous.')
    return [make_reference(feature_id, shape, 'edge', edge_index, body_names, body_frame=True),
            make_reference(feature_id, shape, 'vertex', matches[0], body_names, body_frame=True)]


def _named_path_edge(sketch, token):
    edges = [edge for name, edge in projectable_sketch_curves(sketch) if name == token]
    if len(edges) != 1:
        raise ValueError('The selected named sketch curve is missing or ambiguous.')
    edge, = edges
    _require_path_edge(edge, extended=True)
    return edge


def sketch_path_references(sketch, feature_id, token):
    edge = _named_path_edge(sketch, token)
    state = getattr(sketch, 'constraint_status', None)
    if state is None:
        raise ValueError('The sketch path needs a unique named start point.')
    start = edge.position_at(0)
    names = [name for name, point in state.points.items()
             if (sketch.plane.from_local_coords((*point, 0.)) - start).length <= 1e-7]
    if len(names) != 1:
        raise ValueError('The sketch path needs a unique named start point.')
    return [{'kind': 'sketch_curve', 'feature_id': feature_id, 'curve': token},
            {'kind': 'sketch_point', 'feature_id': feature_id, 'name': names[0]}]


def resolve_path_frame(references, results, names, *, extended=False):
    if (not isinstance(references, (list, tuple)) or len(references) != 2
            or any(not isinstance(ref, dict) for ref in references)
            or references[0].get('feature_id') != references[1].get('feature_id')):
        raise ValueError('The path requires a stable curve and start point from the same source.')
    source, endpoint = references
    if extended and source.get('kind') == 'sketch_curve' and endpoint.get('kind') == 'sketch_point':
        sketch = results.get(source.get('feature_id'))
        if sketch is None or not isinstance(getattr(sketch, 'plane', None), cad.Plane):
            raise ValueError('The selected planar sketch path is unavailable.')
        edge = _named_path_edge(sketch, source.get('curve'))
        state = getattr(sketch, 'constraint_status', None)
        if state is None or endpoint.get('name') not in state.points:
            raise ValueError('The saved sketch path start is unavailable.')
        start = sketch.plane.from_local_coords((*state.points[endpoint['name']], 0.))
        # The named planar sketch normal is an invariant, non-flipping axis
        # through spline inflections; it is not sampled from screen geometry.
        return edge, start, sketch.plane
    if source.get('kind') != 'edge' or endpoint.get('kind') != 'vertex':
        raise ValueError('The path requires a stable edge and start vertex from the same solid.')
    edge_ref, start_ref = references
    source = edge_ref.get('feature_id')
    shape, names = results.get(source), names.get(source, ())
    if shape is None or not hasattr(shape, 'edges'):
        raise ValueError('The selected path edge is unavailable.')
    edge = list(shape.edges())[resolve_reference(edge_ref, shape, source, body_names=names)]
    _require_path_edge(edge, extended=extended)
    start = list(shape.vertices())[resolve_reference(start_ref, shape, source, body_names=names)]
    if not any(vertex.is_same(start) for vertex in edge.vertices()):
        raise ValueError('The saved start vertex is no longer an endpoint of the path.')
    identity = edge_ref.get('body_id')
    frame = (shape.solids()[names.index(identity)].location
             if identity is not None and names.count(identity) == 1 else None)
    return edge, start.center(), frame


def native_path_length(edge):
    adaptor = edge.geom_adaptor()
    return GCPnts_AbscissaPoint.Length_s(adaptor, adaptor.FirstParameter(), adaptor.LastParameter(), 1e-10)


def _native_path_sample(edge, station):
    adaptor = edge.geom_adaptor()
    first, last = adaptor.FirstParameter(), adaptor.LastParameter()
    length = native_path_length(edge)
    arc = station if edge.is_forward else length - station
    if arc <= 1e-10:
        parameter = first
    elif arc >= length - 1e-10:
        parameter = last
    else:
        solution = GCPnts_AbscissaPoint(1e-10, adaptor, arc, first)
        if not solution.IsDone():
            raise ValueError('The selected curve has no stable arc-length station.')
        parameter = solution.Parameter()
    return adaptor, parameter


def _native_derivative(adaptor, parameter):
    point, derivative = gp_Pnt(), gp_Vec()
    try:
        adaptor.D1(parameter, point, derivative)
    except RuntimeError as exc:
        raise ValueError('The selected station has no stable tangent.') from exc
    tangent = cad.Vector(derivative.Coord())
    if not all(math.isfinite(value) for value in tangent) or tangent.length < 1e-9:
        raise ValueError('The selected station has no stable tangent.')
    return cad.Vector(point.Coord()), tangent.normalized()


def _transported_axis(adaptor, parameter, forward, axes):
    """Rotation-minimizing display frame with exact origin and tangent."""
    a, b = adaptor.FirstParameter(), adaptor.LastParameter()
    start, finish = (a, b) if forward else (b, a)
    _, direction = _native_derivative(adaptor, start)
    if not forward:
        direction = -direction
    basis = min(axes, key=lambda axis: round(abs(axis.dot(direction)), 10))
    axis = (basis - direction * basis.dot(direction)).normalized()
    fraction = (parameter - start) / (finish - start)
    stations = [start + (finish - start) * i / 48 for i in range(1, 49) if i / 48 < fraction]
    if abs(parameter - start) > 1e-13:
        stations.append(parameter)
    for station in stations:
        _, target = _native_derivative(adaptor, station)
        if not forward:
            target = -target
        dot = min(1., max(-1., direction.dot(target)))
        if dot < -1. + 1e-9:
            raise ValueError('The curve reverses its tangent too sharply to orient this plane.')
        cross = direction.cross(target)
        moved = axis + cross.cross(axis) + cross.cross(cross.cross(axis)) * (1. / (1. + dot))
        axis = (moved - target * moved.dot(target)).normalized()
        direction = target
    return axis


def path_station(edge, start, mode, value, *, extended=False):
    """Return the native arc-length station and whether the saved start follows edge orientation."""
    _require_path_edge(edge, extended=extended)
    length = native_path_length(edge) if extended else edge.length
    if not math.isfinite(value):
        raise ValueError('The path position must be finite.')
    if mode == 'relative':
        if not 0 <= value <= 1:
            raise ValueError('Relative position must be between 0 and 1.')
        distance = length * value
    elif mode == 'distance':
        if not 0 <= value <= length + 1e-8 * max(length, 1.):
            raise ValueError('Distance must lie within the selected path.')
        distance = min(value, length)
    else:
        raise ValueError('Choose Relative position or Distance along path.')
    tolerance = max(1e-7, length * 1e-9)
    at_start = (edge.position_at(0) - start).length <= tolerance
    at_end = (edge.position_at(1) - start).length <= tolerance
    if at_start == at_end:
        raise ValueError('The saved start vertex is no longer an unambiguous endpoint.')
    return (distance if at_start else length - distance), at_start


def object_station(edge, start, target):
    """Require one exact contact with the finite curve and return arc length from the saved start."""
    _, forward = path_station(edge, start, 'relative', 0., extended=True)
    curve, first, last = native_curve(edge)
    tolerance = max(1e-7, 1e-9 * edge.length)
    projector = GeomAPI_ProjectPointOnCurve(target.to_pnt(), curve, first, last)
    params = [projector.Parameter(i) for i in range(1, projector.NbPoints() + 1)
              if projector.Distance(i) <= tolerance]
    params.extend(param for param in (first, last) if curve.Value(param).Distance(target.to_pnt()) <= tolerance)
    unique = []
    eps = max(1e-10, abs(last - first) * 1e-8)
    for param in sorted(params):
        if not unique or abs(param - unique[-1]) > eps:
            unique.append(param)
    if len(unique) != 1:
        raise ValueError('The point must meet the path at exactly one station.')
    param = min(last, max(first, unique[0]))
    length = GCPnts_AbscissaPoint.Length_s(edge.geom_adaptor(), first, param, 1e-10)
    path_length = native_path_length(edge)
    if not math.isfinite(length):
        raise ValueError('The point has no finite arc-length station.')
    direction = edge.is_forward == forward
    distance = length if direction else path_length - length
    return min(path_length, max(0., distance))


def point_along_edge(edge, start, mode, value, *, extended=False):
    station, _ = path_station(edge, start, mode, value, extended=extended)
    if extended:
        adaptor, parameter = _native_path_sample(edge, station)
        return cad.Vector(adaptor.Value(parameter).Coord())
    return edge.position_at(station, cad.PositionMode.LENGTH)


def plane_along_edge(edge, start, mode, value, *, body_frame=None, extended=False):
    station, at_start = path_station(edge, start, mode, value, extended=extended)
    if extended:
        path_adaptor, parameter = _native_path_sample(edge, station)
        point, derivative = _native_derivative(path_adaptor, parameter)
        forward = edge.is_forward == at_start
        direction = derivative if forward else -derivative
    else:
        point = edge.position_at(station, cad.PositionMode.LENGTH)
        direction = edge.tangent_at(station, cad.PositionMode.LENGTH) * (1 if at_start else -1)
    if not all(math.isfinite(value) for value in direction) or direction.length < 1e-9:
        raise ValueError('The selected station has no stable tangent.')
    if edge.geom_type in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE):
        adaptor = BRepAdaptor_Curve(edge.wrapped)
        conic = adaptor.Circle() if edge.geom_type == cad.GeomType.CIRCLE else adaptor.Ellipse()
        transverse = cad.Vector(conic.Axis().Direction().Coord())
    elif isinstance(body_frame, cad.Plane):
        transverse = body_frame.z_dir
    else:
        axes = [cad.Vector(1, 0, 0), cad.Vector(0, 1, 0), cad.Vector(0, 0, 1)]
        if body_frame is not None:
            origin = cad.Vertex(0, 0, 0).moved(body_frame).center()
            axes = [cad.Vertex(*axis).moved(body_frame).center() - origin for axis in axes]
        if extended and edge.geom_type in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE):
            transverse = _transported_axis(path_adaptor, parameter, forward, axes)
        else:
            axis = min(axes, key=lambda candidate: round(abs(candidate.dot(direction)), 10))
            transverse = (axis - direction * axis.dot(direction)).normalized()
    return cad.Plane(point, x_dir=transverse, z_dir=direction)
