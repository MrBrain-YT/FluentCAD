"""Stable construction directions for the Along Vector sketch tool."""
from copy import deepcopy

import build123d as cad

from UI.model.sketch_projection_model_direction import model_direction_choices, resolve_model_direction, validate_model_direction


PROJECTION_DIRECTION_ARCHIVE = 582
PROJECTION_DIRECTION_REFERENCE = 'direction_reference'
DIRECTION_KEYS = ('axis', 'x', 'y', 'z')


def make_projection_direction(feature_id, axis, reverse=False):
    if type(reverse) is not bool:
        raise ValueError('A projection direction can only be reversed explicitly.')
    reference = {'feature_id': feature_id, 'axis': axis, 'sense': -1 if reverse else 1}
    validate_projection_direction(reference)
    return reference


def make_projection_line_direction(feature_id, curve, reverse=False):
    if type(reverse) is not bool:
        raise ValueError('A projection direction can only be reversed explicitly.')
    reference = {'feature_id': feature_id, 'curve': curve, 'sense': -1 if reverse else 1}
    validate_projection_direction(reference)
    return reference


def make_projection_model_direction(feature_id, witness, reverse=False):
    if type(reverse) is not bool:
        raise ValueError('A projection direction can only be reversed explicitly.')
    reference = {'feature_id': feature_id, 'model': deepcopy(witness), 'sense': -1 if reverse else 1}
    validate_projection_direction(reference)
    return reference


def validate_projection_direction(reference):
    if (not isinstance(reference, dict)
            or set(reference) not in ({'feature_id', 'axis', 'sense'}, {'feature_id', 'curve', 'sense'},
                                      {'feature_id', 'model', 'sense'})
            or not isinstance(reference['feature_id'], str) or not 1 <= len(reference['feature_id']) <= 128
            or type(reference['sense']) is not int or reference['sense'] not in (-1, 1)):
        raise ValueError('Invalid construction direction reference.')
    if 'axis' in reference:
        if reference['axis'] not in DIRECTION_KEYS:
            raise ValueError('Invalid construction direction reference.')
    elif 'model' in reference:
        validate_model_direction(reference['model'], reference['feature_id'])
    elif not isinstance(reference['curve'], str) or not 1 <= len(reference['curve']) <= 1024:
        raise ValueError('Invalid straight sketch direction reference.')


def projection_direction_dependency(link):
    reference = link.get(PROJECTION_DIRECTION_REFERENCE) if isinstance(link, dict) else None
    return reference.get('feature_id') if isinstance(reference, dict) else None


def resolve_projection_direction(reference, results, body_names=None):
    validate_projection_direction(reference)
    feature = results.get(reference['feature_id'])
    axis = reference.get('axis')
    if 'model' in reference:
        direction, _ = resolve_model_direction(reference['model'], reference['feature_id'], feature,
                                               (body_names or {}).get(reference['feature_id']))
    elif 'curve' in reference:
        from UI.model.project_to_surface import named_surface_projection_lines

        segment = dict(named_surface_projection_lines(feature)).get(reference['curve'])
        if segment is None:
            raise ValueError('The named straight segment for the projection direction is unavailable.')
        direction = segment.position_at(1.) - segment.position_at(0.)
        if direction.length <= 1.e-8:
            raise ValueError('The projection direction segment has collapsed.')
    elif axis == 'axis' and isinstance(feature, cad.Axis):
        direction = feature.direction
    elif axis in ('x', 'y', 'z') and isinstance(feature, cad.Plane):
        direction = getattr(feature, axis + '_dir')
    else:
        raise ValueError('The construction feature for the projection direction is unavailable.')
    unit = direction.normalized() * reference['sense']
    return tuple(unit)


def construction_projection_directions(graph, before=None):
    from UI.model.project_to_surface import named_surface_projection_lines

    choices = []
    for step in graph.features:
        if step.id == before:
            break
        result = graph.results.get(step.id)
        if step.kind == 'datum_axis' and isinstance(result, cad.Axis):
            choices.append((step, ('axis',)))
        elif step.kind == 'datum_plane' and isinstance(result, cad.Plane):
            choices.append((step, ('x', 'y', 'z')))
        elif step.kind in ('rectangle_sketch', 'planar_sketch'):
            named = named_surface_projection_lines(result)
            if named:
                choices.append((step, tuple(('curve', key) for key, _ in named)))
        elif supported := model_direction_choices(result):
            choices.append((step, supported))
    return tuple(reversed(choices))
