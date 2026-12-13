"""Interior fit-point handles for independent open planar splines."""
import numpy as np

from UI.model.sketch_fit_insert import _has_sketch_fit_manifest, insertion_source
from UI.model.sketch_fit_tangent import _validate_tangent_edit
from UI.model.spline_tangent_basis import curve_with_interior_derivatives


INTERIOR_TANGENTS = 'fit_interior_tangents'


def fitted_tangent_slots(slots, count, dimension):
    """Validate persisted derivative slots independently of rendering."""
    if not isinstance(slots, list) or len(slots) != count - 2 or not any(v is not None for v in slots):
        raise ValueError('Interior tangent slots do not match the authored fit points.')
    output = []
    for index, value in enumerate(slots, 1):
        if value is None:
            continue
        vector = np.asarray(value, dtype=float)
        if (vector.shape != (dimension,) or not np.isfinite(vector).all()
                or not 1e-8 < np.linalg.norm(vector) < 1e7):
            raise ValueError('A tangent handle needs a finite, non-zero length.')
        output.append((index, vector))
    return output


def interior_point_candidates(graph, sketch_id, name):
    feature = next((item for item in graph.features if item.id == sketch_id), None)
    if feature is None or feature.kind != 'planar_sketch':
        return ()
    return tuple((index, position) for index, entity in enumerate(feature.parameters.get('entities', ()))
                 if entity.get('type') == 'fit_spline' and not entity.get('fit_closed')
                 for position, point in enumerate(entity.get('points', ())[1:-1], 1) if point == name)


def interior_source(graph, sketch_id, index, station):
    params, entity, base = insertion_source(graph, sketch_id, index, inserting=False, allow_interior=True)
    if type(station) is not int or not 1 <= station < len(base.x) - 1:
        raise ValueError('Choose an interior fit point for an interior tangent.')
    if entity.get('fit_end_tangents') is not None:
        raise ValueError('Deactivate endpoint tangent handles before editing an interior handle.')
    slots = entity.get(INTERIOR_TANGENTS)
    targets = fitted_tangent_slots(slots, len(base.x), 2) if slots is not None else []
    return params, entity, base, targets


def interior_tangent_graph(graph, sketch_id, index, station, derivative=None, *, remove=False):
    params, entity, base, targets = interior_source(graph, sketch_id, index, station)
    slots = entity.get(INTERIOR_TANGENTS, [None] * (len(base.x) - 2))
    if remove:
        if slots[station - 1] is None:
            return graph
        slots[station - 1] = None
    else:
        if derivative is None:
            current = curve_with_interior_derivatives(base, targets)
            derivative = current(base.x[station], 1)
        vector = np.asarray(derivative, dtype=float)
        previous = slots[station - 1]
        if previous is not None and vector.shape == (2,) and np.allclose(previous, vector, rtol=0., atol=1e-10):
            return graph
        slots[station - 1] = vector.tolist()
    if any(item is not None for item in slots):
        fitted_tangent_slots(slots, len(base.x), 2)
        entity[INTERIOR_TANGENTS] = slots
    else:
        entity.pop(INTERIOR_TANGENTS, None)
    return _validate_tangent_edit(graph, sketch_id, params)


def has_interior_fit_tangent_manifest(manifest):
    return _has_sketch_fit_manifest(manifest, INTERIOR_TANGENTS)
