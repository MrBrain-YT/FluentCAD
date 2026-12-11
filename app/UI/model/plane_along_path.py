"""Exact point and normal-plane stations on one oriented analytic CAD edge."""
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.geometry_references import make_reference, resolve_reference


def _require_path_edge(edge):
    if (not isinstance(edge, cad.Edge) or edge.geom_type not in (cad.GeomType.LINE, cad.GeomType.CIRCLE)
            or edge.is_closed or not math.isfinite(edge.length) or edge.length <= 1e-8):
        raise ValueError('Select one open straight edge or circular arc for the path.')
    if (edge.position_at(0) - edge.position_at(1)).length <= 1e-8:
        raise ValueError('The path must have two distinct endpoints.')


def path_plane_references(shape, feature_id, body_names, edge_index):
    edges = list(shape.edges())
    if type(edge_index) is not int or not 0 <= edge_index < len(edges):
        raise ValueError('Select one open straight edge or circular arc for the path.')
    edge = edges[edge_index]
    _require_path_edge(edge)
    position = edge.position_at(0)
    endpoints = [vertex for vertex in edge.vertices() if (vertex.center() - position).length <= 1e-7]
    vertices = list(shape.vertices())
    matches = [index for index, vertex in enumerate(vertices)
               if any(vertex.is_same(endpoint) for endpoint in endpoints)]
    if len(matches) != 1:
        raise ValueError('The start vertex of the path is missing or ambiguous.')
    return [make_reference(feature_id, shape, 'edge', edge_index, body_names, body_frame=True),
            make_reference(feature_id, shape, 'vertex', matches[0], body_names, body_frame=True)]


def resolve_path_frame(references, results, names):
    if (not isinstance(references, (list, tuple)) or len(references) != 2
            or any(not isinstance(ref, dict) for ref in references)
            or references[0].get('kind') != 'edge' or references[1].get('kind') != 'vertex'
            or references[0].get('feature_id') != references[1].get('feature_id')):
        raise ValueError('The path requires a stable edge and start vertex from the same solid.')
    edge_ref, start_ref = references
    source = edge_ref.get('feature_id')
    shape, names = results.get(source), names.get(source, ())
    if shape is None or not hasattr(shape, 'edges'):
        raise ValueError('The selected path edge is unavailable.')
    edge = list(shape.edges())[resolve_reference(edge_ref, shape, source, body_names=names)]
    _require_path_edge(edge)
    start = list(shape.vertices())[resolve_reference(start_ref, shape, source, body_names=names)]
    if not any(vertex.is_same(start) for vertex in edge.vertices()):
        raise ValueError('The saved start vertex is no longer an endpoint of the path.')
    identity = edge_ref.get('body_id')
    frame = (shape.solids()[names.index(identity)].location
             if identity is not None and names.count(identity) == 1 else None)
    return edge, start.center(), frame


def path_station(edge, start, mode, value):
    """Return the native arc-length station and whether the saved start follows edge orientation."""
    _require_path_edge(edge)
    length = edge.length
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


def point_along_edge(edge, start, mode, value):
    station, _ = path_station(edge, start, mode, value)
    return edge.position_at(station, cad.PositionMode.LENGTH)


def plane_along_edge(edge, start, mode, value, *, body_frame=None):
    station, at_start = path_station(edge, start, mode, value)
    point = edge.position_at(station, cad.PositionMode.LENGTH)
    direction = edge.tangent_at(station, cad.PositionMode.LENGTH) * (1 if at_start else -1)
    if edge.geom_type == cad.GeomType.CIRCLE:
        normal = BRepAdaptor_Curve(edge.wrapped).Circle().Axis().Direction()
        transverse = cad.Vector(normal.Coord())
    else:
        axes = [cad.Vector(1, 0, 0), cad.Vector(0, 1, 0), cad.Vector(0, 0, 1)]
        if body_frame is not None:
            origin = cad.Vertex(0, 0, 0).moved(body_frame).center()
            axes = [cad.Vertex(*axis).moved(body_frame).center() - origin for axis in axes]
        axis = min(axes, key=lambda candidate: round(abs(candidate.dot(direction)), 10))
        transverse = (axis - direction * axis.dot(direction)).normalized()
    return cad.Plane(point, x_dir=transverse, z_dir=direction)
