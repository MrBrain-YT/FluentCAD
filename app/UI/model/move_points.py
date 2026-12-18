"""Resolve exact solid-vertex anchors for rigid Move features."""
import numpy as np

from UI.model.geometry_references import resolve_reference


def point_translation(shape, indices, source, target, *, copy=False):
    """Source/target are resolved vertex indices; a tuple is a world-space target."""
    vertices = list(shape.vertices())
    solids = list(shape.solids())

    def vertex(index, moving, role):
        if type(index) is not int or not 0 <= index < len(vertices):
            raise ValueError(f'Select a {role} vertex.')
        result = vertices[index]
        owners = [i for i, body in enumerate(solids) if any(v.is_same(result) for v in body.vertices())]
        if len(owners) != 1:
            raise ValueError(f'The {role} vertex is ambiguous.')
        if moving is not None and (owners[0] in indices) != moving:
            raise ValueError('Pick a source vertex on a selected body.' if moving else
                             'Pick a destination on a stationary body, or choose Create Copy.')
        return np.asarray(tuple(result.center()), dtype=float)

    origin = vertex(source, True, 'source')
    if isinstance(target, (list, tuple)):
        destination = np.asarray(target, dtype=float)
        if destination.shape != (3,) or not np.isfinite(destination).all():
            raise ValueError('Enter three finite destination coordinates.')
    else:
        destination = vertex(target, None if copy else False, 'destination')
    delta = destination - origin
    return tuple(float(x) if abs(x) > 1e-8 else 0. for x in delta)


def move_datum_dependency(parameters):
    reference = parameters.get('move_destination')
    if isinstance(reference, dict) and reference.get('kind') == 'align_datum':
        if set(reference) != {'kind', 'feature_id'} or not isinstance(ref := reference.get('feature_id'), str) or not ref:
            raise ValueError('Select an earlier named construction point.')
        return ref
    return None


def reference_translation(shape, feature_id, names, indices, parameters, number, results=None):
    def resolve(key):
        reference = parameters.get(key)
        if not isinstance(reference, dict) or reference.get('kind') != 'vertex':
            raise ValueError('Move anchor must reference a solid vertex.')
        return resolve_reference(reference, shape, feature_id, body_names=names)

    origin = resolve('move_origin')
    if 'move_destination' in parameters and 'position' not in parameters:
        if move_datum_dependency(parameters) is None:
            destination = resolve('move_destination')
        else:
            from UI.model.align_faces import resolve_fixed_target

            destination = tuple(resolve_fixed_target(parameters['move_destination'], 'vertex', results))
    elif 'position' in parameters and 'move_destination' not in parameters:
        destination = tuple(number(x) for x in parameters['position'])
    else:
        raise ValueError('Choose exactly one Move destination.')
    return point_translation(shape, indices, origin, destination, copy=bool(parameters.get('copy', False)))
