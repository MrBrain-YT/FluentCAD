"""Exact point and normal-plane stations on one oriented analytic CAD edge."""
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.GeomAPI import GeomAPI_ProjectPointOnCurve
from OCP.gp import gp_Pnt, gp_Vec

from UI.model.curve_spans import native_curve
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.inline_spatial_path import INLINE_PATH_END, inline_path_references, resolve_inline_path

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


def _is_explicit_clamped_open_nurbs(entity, points):
    degree, knots = entity.get('degree'), entity.get('knots')
    if (type(degree) is not int or degree < 1 or len(points) <= degree
            or not isinstance(knots, (list, tuple)) or len(knots) != len(points) + degree + 1
            or not all(type(knot) in (float, int) and math.isfinite(knot) for knot in knots)):
        return False
    return (knots[0] == knots[degree] < knots[degree + 1]
            and knots[-degree - 2] < knots[-degree - 1] == knots[-1]
            and all(a <= b for a, b in zip(knots, knots[1:])))


def _authored_start_at_coincident_point(sketch, token, coincident_names):
    """Distinguish source topology from unrelated points at the same coordinates."""
    from UI.model.sketch_projection_curves import sketch_curve_name

    entities, tools = getattr(sketch, 'entities', ()), getattr(sketch, 'tools', ())
    if len(entities) != len(tools):
        return None
    matches = []
    for entity, tool in zip(entities, tools, strict=True):
        kind = entity.get('type')
        points = entity.get('points', ())
        if (entity.get('curve_spans') or getattr(tool, 'corner_limits', {})
                or not all(isinstance(point, str) for point in points)):
            continue
        if kind in ('line', 'arc'):
            expected = 2 if kind == 'line' else 3
            if len(points) == expected and sketch_curve_name(entity, 0) == token:
                matches.append(points[:2])
        elif kind == 'fit_spline' and not entity.get('fit_closed'):
            for segment in range(len(points) - 1):
                if sketch_curve_name(entity, segment) == token:
                    matches.append(points[segment:segment + 2])
        elif kind == 'nurbs' and _is_explicit_clamped_open_nurbs(entity, points):
            if sketch_curve_name(entity, 0) == token:
                matches.append((points[0], points[-1]))
    if len(matches) != 1:
        return None
    authored = [name for name in matches[0] if name in coincident_names]
    return authored[0] if len(authored) == 1 else None


def sketch_path_references(sketch, feature_id, token):
    if isinstance(token, str) and token.startswith('inline3d:'):
        return inline_path_references(sketch, feature_id, token)
    edge = _named_path_edge(sketch, token)
    state = getattr(sketch, 'constraint_status', None)
    if state is None:
        raise ValueError('The sketch path needs a unique named start point.')
    start = edge.position_at(0)
    names = [name for name, point in state.points.items()
             if (sketch.plane.from_local_coords((*point, 0.)) - start).length <= 1e-7]
    name = names[0] if len(names) == 1 else None
    if len(names) > 1:
        name = _authored_start_at_coincident_point(sketch, token, names)
    if name is None:
        raise ValueError('The sketch path needs a unique named start point.')
    return [{'kind': 'sketch_curve', 'feature_id': feature_id, 'curve': token},
            {'kind': 'sketch_point', 'feature_id': feature_id, 'name': name}]


def resolve_path_frame(references, results, names, *, extended=False, tolerance=0.05, allow_inline_reverse=False):
    if (not isinstance(references, (list, tuple)) or len(references) != 2
            or any(not isinstance(ref, dict) for ref in references)
            or references[0].get('feature_id') != references[1].get('feature_id')):
        raise ValueError('The path requires a stable curve and start point from the same source.')
    from UI.model.reverse_spatial_path import REVERSE_SINGLE_END, resolve_reversed_inline_path

    source, endpoint = references
    if endpoint.get('kind') == REVERSE_SINGLE_END:
        if not (extended and allow_inline_reverse and source.get('kind') == 'sketch_curve'):
            raise ValueError('The reversed 3D route is only supported for path points and planes.')
        return resolve_reversed_inline_path(references, results)
    if extended and source.get('kind') == 'sketch_curve' and endpoint.get('kind') == INLINE_PATH_END:
        return resolve_inline_path(source, endpoint, results)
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
    edge = list(shape.edges())[resolve_reference(edge_ref, shape, source, tolerance=tolerance, body_names=names)]
    _require_path_edge(edge, extended=extended)
    start = list(shape.vertices())[resolve_reference(start_ref, shape, source, tolerance=tolerance, body_names=names)]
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


def _object_stations(edge, start, target):
    """Return every proven station for this target on one finite edge."""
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
    path_length = native_path_length(edge)
    direction = edge.is_forward == forward
    stations = []
    for value in unique:
        param = min(last, max(first, value))
        length = GCPnts_AbscissaPoint.Length_s(edge.geom_adaptor(), first, param, 1e-10)
        if not math.isfinite(length):
            raise ValueError('The point has no finite arc-length station.')
        distance = length if direction else path_length - length
        stations.append(min(path_length, max(0., distance)))
    return tuple(stations)


def object_station(edge, start, target):
    """Require one exact contact with the finite curve from the saved start."""
    stations = _object_stations(edge, start, target)
    if len(stations) != 1:
        raise ValueError('The point must meet the path at exactly one station.')
    return stations[0]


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


PATH_CHAIN = 'path_chain'


def _chain_curves(sketch, tokens):
    from UI.model.thin_tangent_chain import candidate_curves

    if (not 2 <= len(tokens) <= 32 or any(not isinstance(token, str) or not token for token in tokens)
            or len(set(tokens)) != len(tokens)):
        raise ValueError('Select 2–32 different curves in one open planar sketch path.')
    curves = candidate_curves(sketch, wanted=set(tokens))
    if len(curves) != len(tokens):
        raise ValueError('A path segment is hidden from the sketch topology, missing, or ambiguous.')
    for edge in curves.values():
        _require_path_edge(edge, extended=True)
    return curves


def _ordered_path_chain(sketch, tokens):
    from UI.model.sketch_offset import order_offset_chain

    curves = _chain_curves(sketch, tokens)
    try:
        ordered = order_offset_chain(curves, tokens[0])
    except ValueError as exc:
        raise ValueError('Select one connected open chain with no branches.') from exc
    edges = tuple(curves[token].reversed() if reverse else curves[token] for token, reverse in ordered)
    if (edges[0].position_at(0) - edges[-1].position_at(1)).length <= 1.e-7:
        raise ValueError('A construction path chain must be open.')
    return tuple(token for token, _ in ordered), edges


def sketch_chain_references(sketch, feature_id, tokens):
    ordered, edges = _ordered_path_chain(sketch, tokens)
    state = getattr(sketch, 'constraint_status', None)
    start = edges[0].position_at(0)
    points = state.points if state is not None else {}
    matching = [name for name, point in points.items()
                if (sketch.plane.from_local_coords((*point, 0.)) - start).length <= 1.e-7]
    start_name = matching[0] if len(matching) == 1 else None
    if len(matching) > 1:
        # The chain may have reversed the first source edge. The set
        # of coordinate matches above was measured at the directed
        # chain endpoint, not the authored edge's arbitrary station zero.
        start_name = _authored_start_at_coincident_point(sketch, ordered[0], matching)
    if start_name is None:
        raise ValueError('The path chain needs one unique named start point.')
    saved = [{'kind': 'sketch_curve', 'feature_id': feature_id, 'curve': token} for token in ordered]
    return [*saved, {'kind': 'sketch_point', 'feature_id': feature_id, 'name': start_name}]


def _resolve_sketch_path_chain(references, results):
    if (not isinstance(references, (list, tuple)) or not 3 <= len(references) <= 33
            or any(not isinstance(ref, dict) for ref in references)
            or len({ref.get('feature_id') for ref in references if isinstance(ref.get('feature_id'), str)}) != 1
            or any(not isinstance(ref.get('feature_id'), str) for ref in references)
            or any(ref.get('kind') != 'sketch_curve' for ref in references[:-1])
            or references[-1].get('kind') != 'sketch_point'
            or not isinstance(references[-1].get('name'), str)):
        raise ValueError('A chain requires named curves and one named endpoint from the same sketch.')
    sketch = results.get(references[0]['feature_id'])
    tokens = tuple(ref.get('curve') for ref in references[:-1])
    ordered, edges = _ordered_path_chain(sketch, tokens)
    state = getattr(sketch, 'constraint_status', None)
    point = state.points.get(references[-1].get('name')) if state is not None else None
    if point is None:
        raise ValueError('The saved path chain start is unavailable.')
    start = sketch.plane.from_local_coords((*point, 0.))
    first = (edges[0].position_at(0) - start).length <= 1.e-7
    last = (edges[-1].position_at(1) - start).length <= 1.e-7
    if first == last:
        raise ValueError('The saved path chain start is no longer one endpoint.')
    if last:
        ordered = ordered[::-1]
        edges = tuple(edge.reversed() for edge in reversed(edges))
    if ordered != tokens:
        raise ValueError('The saved path chain segment order changed.')
    return edges, sketch.plane


def _solid_chain_order(named):
    from UI.model.sketch_offset import order_offset_chain

    for edge in named.values():
        _require_path_edge(edge, extended=True)
    ordered = order_offset_chain(named, next(iter(named)))
    edges = tuple(named[key].reversed() if reverse else named[key] for key, reverse in ordered)
    if (edges[0].position_at(0) - edges[-1].position_at(1)).length <= 1.e-7:
        raise ValueError('A construction path chain must be open.')
    return tuple(key for key, _ in ordered), edges


def solid_chain_references(shape, feature_id, body_names, edge_indices):
    edges = list(shape.edges())
    indices = tuple(sorted(edge_indices))
    if (not 2 <= len(indices) <= 32 or len(set(indices)) != len(indices)
            or any(type(index) is not int or not 0 <= index < len(edges) for index in indices)):
        raise ValueError('Select 2–32 different open solid edges from one body.')
    keys, ordered = _solid_chain_order({str(index): edges[index] for index in indices})
    start = ordered[0].position_at(0)
    endpoints = [vertex for vertex in ordered[0].vertices() if (vertex.center() - start).length <= 1.e-7]
    hits = [i for i, vertex in enumerate(shape.vertices()) if any(vertex.is_same(item) for item in endpoints)]
    if len(hits) != 1:
        raise ValueError('The path chain needs one unique start vertex.')
    refs = [make_reference(feature_id, shape, 'edge', int(key), body_names, body_frame=True) for key in keys]
    refs.append(make_reference(feature_id, shape, 'vertex', hits[0], body_names, body_frame=True))
    resolve_path_chain(refs, {feature_id: shape}, {feature_id: body_names})
    return refs


def _solid_chain_frame(edges, location):
    origin = edges[0].position_at(0)
    direction = (edges[0].position_at(1) - origin).normalized()
    zero = cad.Vertex(0., 0., 0.).moved(location).center()
    axes = tuple(cad.Vertex(*axis).moved(location).center() - zero for axis in ((1, 0, 0), (0, 1, 0), (0, 0, 1)))
    probe = next((normal for edge in edges for t in (0., .5, 1.)
                  if (normal := direction.cross(edge.position_at(t) - origin)).length > 1.e-7), None)
    if probe is None:
        axis = min(axes, key=lambda basis: round(abs(basis.dot(direction)), 10))
        probe = axis - direction * axis.dot(direction)
    normal = probe.normalized()
    facing = max(axes, key=lambda basis: round(abs(normal.dot(basis)), 10))
    if normal.dot(facing) < 0.:
        normal = -normal
    frame = cad.Plane(origin, x_dir=direction, z_dir=normal)
    from OCP.Geom import Geom_TrimmedCurve
    from OCP.GeomConvert import GeomConvert

    # Inspect the exact, trimmed curve control net. BREP bounding-box
    # tolerances and viewport triangulation must not change path eligibility.
    for edge in edges:
        curve, first, last = native_curve(edge)
        spline = GeomConvert.CurveToBSplineCurve_s(Geom_TrimmedCurve(curve, first, last))
        if any(abs((cad.Vector(spline.Pole(i).Coord()) - origin).dot(normal)) > 1.e-6
               for i in range(1, spline.NbPoles() + 1)):
            raise ValueError('Select solid edges lying in one plane for this path chain.')
    return frame


def _resolve_solid_path_chain(references, results, names, *, tolerance=0.05):
    shape_id = references[0].get('feature_id')
    body_id = references[0].get('body_id')
    if (not isinstance(shape_id, str) or not isinstance(body_id, str)
            or any((ref.get('feature_id'), ref.get('body_id')) != (shape_id, body_id)
                   or ref.get('version') != 3 or ref.get('body_frame') is not True for ref in references)
            or any(ref.get('kind') != 'edge' for ref in references[:-1])
            or references[-1].get('kind') != 'vertex'):
        raise ValueError('A solid path chain needs stable edges and a start vertex from one body.')
    shape, body_names = results.get(shape_id), tuple(names.get(shape_id, ()))
    if shape is None or body_names.count(body_id) != 1:
        raise ValueError('The solid path chain body is no longer available.')
    all_edges, all_vertices = list(shape.edges()), list(shape.vertices())
    indices = tuple(resolve_reference(ref, shape, shape_id, tolerance=tolerance, body_names=body_names)
                    for ref in references[:-1])
    if len(set(indices)) != len(indices):
        raise ValueError('Solid path chain edges merged or became ambiguous.')
    order, edges = _solid_chain_order({str(index): all_edges[index] for index in indices})
    vertex = all_vertices[resolve_reference(references[-1], shape, shape_id, tolerance=tolerance,
                                           body_names=body_names)]
    start = vertex.center()
    first = (edges[0].position_at(0) - start).length <= 1.e-7
    last = (edges[-1].position_at(1) - start).length <= 1.e-7
    if first == last:
        raise ValueError('The saved path chain start is no longer one endpoint.')
    if last:
        order = order[::-1]
        edges = tuple(edge.reversed() for edge in reversed(edges))
    if order != tuple(map(str, indices)) or not any(v.is_same(vertex) for v in edges[0].vertices()):
        raise ValueError('The saved solid path chain topology or segment order changed.')
    location = shape.solids()[body_names.index(body_id)].location
    return edges, _solid_chain_frame(edges, location)


def resolve_path_chain(references, results, names, *, tolerance=0.05, allow_inline=False):
    if not (isinstance(references, (list, tuple)) and 3 <= len(references) <= 33
            and all(isinstance(ref, dict) for ref in references)):
        raise ValueError('Select one open path chain of 2–32 curves and its saved start point.')
    from UI.model.inline_spatial_path import INLINE_CHAIN_END, resolve_inline_chain
    from UI.model.mixed_spatial_path import MIXED_SPATIAL_PATH_END, SPLINE_SPATIAL_PATH_END, resolve_mixed_spatial_path

    from UI.model.reverse_spatial_path import REVERSE_PATH_END, reversed_path

    marker = references[-1].get('kind')
    if marker == REVERSE_PATH_END:
        if not allow_inline:
            raise ValueError('The reversed 3D route is only supported for path points and planes.')
        return reversed_path(references, results, names)
    if marker in (INLINE_CHAIN_END, MIXED_SPATIAL_PATH_END, SPLINE_SPATIAL_PATH_END):
        if not allow_inline:
            raise ValueError('The 3D polyline witness is only supported for path points and planes.')
        resolver = resolve_inline_chain if marker == INLINE_CHAIN_END else resolve_mixed_spatial_path
        return resolver(references, results)
    if references[0].get('kind') == 'edge':
        return _resolve_solid_path_chain(references, results, names, tolerance=tolerance)
    return _resolve_sketch_path_chain(references, results)


def resolve_sketch_path_chain(references, results):
    return _resolve_sketch_path_chain(references, results)


def path_chain_length(edges):
    length = math.fsum(native_path_length(edge) for edge in edges)
    if not math.isfinite(length) or length <= 1.e-7:
        raise ValueError('The path chain has no finite length.')
    return length


def chain_object_station(edges, target):
    """Merge adjacent-edge witnesses only at the same global path station."""
    offset, distinct = 0., []
    threshold = max(1.e-8, path_chain_length(edges) * 1.e-10)
    for edge in edges:
        for value in _object_stations(edge, edge.position_at(0), target):
            station = offset + value
            if not any(abs(station - prior) <= threshold for prior in distinct):
                distinct.append(station)
        offset += native_path_length(edge)
    if len(distinct) != 1:
        raise ValueError('The point must meet the entire path chain at exactly one station.')
    return distinct[0]


def path_chain_station(edges, frame, mode, value, *, plane):
    from UI.model.transported_spatial_path import TransportedSpatialPathFrame, transported_route_axis

    length = path_chain_length(edges)
    if not math.isfinite(value) or mode not in ('relative', 'distance'):
        raise ValueError('Choose a finite relative position or distance for the path chain.')
    if mode == 'relative':
        if not 0. <= value <= 1.:
            raise ValueError('Relative position must be between 0 and 1.')
        value *= length
    if not 0. <= value <= length + 1.e-8 * max(length, 1.):
        raise ValueError('Distance must lie within the selected path.')
    value = min(value, length)
    epsilon = max(1.e-9, 1.e-11 * length)
    for i, edge in enumerate(edges):
        span = native_path_length(edge)
        if value <= span + epsilon or i == len(edges) - 1:
            adaptor, parameter = _native_path_sample(edge, min(value, span))
            if not plane:
                return cad.Vector(adaptor.Value(parameter).Coord())
            origin, tangent = _native_derivative(adaptor, parameter)
            tangent = tangent if edge.is_forward else -tangent
            if i < len(edges) - 1 and value >= span - epsilon:
                following = edges[i + 1]
                next_adaptor, next_parameter = _native_path_sample(following, 0.)
                _, other = _native_derivative(next_adaptor, next_parameter)
                other = other if following.is_forward else -other
                if tangent.dot(other) < 1. - 1.e-9:
                    raise ValueError('There is no unique normal plane at this sharp path corner.')
            if isinstance(frame, TransportedSpatialPathFrame):
                transverse = transported_route_axis(edges[:i + 1], frame, adaptor, parameter)
            elif isinstance(frame, cad.Location):
                local_zero = cad.Vertex(0., 0., 0.).moved(frame).center()
                axes = [cad.Vertex(*local).moved(frame).center() - local_zero
                        for local in ((1., 0., 0.), (0., 1., 0.), (0., 0., 1.))]
                candidate = min(axes, key=lambda axis: round(abs(axis.dot(tangent)), 10))
                transverse = (candidate - tangent * candidate.dot(tangent)).normalized()
            else:
                transverse = frame.z_dir
            return cad.Plane(origin, x_dir=transverse, z_dir=tangent)
        value -= span
