"""Explicit, stable corner correspondence for compatible polygon Loft sections."""
import math

import build123d as cad
from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections
from OCP.TopoDS import TopoDS

from UI.model.geometry_references import make_reference, resolve_reference

_TOL = 1.e-7


def polygon_vertices(face, *, outer_only=False):
    if not outer_only and face.inner_wires():
        raise ValueError('Corner correspondence currently needs profiles without holes.')
    edges = list(face.outer_wire().order_edges())
    if not 3 <= len(edges) <= 64 or any(edge.geom_type != cad.GeomType.LINE for edge in edges):
        raise ValueError('Corner correspondence needs three to 64 straight profile sides.')
    points = [edge.position_at(0) for edge in edges]
    for i, point in enumerate(points):
        if (edges[i - 1].position_at(1) - point).length > _TOL:
            raise ValueError('Could not establish one closed polygon boundary.')
        if any((point - earlier).length <= _TOL for earlier in points[:i]):
            raise ValueError('The polygon repeats a corner.')
    return points


def _is_corner(vertices, index):
    point = vertices[index]
    forward = (vertices[(index + 1) % len(vertices)] - point).normalized()
    backward = (vertices[index - 1] - point).normalized()
    return abs(abs(forward.dot(backward)) - 1.) > 1.e-8


def corner_options(section_id, source, face, names=(), *, outer_only=False):
    from UI.model.parametric_sketch import ParametricSketch

    vertices = polygon_vertices(face, outer_only=outer_only)
    available = []
    for index, point in enumerate(vertices):
        if not _is_corner(vertices, index):
            continue
        if isinstance(source, ParametricSketch):
            state = source.constraint_status
            if state is None:
                continue
            matches = [name for name, position in state.points.items()
                       if (source.plane.from_local_coords((*position, 0.)) - point).length <= _TOL]
            if len(matches) == 1:
                available.append((matches[0], {'kind': 'sketch_point', 'feature_id': section_id,
                                               'name': matches[0]}, point))
        elif hasattr(source, 'solids') and source.solids():
            candidates = [i for i, vertex in enumerate(source.vertices())
                          if (vertex.center() - point).length <= _TOL
                          and any(corner.is_same(vertex) for corner in face.vertices())]
            if len(candidates) == 1:
                ref = make_reference(section_id, source, 'vertex', candidates[0], names, body_frame=True)
                available.append((f'Vertex {candidates[0] + 1}', ref, point))
    return available


def resolve_corner(ref, source_id, source, face, names, *, outer_only=False):
    if not isinstance(ref, dict) or ref.get('feature_id') != source_id:
        raise ValueError('Each matched corner must refer to the same source as its section.')
    if ref.get('kind') == 'sketch_point':
        from UI.model.parametric_sketch import ParametricSketch

        state = source.constraint_status if isinstance(source, ParametricSketch) else None
        name = ref.get('name')
        if state is None or not isinstance(name, str) or name not in state.points:
            raise ValueError('A matched sketch corner is no longer available.')
        point = source.plane.from_local_coords((*state.points[name], 0.))
    elif ref.get('kind') == 'vertex' and hasattr(source, 'vertices'):
        index = resolve_reference(ref, source, source_id, body_names=names)
        vertex = source.vertices()[index]
        if not any(item.is_same(vertex) for item in face.vertices()):
            raise ValueError('A saved corner no longer belongs to the selected Loft face.')
        point = vertex.center()
    else:
        raise ValueError('Match a named sketch point or a stable model vertex.')
    vertices = polygon_vertices(face, outer_only=outer_only)
    matches = [i for i, vertex in enumerate(vertices)
               if (vertex - point).length <= _TOL and _is_corner(vertices, i)]
    if len(matches) != 1:
        raise ValueError('A saved Loft corner is missing, smooth, or ambiguous.')
    return vertices[matches[0]]


def build_corner_matched_loft(profiles, picks):
    if not 2 <= len(profiles) <= 32 or len(picks) != len(profiles):
        raise ValueError('Match one corner per section for two to 32 ordered profiles.')
    axis = profiles[0].normal_at().normalized()
    centers = [profile.center() for profile in profiles]
    if (centers[-1] - centers[0]).dot(axis) < 0:
        axis = -axis
    if (any(abs(axis.dot(face.normal_at().normalized())) < 1. - 1.e-8 for face in profiles)
            or any((b - a).dot(axis) <= _TOL for a, b in zip(centers, centers[1:]))):
        raise ValueError('Corner correspondence requires ordered parallel section planes.')
    wires, count = [], None
    for face, chosen in zip(profiles, picks, strict=True):
        points = polygon_vertices(face)
        count = len(points) if count is None else count
        if count != len(points):
            raise ValueError('Loft corner correspondence needs the same side count in every section.')
        index = next((i for i, point in enumerate(points) if (point - chosen).length <= _TOL), None)
        if index is None or not _is_corner(points, index):
            raise ValueError('A chosen point is not a genuine profile corner.')
        ordered = [*points[index:], *points[:index]]
        start = ordered[0]
        area = sum((a - start).cross(b - start).dot(axis) for a, b in zip(ordered, ordered[1:]))
        if area < 0:
            ordered = [ordered[0], *reversed(ordered[1:])]
        wires.append(cad.Wire.make_polygon(ordered, close=True))
    maker = BRepOffsetAPI_ThruSections(True, False, 1.e-8)
    # All vertex pairs already have an explicit correspondence. Leave the
    # native compatibility matcher off so it cannot move the saved start seam.
    maker.CheckCompatibility(False)
    for wire in wires:
        maker.AddWire(wire.wrapped)
    maker.Build()
    if not maker.IsDone():
        raise ValueError('OCC could not build the explicitly matched polygon Loft.')
    solid = cad.Solid(TopoDS.Solid_s(maker.Shape()))
    if not solid.is_valid or not math.isfinite(solid.volume) or solid.volume <= 1.e-9:
        raise ValueError('The matched corners would produce an invalid Loft.')
    # Independently confirm the longitudinal seam reaches every chosen corner.
    start, end = picks[0], picks[-1]
    matches = []
    for edge in solid.edges():
        a, b = edge.position_at(0), edge.position_at(1)
        if min((a - start).length + (b - end).length,
               (b - start).length + (a - end).length) <= 4 * _TOL:
            matches.append(edge)
    if not any(all(edge.distance_to(cad.Vertex(*point)) <= 5 * _TOL for point in picks[1:-1])
               for edge in matches):
        raise ValueError('The native Loft did not preserve the requested corner seam.')
    return solid
