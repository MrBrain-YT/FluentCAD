"""Exact endpoint derivative controls for independent planar fit splines."""
import numpy as np

from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_fit_insert import _has_sketch_fit_manifest, insertion_source


END_TANGENTS = 'fit_end_tangents'


def tangent_endpoints(graph, sketch_id, point):
    """Disambiguate endpoints shared by distinct splines rather than guessing."""
    feature = next((item for item in graph.features if item.id == sketch_id), None)
    if feature is None:
        return []
    return [(index, end) for index, entity in enumerate(feature.parameters.get('entities', ()))
            if entity.get('type') == 'fit_spline' and entity['points'] and not entity.get('fit_closed')
            for end, name in enumerate((entity['points'][0], entity['points'][-1])) if name == point]


def tangent_source(graph, sketch_id, index, end):
    # Fit point insertion already protects unstable span/profile identities.
    params, entity, curve = insertion_source(graph, sketch_id, index, inserting=False, allow_interior=True, allow_profile_tangent=True)
    if type(end) is not int or end not in (0, 1):
        raise ValueError('Choose the first or last fit point.')
    return params, entity, curve


def tangent_graph(graph, sketch_id, index, end, derivative=None):
    params, entity, curve = tangent_source(graph, sketch_id, index, end)
    boundary = entity.get(END_TANGENTS, [None, None])
    if derivative is None:
        derivative = curve(curve.x[0 if end == 0 else -1], 1)
    candidate_derivative = np.asarray(derivative, dtype=float)
    if (candidate_derivative.shape != (2,) or not np.isfinite(candidate_derivative).all()
            or not 1e-8 < np.linalg.norm(candidate_derivative) < 1e7):
        raise ValueError('A tangent handle needs a finite, non-zero length.')
    if boundary[end] is not None and np.allclose(boundary[end], candidate_derivative, rtol=0., atol=1e-9):
        return graph
    boundary[end] = candidate_derivative.tolist()
    entity[END_TANGENTS] = boundary
    return _validate_tangent_edit(graph, sketch_id, params, endpoint_index=index)


def remove_tangent_handle(graph, sketch_id, index, end):
    params, entity, _ = tangent_source(graph, sketch_id, index, end)
    boundary = entity.get(END_TANGENTS)
    if boundary is None or boundary[end] is None:
        return graph
    boundary[end] = None
    if not any(value is not None for value in boundary):
        del entity[END_TANGENTS]
    return _validate_tangent_edit(graph, sketch_id, params, endpoint_index=index)


def _validate_tangent_edit(graph, sketch_id, params, *, endpoint_index=None):
    candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
    candidate.edit(sketch_id, parameters=params)
    before, after = (value.results[sketch_id].constraint_status.points for value in (graph, candidate))
    if any(np.linalg.norm(after[name] - point) > 1e-7 for name, point in before.items()):
        raise ValueError('Editing this tangent would move existing fit points.')
    if set(candidate.blocked) != set(graph.blocked) or set(candidate.link_issues) != set(graph.link_issues):
        raise ValueError('Editing this tangent would break a sketch dependency.')
    if graph.results[sketch_id].profiles and endpoint_index is not None:
        from UI.model.sketch_fit_profile_tangent import certify_profile_tangent
        certify_profile_tangent(candidate.results[sketch_id],params['entities'],endpoint_index,
                                graph.results[sketch_id].profile_keys[0])
    elif candidate.results[sketch_id].profiles:
        raise ValueError('The edited spline would create a closed profile.')
    return candidate


def has_sketch_fit_end_tangent_manifest(manifest):
    """Old files keep the fit points but silently ignore explicit derivatives."""
    return _has_sketch_fit_manifest(manifest, END_TANGENTS)
