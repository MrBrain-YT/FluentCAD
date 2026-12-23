"""Open or close one independent planar fit spline while keeping its named points."""
import numpy as np

from UI.model.feature_graph import FeatureGraph, feature_dependencies
from UI.model.sketch_fit_insert import _has_sketch_fit_manifest, fit_curve_dependency


def toggle_fit_spline_closed(graph, sketch_id, index):
    feature = next((item for item in graph.features if item.id == sketch_id), None)
    if feature is None or feature.kind != 'planar_sketch' or sketch_id not in graph.results:
        raise ValueError('Edit a native planar fit-point spline first.')
    params = feature.parameters
    if type(index) is not int or not 0 <= index < len(params.get('entities', ())):
        raise ValueError('Select one fit-point spline to open or close.')
    entity = params['entities'][index]
    names = entity.get('points', ())
    if (entity.get('type') != 'fit_spline' or not 3 <= len(names) <= 100
            or not all(isinstance(point, str) and point in params.get('points', {}) for point in names)
            or len(set(names)) != len(names)):
        raise ValueError('Choose a spline with at least three distinct named fit points.')
    if entity.get('fit_periodic_curvatures') is not None:
        raise ValueError('Remove periodic curvature targets before opening this fit spline.')
    if entity.get('fit_periodic_tangents') is not None:
        raise ValueError('Deactivate periodic tangent handles before opening this fit spline.')
    if entity.get('fit_end_tangents') is not None:
        raise ValueError('Deactivate endpoint tangent handles before closing this fit spline.')
    if entity.get('fit_interior_tangents') is not None:
        raise ValueError('Deactivate interior tangent handles before closing this fit spline.')
    if 'fit_curvatures' in entity:
        raise ValueError('Remove interior curvature targets before closing this fit spline.')
    from UI.model.sketch_curve_blend import blend_source_dependency
    if any(blend_source_dependency(entity, other) for other in params['entities']):
        raise ValueError('Remove the associative Blend before opening or closing this fit spline.')
    sketch = graph.results[sketch_id]
    if (entity.get('curve_spans') or getattr(sketch.tools[index], 'corner_limits', {})
            or any(item.id != sketch_id and sketch_id in feature_dependencies(item) for item in graph.features)
            or any(params.get(key) for key in ('offsets', 'patterns', 'mirrors', 'corners'))
            or any(other.get('curve') == index or index in other.get('curves', ()) for other in params['entities'])
            or any(fit_curve_dependency(item.get('entities'), index, names) for item in params.get('constraints', ()))):
        raise ValueError('Opening or closing requires an independent untrimmed fit spline.')
    if entity.get('fit_closed'):
        del entity['fit_closed']
        entity.pop('fit_period', None)
    else:
        entity['fit_closed'] = True
    candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
    candidate.edit(sketch_id, parameters=params)
    before, after = (value.results[sketch_id].constraint_status.points for value in (graph, candidate))
    if (set(after) != set(before) or any(np.linalg.norm(after[name] - point) > 1e-7 for name, point in before.items())
            or set(candidate.blocked) != set(graph.blocked) or set(candidate.link_issues) != set(graph.link_issues)):
        raise ValueError('Opening or closing this spline would change related sketch geometry.')
    return candidate


def has_periodic_fit_spline_manifest(manifest):
    return _has_sketch_fit_manifest(manifest, 'fit_closed')
