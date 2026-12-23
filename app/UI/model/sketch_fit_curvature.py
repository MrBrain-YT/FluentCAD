"""Signed curvature controls for planar fit splines and reviewed simple profiles."""
import numpy as np

from UI.model.sketch_fit_insert import _has_sketch_fit_manifest
from UI.model.sketch_fit_interior import interior_source
from UI.model.sketch_fit_tangent import _validate_tangent_edit
from UI.model.spline_tangent_basis import curve_with_interior_derivatives, signed_curvature


FIT_CURVATURES = 'fit_curvatures'


def fitted_curvature_slots(slots, count):
    if not isinstance(slots, list) or len(slots) != count - 2 or not any(value is not None for value in slots):
        raise ValueError('Curvature slots do not match the authored fit points.')
    result = []
    for index, value in enumerate(slots, 1):
        if value is not None:
            if type(value) not in (int, float) or not np.isfinite(value) or abs(value) > 1e4:
                raise ValueError('Use a finite signed curvature between -10000 and 10000 per mm.')
            result.append((index, float(value)))
    return result


def current_fit_curvature(graph, sketch_id, index, station):
    _, entity, base, tangents = interior_source(graph, sketch_id, index, station)
    curvatures = fitted_curvature_slots(entity[FIT_CURVATURES], len(base.x)) if FIT_CURVATURES in entity else ()
    current = curve_with_interior_derivatives(base, tangents, curvatures)
    u = base.x[station]
    return signed_curvature(current(u, 1), current(u, 2))[0]


def fit_curvature_graph(graph, sketch_id, index, station, value=None, *, remove=False):
    params, entity, base, _ = interior_source(graph, sketch_id, index, station)
    slots = entity.get(FIT_CURVATURES, [None] * (len(base.x) - 2))
    if remove:
        value = None
    elif type(value) not in (int, float) or not np.isfinite(value) or abs(value) > 1e4:
        raise ValueError('Use a finite signed curvature between -10000 and 10000 per mm.')
    if slots[station - 1] == value:
        return graph
    slots[station - 1] = value
    if any(item is not None for item in slots):
        fitted_curvature_slots(slots, len(base.x))
        entity[FIT_CURVATURES] = slots
    else:
        entity.pop(FIT_CURVATURES, None)
    return _validate_tangent_edit(graph, sketch_id, params, profile_curve_index=index)


def has_fit_curvature_manifest(manifest):
    return _has_sketch_fit_manifest(manifest, FIT_CURVATURES)
