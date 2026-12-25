"""Two exact cuts on a complete native sketch circle."""
from dataclasses import replace
import math
from uuid import uuid4

import build123d as cad
import numpy as np

from UI.model.parametric_sketch import circle_radius_name
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_projection_curves import sketch_curve_name

_CUT_EPSILON = 1.e-6


def supports_circle_break(sketch, index, segment):
    if (type(index) is not int or not 0 <= index < len(sketch.entities)
            or type(segment) is not int or segment != 0):
        return False
    entity = sketch.entities[index]
    return (entity['type'] == 'circle' and not entity.get('curve_spans')
            and not getattr(sketch.tools[index], 'corner_limits', {}))


def _circle_edge(sketch, index):
    edges = indexed_sketch_edges(sketch.tools[index], tuple(sketch.plane.z_dir))
    if len(edges) != 1:
        raise ValueError('Break requires one native full circle.')
    return edges[0][1]


def _circle_local(sketch, edge):
    if edge.geom_type != cad.GeomType.CIRCLE or not edge.is_closed:
        raise ValueError('Break requires one native full circle.')
    center = sketch.plane.to_local_coords(edge.arc_center)
    radius = edge.radius
    if not math.isfinite(radius) or radius <= _CUT_EPSILON or abs(center.Z) > _CUT_EPSILON:
        raise ValueError('Break requires a finite native circle in this sketch.')
    return np.array([center.X, center.Y]), radius


def circle_break_parameter(sketch, index, segment, point, edge=None):
    """Return one projected point and its cyclic station in the authored plane."""
    if not supports_circle_break(sketch, index, segment):
        raise ValueError('Break requires one native full circle.')
    edge = _circle_edge(sketch, index) if edge is None else edge
    center, radius = _circle_local(sketch, edge)
    point = np.asarray(point, dtype=float)
    if point.shape != (2,) or not np.isfinite(point).all():
        raise ValueError('Choose a finite point on the circle.')
    delta = point - center
    length = np.linalg.norm(delta)
    if length <= _CUT_EPSILON:
        raise ValueError('The center does not specify a unique circle cut.')
    angle = math.atan2(delta[1], delta[0]) % math.tau
    return (angle / math.tau) % 1., center + radius * delta / length


def _check_references(params, entities, entity, index):
    from UI.model.sketch_break import _uses

    center = entity.get('center')
    points = params.get('points', {})
    if (not isinstance(center, str) or center not in points or type(entity.get('radius')) not in (int, float)
            or any(type(value) not in (int, float) for value in points[center])):
        raise ValueError('Break cannot replace a circle driven by an expression.')
    radius_name = circle_radius_name(index)
    identity = sketch_curve_name(entity, 0)
    mentions = [center, radius_name, ['@curve', index], identity]
    if (any(_uses(item, mentions) for item in params.get('constraints', ()))
            or any(_uses(item, mentions) or item.get('curve') == index or index in item.get('curves', ())
                   for i, item in enumerate(entities) if i != index)
            or any(_uses(params.get(key, ()), mentions)
                   for key in ('offsets', 'corners', 'mirrors', 'patterns', 'links', 'detached_links'))):
        raise ValueError('Break cannot sever a constraint or derived circle reference.')
    if set(entity) - {'type', 'center', 'radius', 'construction'}:
        raise ValueError('Break cannot replace a circle with an unsupported history recipe.')
    return center, radius_name


def break_circle_at_points(graph, sketch_id, index, targets):
    from UI.model.sketch_break import _arc_source, _finalize_break

    before = graph.results[sketch_id]
    if len(targets) != 2 or not supports_circle_break(before, index, 0):
        raise ValueError('Choose two distinct cuts on a native full circle.')
    edge = _circle_edge(before, index)
    center, radius = _circle_local(before, edge)
    hits = [circle_break_parameter(before, index, token, hit, edge) for token, hit in targets]
    if any(np.linalg.norm(np.asarray(raw) - projected) > _CUT_EPSILON
           for (_, raw), (_, projected) in zip(targets, hits, strict=True)):
        raise ValueError('Both circle cuts must lie on the exact native circumference.')
    (first, a), (second, b) = hits
    width = (second - first) % 1.
    if min(width, 1. - width) * edge.length <= _CUT_EPSILON:
        raise ValueError('Choose two distinct cuts on a native full circle.')

    features = list(graph.features)
    step = next(i for i, item in enumerate(features) if item.id == sketch_id)
    feature = features[step]
    params = feature.parameters
    entities, points = params['entities'], params['points']
    entity = entities[index]
    center_name, radius_name = _check_references(params, entities, entity, index)

    def xy(station):
        angle = math.tau * station
        return center + radius * np.array([math.cos(angle), math.sin(angle)])

    start, end, first_mid, second_mid = (f'break:{uuid4().hex}' for _ in range(4))
    positions = (a, b, xy(first + width / 2), xy(first + width + (1. - width) / 2))
    points.update((name, point.tolist()) for name, point in zip((start, end, first_mid, second_mid), positions, strict=True))
    del points[center_name]
    style = {key: value for key, value in entity.items() if key == 'construction'}
    entities[index] = {'type': 'arc', 'points': [start, end, first_mid], **style}
    tail = len(entities)
    entities.append({'type': 'arc', 'points': [end, start, second_mid], **style})
    features[step] = replace(feature, parameters=params)

    def verify(after):
        for slot, length, support in ((index, width, positions[2]), (tail, 1. - width, positions[3])):
            part = _arc_source(after, slot, 0)
            witness = before.plane.from_local_coords((*support, 0.))
            if ((part.arc_center - edge.arc_center).length > _CUT_EPSILON
                    or abs(part.radius - radius) > _CUT_EPSILON
                    or abs(part.length - length * edge.length) > _CUT_EPSILON
                    or part.distance_to(cad.Vertex(*witness)) > _CUT_EPSILON):
                raise ValueError('Break could not keep both complementary native circular arcs.')
        for name, point in zip((start, end, first_mid, second_mid), positions, strict=True):
            if np.linalg.norm(after.constraint_status.points[name] - point) > _CUT_EPSILON:
                raise ValueError('Break would move an exact newly cut circle point.')

    candidate, _ = _finalize_break(graph, sketch_id, features, step, before, start, a,
                                   removed_points=(center_name,), removed_radii=(radius_name,), verify=verify)
    return candidate, (start, end)
