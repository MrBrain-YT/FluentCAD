"""Signed curvature targets on closed fit splines with native continuous seams."""
import numpy as np

from UI.model.sketch_fit_insert import _has_sketch_fit_manifest
from UI.model.sketch_fit_periodic_basis import curve_with_periodic_derivatives
from UI.model.sketch_fit_periodic_tangent import periodic_tangent_source, verified_periodic_handle_edit
from UI.model.spline_tangent_basis import signed_curvature


PERIODIC_FIT_CURVATURES = 'fit_periodic_curvatures'
PERIODIC_FIT_CURVATURES_ARCHIVE = 451


def periodic_curvature_slots(slots, count):
    if not isinstance(slots, list) or len(slots) != count or not any(v is not None for v in slots):
        raise ValueError('Periodic curvature slots do not match the authored closed fit points.')
    result = []
    for index, value in enumerate(slots):
        if value is not None:
            if type(value) not in (int, float) or not np.isfinite(value) or abs(value) > 1.e4:
                raise ValueError('Use a finite signed curvature between -10000 and 10000 per mm.')
            result.append((index, float(value)))
    return tuple(result)


def periodic_curvature_source(graph, sketch_id, index, station):
    params, entity, base, tangents = periodic_tangent_source(graph, sketch_id, index, station)
    slots = entity.get(PERIODIC_FIT_CURVATURES)
    target = periodic_curvature_slots(slots, len(base.x)-1) if slots is not None else ()
    return params, entity, base, tangents, target


def current_periodic_curvature(graph, sketch_id, index, station):
    _, _, base, tangent, curvature = periodic_curvature_source(graph, sketch_id, index, station)
    curve = curve_with_periodic_derivatives(base, tangent, curvature)
    time = base.x[station]
    return signed_curvature(curve(time, 1), curve(time, 2))[0]


def periodic_curvature_graph(graph, sketch_id, index, station, value=None, *, remove=False):
    params, entity, base, _, _ = periodic_curvature_source(graph, sketch_id, index, station)
    slots = entity.get(PERIODIC_FIT_CURVATURES, [None] * (len(base.x)-1))
    if remove:
        value = None
    elif type(value) not in (int, float) or not np.isfinite(value) or abs(value) > 1.e4:
        raise ValueError('Use a finite signed curvature between -10000 and 10000 per mm.')
    if slots[station] == value:
        return graph
    slots[station] = value
    if any(item is not None for item in slots):
        periodic_curvature_slots(slots, len(base.x)-1)
        entity[PERIODIC_FIT_CURVATURES] = slots
    else:
        entity.pop(PERIODIC_FIT_CURVATURES, None)
    return verified_periodic_handle_edit(graph, sketch_id, index, params)


def has_periodic_fit_curvatures_manifest(manifest):
    return _has_sketch_fit_manifest(manifest, PERIODIC_FIT_CURVATURES)
