"""Preflight native curve deletion without dropping unrelated constraints."""
from dataclasses import dataclass

import numpy as np

from UI.model.curve_spans import CURVE_TYPES
from UI.model.feature_graph import FeatureGraph, feature_dependencies
from UI.model.parametric_sketch import circle_radius_name, ellipse_radius_name, ELLIPSE_AXES
from UI.model.sketch_modify import _shift_references


ELLIPSE_INDEX_REFERENCES = {
    'tangent_arc_ellipse', 'curvature_arc_ellipse', 'tangent_spline_ellipse', 'curvature_spline_ellipse',
}
SPLINE_TYPES = CURVE_TYPES - {'ellipse'}


@dataclass(frozen=True)
class CurveDeletion:
    graph: FeatureGraph
    kind: str
    removed: tuple


def _native_points(entity):
    values = entity.get('points', [entity.get('center')])
    return tuple(value for value in values if isinstance(value, str))


def native_delete_supported(entity):
    kind = entity['type']
    if kind in ('line_blend', 'curve_blend'):
        return True
    if kind == 'circle':
        return isinstance(entity.get('center'), str)
    refs = entity.get('points')
    if kind in SPLINE_TYPES:
        return (isinstance(refs, list) and len(refs) >= 3 and all(isinstance(ref, str) for ref in refs))
    return (kind in ('line', 'arc') and isinstance(refs, list)
            and len(refs) == (2 if kind == 'line' else 3)
            and all(isinstance(ref, str) for ref in refs) and len(set(refs)) == len(refs))


def _curve_key(kind, names):
    if kind in SPLINE_TYPES:
        return (kind, *names)
    # The first two arc values are its endpoints; the last is its through point.
    return (kind, *sorted(names[:2]), *names[2:])


def _depends_on_curve(ref, *, point_names, entity_index, kind, missing_curve, top=True):
    if isinstance(ref, str):
        return ref in point_names or (kind == 'circle' and ref == circle_radius_name(entity_index))
    if not isinstance(ref, list):
        return False
    if len(ref) >= 2 and isinstance(ref[0], str) and ref[0].startswith('@') and type(ref[1]) is int:
        if ref[1] == entity_index:
            return True
    if not top and missing_curve is not None and all(isinstance(item, str) for item in ref):
        # A fit or Bézier reference can survive deletion of every private
        # point when all of the spline's nodes are shared with other curves.
        if kind == 'fit_spline' and ref == ['@fit', *missing_curve[1:]]:
            return True
        if kind in ('line', 'arc', 'spline') and _curve_key(kind, ref) == missing_curve:
            return True
    return any(_depends_on_curve(item, point_names=point_names, entity_index=entity_index,
                                 kind=kind, missing_curve=missing_curve, top=False) for item in ref)


def _check_dependent_profiles(before, after):
    if before.profile_keys != after.profile_keys:
        raise ValueError('Deleting this curve would change a downstream sketch profile reference.')
    for key, old, new in zip(before.profile_keys, before.profiles, after.profiles):
        if key is not None:
            continue
        common = old.intersect(new)
        faces = common if isinstance(common, list) else common.faces() if common else ()
        tolerance = max(1e-8, old.area * 1e-8)
        if abs(old.area - new.area) > tolerance or abs(sum(face.area for face in faces) - old.area) > tolerance:
            raise ValueError('Deleting this curve would leave a downstream profile ambiguous.')


def plan_curve_deletion(graph, sketch_id, entity_index):
    """Build a disposable candidate; losing any model dependency is forbidden."""
    features = graph.features
    feature = next((item for item in features if item.id == sketch_id), None)
    if feature is None or feature.kind != 'planar_sketch':
        raise ValueError('Edit a native planar sketch before deleting a curve.')
    params = feature.parameters
    entities = params.get('entities', ())
    if type(entity_index) is not int or not 0 <= entity_index < len(entities):
        raise ValueError('Select a native straight segment, arc, circle, spline, or Blend.')
    entity = entities[entity_index]
    kind = entity['type']
    names = _native_points(entity)
    if not native_delete_supported(entity):
        raise ValueError('Delete supports named straight segments, circular arcs, circles, splines, and Blends. Split polylines first.')
    others = [item for i, item in enumerate(entities) if i != entity_index]
    for other in others:
        if other.get('curve') == entity_index or entity_index in other.get('curves', ()):
            raise ValueError('Another sketch curve uses this source. Remove that dependency first.')
        if type(other.get('curve')) is int:
            other['curve'] -= other['curve'] > entity_index
        if 'curves' in other:
            other['curves'] = [index - (index > entity_index) for index in other['curves']]
    params['entities'] = others
    remaining_points = {name for item in others for name in _native_points(item)}
    removed_points = set(names) - remaining_points
    curve_key = _curve_key(kind, names)
    missing_curve = curve_key if kind != 'circle' and not any(
        other['type'] == kind and _curve_key(kind, _native_points(other)) == curve_key for other in others) else None
    removed, kept = [], []
    for constraint in params.get('constraints', ()):
        refs = constraint['entities']
        if _depends_on_curve(refs, point_names=removed_points, entity_index=entity_index,
                             kind=kind, missing_curve=missing_curve):
            removed.append(constraint)
            continue
        shifted = _shift_references(refs, entity_index)
        if constraint['kind'] in ELLIPSE_INDEX_REFERENCES and len(shifted) == 3 and type(shifted[2]) is int:
            shifted[2] -= shifted[2] > entity_index
        kept.append({**constraint, 'entities': shifted})
    if 'constraints' in params:
        params['constraints'] = kept
    for name in removed_points:
        params['points'].pop(name)

    source = graph.results[sketch_id]
    state = source.constraint_status
    for name, point in params['points'].items():
        params['points'][name] = [value if isinstance(value, str) else float(solved)
                                  for value, solved in zip(point, state.points[name])]
    expected_radii = {}
    for index, item in enumerate(others):
        old_index = index + (index >= entity_index)
        if item['type'] == 'circle':
            old, new = (circle_radius_name(i) for i in (old_index, index))
            expected_radii[new] = state.radii[old]
            if not isinstance(item['radius'], str):
                item['radius'] = float(state.radii[old])
        elif item['type'] == 'ellipse':
            for axis in ELLIPSE_AXES:
                old = ellipse_radius_name(old_index, axis)
                if old in state.radii:
                    expected_radii[ellipse_radius_name(index, axis)] = state.radii[old]

    try:
        candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
        candidate.edit(sketch_id, parameters=params)
    except (ValueError, RuntimeError) as exc:
        raise ValueError(f'Cannot delete the curve without breaking a dependency: {exc}') from exc
    if (candidate.blocked.keys() - graph.blocked.keys()
            or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                   for key, issues in candidate.link_issues.items())):
        raise ValueError('Deleting this curve would break a projected link or a model feature.')
    after = candidate.results[sketch_id]
    final = after.constraint_status
    if (any(np.linalg.norm(final.points[name] - state.points[name]) > 1e-6 for name in params['points'])
            or any(abs(final.radii[name] - radius) > 1e-6 for name, radius in expected_radii.items())):
        raise ValueError('Deleting this curve would move the remaining sketch geometry.')
    if any(item.id != sketch_id and sketch_id in feature_dependencies(item) for item in features):
        _check_dependent_profiles(source, after)
    labels = {'line_blend': 'Blend', 'curve_blend': 'Blend', 'fit_spline': 'fit point spline',
              'nurbs': 'NURBS', 'periodic_nurbs': 'periodic NURBS'}
    return CurveDeletion(candidate, labels.get(kind, kind), tuple(removed))
