"""Exact, shape-preserving insertion into an independent planar fit-point spline."""
import numpy as np

from UI.model.constraints import fit_spline
from UI.model.feature_graph import FeatureGraph, feature_dependencies


FIT_PARAMETERS = 'fit_parameters'


def fit_curve_dependency(ref, index, names):
    if not isinstance(ref, list):
        return False
    if ref == ['@curve', index] or (len(ref) > 1 and ref[0] == '@fit'
                                     and tuple(ref[1:]) in (tuple(names), tuple(reversed(names)))):
        return True
    return any(fit_curve_dependency(child, index, names) for child in ref)


def insertion_source(graph, sketch_id, index, *, inserting=True, allow_interior=False, allow_closed=False,
                     allow_profile_tangent=False, allow_periodic_tangent=False):
    feature = next((item for item in graph.features if item.id == sketch_id), None)
    if feature is None or feature.kind != 'planar_sketch' or sketch_id not in graph.results:
        raise ValueError('Edit a native planar fit-point spline first.')
    params = feature.parameters
    if type(index) is not int or not 0 <= index < len(params.get('entities', ())):
        raise ValueError('Select a fit-point spline.')
    entity = params['entities'][index]
    names = entity.get('points', [])
    closed = entity.get('fit_closed', False)
    if (entity['type'] != 'fit_spline' or (closed and not allow_closed) or not 3 <= len(names) <= (99 if inserting else 100)
            or not all(isinstance(name, str) and name in params.get('points', {}) for name in names)
            or len(set(names)) != len(names)):
        raise ValueError('Select an open named fit-point spline with room for this edit.')
    if entity.get('fit_interior_tangents') is not None and not allow_interior:
        raise ValueError('Deactivate interior tangent handles before editing the fit points or endpoints.')
    if 'fit_periodic_curvatures' in entity and not allow_periodic_tangent:
        raise ValueError('Remove periodic curvature targets before changing the authored fit points.')
    if 'fit_periodic_tangents' in entity and not allow_periodic_tangent:
        raise ValueError('Deactivate periodic tangent handles before changing the authored fit points.')
    if 'fit_curvatures' in entity and not allow_interior:
        raise ValueError('Remove interior curvature targets before editing the fit points or endpoints.')
    from UI.model.sketch_curve_blend import blend_source_dependency
    if inserting and any(blend_source_dependency(entity, other) for other in params['entities']):
        raise ValueError('Remove the associative Blend before changing its source fit points.')
    sketch = graph.results[sketch_id]
    from UI.model.fit_profile_apertures import is_fit_aperture

    has_other_boundaries = any(not other.get('construction')
                               and not (allow_periodic_tangent and is_fit_aperture(other))
                               for i, other in enumerate(params['entities']) if i != index)
    linked_boundaries = sketch.linked_edges or sketch.detached_edges
    profile_tangent = bool(allow_profile_tangent and not inserting and not closed and sketch.profiles)
    periodic_tangent = bool(allow_periodic_tangent and not inserting and closed and sketch.profiles)
    if profile_tangent or periodic_tangent:
        from UI.model.sketch_fit_profile_tangent import certify_profile_tangent, validate_profile_consumers
        from UI.model.sketch_fit_periodic_tangent import certify_periodic_fit_profile

        certify = certify_periodic_fit_profile if periodic_tangent else certify_profile_tangent
        key = certify(sketch, params['entities'], index)
        validate_profile_consumers(graph, sketch_id, key)
    if (entity.get('curve_spans') or getattr(sketch.tools[index], 'corner_limits', {})
            or (closed and (has_other_boundaries or linked_boundaries
                               or len(sketch.profiles) > 1 and not periodic_tangent))
            or (not closed and sketch.profiles and not profile_tangent)
            or (not (profile_tangent or periodic_tangent) and any(item.id != sketch_id and sketch_id in feature_dependencies(item)
                                      for item in graph.features))
            or any(params.get(key) for key in ('offsets', 'patterns', 'mirrors', 'corners'))
            or any(other.get('curve') == index or index in other.get('curves', ())
                   for other in params['entities'])
            or any(fit_curve_dependency(entry.get('entities'), index, names)
                   for entry in params.get('constraints', ()))):
        raise ValueError('This edit requires an independent spline without intersecting geometry.')
    points = sketch.constraint_status.points
    return params, entity, fit_spline([points[name] for name in names], entity.get(FIT_PARAMETERS),
                                     entity.get('fit_end_tangents'), closed=closed, period=entity.get('fit_period'))


def exact_fit_insertion(curve, span, fraction, end_tangents=None, *, closed=False):
    if (type(span) is not int or not 0 <= span < len(curve.x) - 1
            or not .0001 < fraction < .9999):
        raise ValueError('Click inside a spline span, away from its existing fit points.')
    parameter = (1. - fraction) * curve.x[span] + fraction * curve.x[span + 1]
    xn = np.insert(curve.x, span + 1, parameter)
    stations = xn[:-1] if closed else xn
    pn = curve(stations)
    refined = fit_spline(pn, stations, end_tangents, closed=closed, period=float(xn[-1]) if closed else None)
    # Four evaluations per subspan uniquely determine the difference of two
    # cubics. This also protects against numerical drift at tiny intervals.
    checks = np.concatenate([np.linspace(a, b, 4) for a, b in zip(xn, xn[1:])])
    if not np.allclose(curve(checks), refined(checks), rtol=0., atol=1e-8):
        raise ValueError('This span cannot accept a fit point without changing the curve. Try an interior span.')
    return stations.tolist(), pn[span + 1].tolist()


def insert_fit_point(graph, sketch_id, index, span, fraction):
    params, entity, curve = insertion_source(graph, sketch_id, index, allow_closed=True)
    closed = entity.get('fit_closed', False)
    xn, position = exact_fit_insertion(curve, span, fraction, entity.get('fit_end_tangents'), closed=closed)
    points = params['points']
    counter = 1
    while (name := f'fit_insert_{counter}') in points:
        counter += 1
    points[name] = position
    entity['points'].insert(span + 1, name)
    entity[FIT_PARAMETERS] = xn
    if closed:
        entity['fit_period'] = float(curve.x[-1])
    candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
    candidate.edit(sketch_id, parameters=params)
    before, after = (value.results[sketch_id].constraint_status.points for value in (graph, candidate))
    if any(np.linalg.norm(after[key] - pos) > 1e-7 for key, pos in before.items()):
        raise ValueError('Inserting this fit point would move existing sketch geometry.')
    if (set(candidate.blocked) != set(graph.blocked) or set(candidate.link_issues) != set(graph.link_issues)
            or len(candidate.results[sketch_id].profiles) != len(graph.results[sketch_id].profiles)):
        raise ValueError('Inserting this fit point would change sketch topology.')
    return candidate, name


def _has_sketch_fit_manifest(manifest, field):
    def has(graph):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            return False
        for item in graph['features']:
            if not isinstance(item, dict) or item.get('kind') != 'planar_sketch':
                continue
            params = item.get('parameters')
            if isinstance(params, dict) and isinstance(params.get('entities'), list) and any(
                isinstance(entity, dict) and entity.get('type') == 'fit_spline' and field in entity
                for entity in params['entities']
            ):
                return True
        return False

    if has(manifest.get('feature_graph')):
        return True
    history = manifest.get('graph_history')
    if isinstance(history, dict):
        for key in ('undo', 'redo'):
            graphs = history.get(key)
            if isinstance(graphs, list) and any(has(graph) for graph in graphs):
                return True
    draft = manifest.get('sketch_draft')
    return isinstance(draft, dict) and has(draft.get('graph'))



def has_sketch_fit_insert_manifest(manifest):
    """Guard explicit fit-point parameters anywhere in a saved document."""
    return _has_sketch_fit_manifest(manifest, FIT_PARAMETERS)


def removable_fit_point_candidates(graph, sketch_id, name):
    """Offer the command only at an unambiguous interior authored fit point."""
    feature = next((item for item in graph.features if item.id == sketch_id), None)
    if feature is None or feature.kind != 'planar_sketch':
        return ()
    entities = feature.parameters.get('entities', ())
    return tuple(index for index, entity in enumerate(entities) if entity.get('type') == 'fit_spline'
                 and len(entity.get('points', ())) >= 4
                 and name in (entity['points'] if entity.get('fit_closed') else entity['points'][1:-1]))


def _mentions_point(data, name):
    if isinstance(data, dict):
        return any(_mentions_point(value, name) for value in data.values())
    if isinstance(data, (tuple, list)):
        return any(_mentions_point(value, name) for value in data)
    return isinstance(data, str) and data == name


def remove_fit_point(graph, sketch_id, index, name):
    """Refit an independent open curve; retain the surviving fit-point identities and parameters."""
    if removable_fit_point_candidates(graph, sketch_id, name) != (index,):
        raise ValueError('Choose an unambiguous interior fit point; at least three must remain.')
    params, entity, curve = insertion_source(graph, sketch_id, index, inserting=False, allow_closed=True)
    from UI.model.sketch_curve_blend import blend_source_dependency
    if any(blend_source_dependency(entity, other) for other in params['entities']):
        raise ValueError('Remove the associative Blend before changing its source fit points.')
    names = entity['points']
    position = names.index(name)
    if (any(_mentions_point(item, name) for i, item in enumerate(params['entities']) if i != index)
            or any(_mentions_point(item, name) for key, item in params.items() if key not in ('points', 'entities'))):
        raise ValueError('Another sketch object or constraint still references this fit point.')
    names.pop(position)
    del params['points'][name]
    closed = entity.get('fit_closed', False)
    stations = np.delete(curve.x[:-1] if closed else curve.x, position)
    entity[FIT_PARAMETERS] = (stations - stations[0]).tolist()
    if closed:
        entity['fit_period'] = float(curve.x[-1])
    candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
    candidate.edit(sketch_id, parameters=params)
    before, after = (value.results[sketch_id].constraint_status.points for value in (graph, candidate))
    if (any(key not in after or np.linalg.norm(after[key] - point) > 1e-7
            for key, point in before.items() if key != name)
            or set(candidate.blocked) != set(graph.blocked) or set(candidate.link_issues) != set(graph.link_issues)
            or len(candidate.results[sketch_id].profiles) != len(graph.results[sketch_id].profiles)):
        raise ValueError('Removing this fit point would change sketch topology or related geometry.')
    return candidate
