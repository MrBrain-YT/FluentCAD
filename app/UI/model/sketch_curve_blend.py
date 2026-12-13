"""Associative planar G1/G2 blends built from exact native endpoint derivatives."""
from dataclasses import dataclass

import numpy as np
from OCP.Standard import Standard_Failure
from OCP.gp import gp_Pnt, gp_Vec


CURVE_BLEND = 'curve_blend'
_BLENDABLE = frozenset({'line', 'arc', 'spline', 'fit_spline', 'nurbs'})


def blendable_curve(entity):
    points = entity.get('points')
    kind = entity.get('type')
    return (kind in _BLENDABLE and isinstance(points, list) and 2 <= len(points) <= 100
            and all(isinstance(point, str) and point for point in points)
            and len(set(points)) == len(points)
            and not any(entity.get(key) for key in ('construction', 'centerline', 'curve_spans', 'fit_closed'))
            and (kind != 'line' or len(points) == 2))


def make_blend_support(entity, end):
    if not blendable_curve(entity) or type(end) is not int or end not in (0, 1):
        raise ValueError('Choose an end of an untrimmed native planar curve.')
    return {'kind': entity['type'], 'points': list(entity['points']), 'end': end}


def projected_blend_support(edge, end):
    if not isinstance(edge, str) or not edge or len(edge) > 1024 or type(end) is not int or end not in (0, 1):
        raise ValueError('Choose an exact endpoint of a named projected curve.')
    return {'kind': 'projected', 'edge': edge, 'end': end}


def blend_support_name(support):
    if not isinstance(support, dict) or set(support) != {'kind', 'points', 'end'}:
        raise ValueError('Invalid Blend support reference.')
    normalized = make_blend_support({'type': support['kind'], 'points': support['points']}, support['end'])
    points = normalized['points']
    return points[0] if support['end'] == 0 else points[1 if support['kind'] == 'arc' else -1]


def resolve_blend_supports(entities, supports):
    if not isinstance(supports, list) or len(supports) != 2:
        raise ValueError('Choose two curve endpoints to blend.')
    indices = []
    for support in supports:
        if isinstance(support, dict) and support.get('kind') == 'projected':
            if set(support) != {'kind', 'edge', 'end'}:
                raise ValueError('Invalid projected Blend support.')
            indices.append(projected_blend_support(support['edge'], support['end'])['edge'])
            continue
        blend_support_name(support)
        matches = [i for i, entity in enumerate(entities) if blendable_curve(entity)
                   and entity['type'] == support['kind'] and entity['points'] == support['points']]
        if len(matches) != 1:
            raise ValueError('Blend source curve is missing, trimmed, or ambiguous.')
        indices.append(matches[0])
    if len(set(indices)) != 2:
        raise ValueError('Choose endpoints from two different curves.')
    return tuple(indices)


@dataclass(frozen=True)
class BlendContact:
    point: np.ndarray
    outward_tangent: np.ndarray
    curvature_vector: np.ndarray | None


def blend_contact(tool, support, point, normal, *, curvature):
    from UI.model.profiles import indexed_sketch_edges

    if getattr(tool, 'corner_limits', {}):
        raise ValueError('Blend cannot use an endpoint hidden by a sketch corner.')
    authored = np.asarray(tuple(point(blend_support_name(support))), dtype=float)
    spans = indexed_sketch_edges(tool, normal)
    if not spans:
        raise ValueError('Blend needs a nonzero source edge.')
    # Fit splines own several authored spans. Only the outside span touching
    # the specified authored end is eligible, even if the curve crosses itself.
    _, edge = spans[0 if support['end'] == 0 else -1]
    adaptor = edge.geom_adaptor()
    start, stop = adaptor.FirstParameter(), adaptor.LastParameter()
    points = [np.asarray(adaptor.Value(u).Coord()) for u in (start, stop)]
    distances = [float(np.linalg.norm(p - authored)) for p in points]
    if min(distances) > 1e-6 or abs(distances[0] - distances[1]) <= 1e-7:
        raise ValueError('Blend could not resolve the exact authored curve endpoint.')
    first = distances[0] < distances[1]
    return _contact_on_edge(adaptor, start if first else stop, authored, curvature)


def _contact_on_edge(adaptor, u, authored, curvature):
    first = u == adaptor.FirstParameter()
    p, d1, d2 = gp_Pnt(), gp_Vec(), gp_Vec()
    try:
        if curvature:
            adaptor.D2(u, p, d1, d2)
        else:
            adaptor.D1(u, p, d1)
    except Standard_Failure as error:
        raise ValueError('The selected curve has no stable endpoint derivative.') from error
    velocity = np.asarray(d1.Coord())
    speed = np.linalg.norm(velocity)
    if not np.isfinite(speed) or speed <= 1e-10:
        raise ValueError('Blend needs a nonzero tangent at each endpoint.')
    direction = velocity / speed
    vector = None
    if curvature:
        acceleration = np.asarray(d2.Coord())
        vector = (acceleration - direction * np.dot(direction, acceleration)) / speed**2
        if not np.isfinite(vector).all():
            raise ValueError('Blend needs finite curvature at each endpoint.')
    return BlendContact(authored, -direction if first else direction, vector)


def resolved_blend_contact(source, support, tools, point, normal, projected, *, curvature):
    if type(source) is int:
        return blend_contact(tools[source], support, point, normal, curvature=curvature)
    from UI.model.sketch_projected_endpoints import oriented_edge_endpoints
    if source not in projected:
        raise ValueError('The Blend projection no longer has two identifiable native ends.')
    edge, anchors = projected[source]
    end = support['end']
    station = oriented_edge_endpoints(edge, anchors)[end]
    return _contact_on_edge(edge.geom_adaptor(), station, np.asarray(anchors[end]), curvature)


def bezier_blend_controls(first, second, continuity):
    if continuity not in ('G1', 'G2'):
        raise ValueError('Blend continuity must be G1 or G2.')
    p0, p1 = first.point, second.point
    t0, t1 = first.outward_tangent, -second.outward_tangent
    chord = p1 - p0
    length = float(np.linalg.norm(chord))
    if not np.isfinite(length) or length <= 1e-5:
        raise ValueError('Choose two separated curve endpoints.')
    across = chord / length
    if min(np.dot(t0, across), np.dot(t1, across)) < -1e-10:
        raise ValueError('Choose ends that face the gap instead of doubling back.')
    if continuity == 'G1':
        return [p0, p0 + length / 3 * t0, p1 - length / 3 * t1, p1]
    k0, k1 = first.curvature_vector, second.curvature_vector
    if k0 is None or k1 is None:
        raise ValueError('The selected Blend supports do not define curvature.')

    # For a quintic B'(0)=5(P1-P0), B''(0)=20(P2-2P1+P0).
    # B'' = speed**2 times the curvature vector at each end. Use the
    # longest feasible fixed initial speed so the control polygon remains
    # monotonic in the chord direction and the blend cannot loop or cusp.
    for scale in (1., .78, .6, .45, .32, .22, .14, .08, .045):
        h = length * scale
        left, right = h * t0 / 5., h * t1 / 5.
        controls = [np.zeros_like(p0), left, 2 * left + h*h/20 * k0,
                    chord - 2 * right + h*h/20 * k1, chord - right, chord]
        if np.all(np.diff(np.asarray(controls) @ across) >= -1e-12 * length):
            return [p0 + offset for offset in controls[:-1]] + [p1]
    raise ValueError('No regular curvature blend fits between these two ends.')


def geometry_for_curve_blend(entities, tools, supports, continuity, point, normal, projected=None):
    if continuity not in ('G1', 'G2'):
        raise ValueError('Blend continuity must be G1 or G2.')
    indices = resolve_blend_supports(entities, supports)
    contacts = [resolved_blend_contact(i, support, tools, point, normal, projected or {}, curvature=continuity == 'G2')
                for i, support in zip(indices, supports)]
    return indices, bezier_blend_controls(*contacts, continuity)


def support_keys(supports):
    return tuple(sorted((support['kind'], (support['edge'],) if support['kind'] == 'projected'
                         else tuple(support['points']), support['end']) for support in supports))


def blend_source_dependency(entity, connector):
    return (connector.get('type') == CURVE_BLEND and any(
        entry.get('kind') == entity.get('type') and entry.get('points') == entity.get('points')
        for entry in connector.get('supports', ())))


def add_curve_blend(graph, sketch_id, supports, continuity):
    from UI.model.sketch_blend import validate_blend_candidate

    feature = next((f for f in graph.features if f.id == sketch_id and f.kind == 'planar_sketch'), None)
    if feature is None or sketch_id not in graph.results:
        raise ValueError('Edit a planar sketch before adding a Blend.')
    params = feature.parameters
    entities = params['entities']
    sources = resolve_blend_supports(entities, supports)
    live = graph.results[sketch_id].live_blend_projections
    if any(isinstance(source, str) and source not in live for source in sources):
        raise ValueError('Choose a live, identifiable planar projected curve.')
    key = support_keys(supports)
    endpoints = sorted(blend_support_name(support) for support in supports if support['kind'] == 'line')
    for item in entities:
        if (item['type'] == CURVE_BLEND and support_keys(item['supports']) == key
                or item['type'] == 'line_blend' and all(support['kind'] == 'line' for support in supports)
                and sorted(pair[0] for pair in item['supports']) == endpoints):
            raise ValueError('A Blend already joins those two ends.')
    entities.append({'type': CURVE_BLEND, 'supports': supports, 'continuity': continuity})
    return validate_blend_candidate(graph, sketch_id, params)


def has_sketch_curve_blend_manifest(manifest):
    from UI.model.sketch_blend import _graph_has_sketch_line_blend
    from UI.model.snapshot import _snapshot_graph_records

    return any(_graph_has_sketch_line_blend(graph, kind=CURVE_BLEND) for graph in _snapshot_graph_records(manifest))


def line_blend_pairs(supports):
    if all(support['kind'] == 'line' and len(support['points']) == 2 for support in supports):
        return [support['points'] if support['end'] == 0 else support['points'][::-1] for support in supports]
    return None


def connector_supports(entities, index):
    from UI.model.sketch_blend import blend_support_indices

    if type(index) is not int or not 0 <= index < len(entities):
        raise ValueError('Select one associative Blend.')
    blend = entities[index]
    kind = blend.get('type')
    if kind == CURVE_BLEND:
        supports = blend['supports']
        return resolve_blend_supports(entities[:index], supports), supports
    if kind == 'line_blend':
        pairs = blend['supports']
        indices = tuple(blend_support_indices(entities[:index], pairs))
        return indices, [make_blend_support(entities[i], entities[i]['points'].index(pair[0]))
                         for i, pair in zip(indices, pairs)]
    raise ValueError('Select one associative Blend.')


def set_blend_continuity(graph, sketch_id, index, mode):
    from UI.model.sketch_blend import validate_blend_candidate

    if mode not in ('G1', 'G2'):
        raise ValueError('Blend continuity must be G1 or G2.')
    feature = next((f for f in graph.features if f.id == sketch_id and f.kind == 'planar_sketch'), None)
    if feature is None or sketch_id not in graph.results:
        raise ValueError('Edit a planar sketch before editing Blend continuity.')
    params = feature.parameters
    entities = params['entities']
    sources, supports = connector_supports(entities, index)
    live = graph.results[sketch_id].live_blend_projections
    if any(isinstance(source, str) and source not in live for source in sources):
        raise ValueError('Restore Blend projections before changing continuity.')
    entry = entities[index]
    if entry.get('continuity', 'G1') == mode:
        return graph
    pairs = line_blend_pairs(supports) if mode == 'G1' else None
    other = {key: value for key, value in entry.items() if key not in ('type', 'supports', 'continuity')}
    if pairs is None:
        entities[index] = {'type': CURVE_BLEND, 'supports': supports, 'continuity': mode, **other}
    else:
        entities[index] = {'type': 'line_blend', 'supports': pairs, **other}
    return validate_blend_candidate(graph, sketch_id, params)


@dataclass(frozen=True)
class BlendJoin:
    gap_mm: float
    tangent_angle_deg: float
    curvature_error_per_mm: float | None


def inspect_blend_continuity(sketch, index):
    from UI.model.profiles import indexed_sketch_edges

    sources, supports = connector_supports(sketch.entities, index)
    normal = tuple(sketch.plane.z_dir)

    def point(name):
        return sketch.plane.from_local_coords((*sketch.constraint_status.points[name], 0.))

    spans = indexed_sketch_edges(sketch.tools[index], normal)
    if len(spans) != 1:
        raise ValueError('Inspect an untrimmed Blend.')
    adaptor = spans[0][1].geom_adaptor()
    reports = []
    for end, (source, support) in enumerate(zip(sources, supports)):
        try:
            contact = resolved_blend_contact(source, support, sketch.tools, point, normal,
                                              sketch.blend_projected_edges, curvature=True)
        except ValueError:
            contact = resolved_blend_contact(source, support, sketch.tools, point, normal,
                                              sketch.blend_projected_edges, curvature=False)
        p, d1, d2 = gp_Pnt(), gp_Vec(), gp_Vec()
        parameter = adaptor.FirstParameter() if end == 0 else adaptor.LastParameter()
        adaptor.D2(parameter, p, d1, d2)
        first, second = np.asarray(d1.Coord()), np.asarray(d2.Coord())
        speed = float(np.linalg.norm(first))
        if not np.isfinite(speed) or speed <= 1e-10:
            raise ValueError('The Blend has no stable tangent at its endpoint.')
        direction = first / speed
        other = contact.outward_tangent * (1 if end == 0 else -1)
        angle = float(np.degrees(np.arctan2(np.linalg.norm(np.cross(direction, other)), np.dot(direction, other))))
        vector = (second - np.dot(second, direction) * direction) / speed**2
        diff = None if contact.curvature_vector is None else float(np.linalg.norm(vector - contact.curvature_vector))
        reports.append(BlendJoin(float(np.linalg.norm(np.asarray(p.Coord()) - contact.point)), angle, diff))
    return sources, tuple(reports)
