"""Named tangent handles on the actual closed fit-profile loop."""
import build123d as cad
import numpy as np

from UI.model.curve_spans import native_curve
from UI.model.fit_profile_apertures import (
    build_native_fit_region, exact_fit_profile_key, is_fit_aperture, named_fit_aperture_wires,
)
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_fit_insert import _has_sketch_fit_manifest, insertion_source
from UI.model.sketch_fit_periodic_basis import curve_with_periodic_tangents
from UI.model.sketch_fit_profile_tangent import WORLD_TOL, _prove_simple_native_loop, validate_profile_consumers
from UI.model.split_face_review import native_face_area


PERIODIC_FIT_TANGENTS = 'fit_periodic_tangents'
PERIODIC_FIT_TANGENTS_ARCHIVE = 450


def periodic_tangent_slots(slots, count, dimension):
    if not isinstance(slots, list) or len(slots) != count or not any(value is not None for value in slots):
        raise ValueError('Periodic tangent slots do not match the authored closed fit points.')
    items = []
    for index, value in enumerate(slots):
        if value is None:
            continue
        tangent = np.asarray(value, dtype=float)
        if (tangent.shape != (dimension,) or not np.isfinite(tangent).all()
                or not 1.e-8 < np.linalg.norm(tangent) < 1.e7):
            raise ValueError('A tangent handle needs a finite, non-zero length.')
        items.append((index, tangent))
    return tuple(items)


def certify_periodic_fit_profile(sketch, entities, index, expected_key=None):
    if (sketch.linked_edges or sketch.detached_edges
            or any(not item.get('construction', False) and not is_fit_aperture(item)
                   for i, item in enumerate(entities) if i != index)):
        raise ValueError('The periodic handle requires one unambiguous native closed fit profile.')
    holes = named_fit_aperture_wires(sketch, entities)
    named = indexed_sketch_edges(sketch.tools[index], tuple(sketch.plane.z_dir))
    if [source for source, _ in named] != list(range(len(entities[index]['points']))):
        raise ValueError('The periodic handle would repartition the original named spans.')
    edges = [edge for _, edge in named]
    for e in edges:
        if (e.geom_type not in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE) or e.is_closed
                or not e.is_forward or not e.is_valid):
            raise ValueError('Each periodic fit interval needs its own directed native cubic edge.')
        curve, _, _ = native_curve(e)
        if curve.Degree() != 3 or curve.IsRational():
            raise ValueError('The periodic fit intervals must retain their native polynomial geometry.')
    if any((one.position_at(1.) - two.position_at(0.)).length > WORLD_TOL
           for one, two in zip(edges, (*edges[1:], edges[0]), strict=True)):
        raise ValueError('The periodic fit loop no longer joins its authored stations.')
    wire = cad.Wire(edges)
    if not wire.is_valid or not wire.is_closed or len(wire.edges()) != len(edges):
        raise ValueError('The periodic fit loop is no longer a complete native wire.')
    face = cad.Face(wire)
    if not face.is_valid:
        raise ValueError('The periodic fit loop would create an invalid face.')
    _prove_simple_native_loop(face)
    if native_face_area(face) <= WORLD_TOL**2:
        raise ValueError('The periodic fit loop would collapse the reviewed boundary.')
    return exact_fit_profile_key(sketch, build_native_fit_region(face, holes), holes, expected_key)


def periodic_point_candidates(graph, sketch_id, name):
    feature = next((item for item in graph.features if item.id == sketch_id), None)
    if feature is None or feature.kind != 'planar_sketch':
        return ()
    return tuple((index, station) for index, entity in enumerate(feature.parameters.get('entities', ()))
                 if entity.get('type') == 'fit_spline' and entity.get('fit_closed') is True
                 for station, point in enumerate(entity.get('points', ())) if point == name)


def periodic_tangent_source(graph, sketch_id, index, station):
    params, entity, base = insertion_source(graph, sketch_id, index, inserting=False, allow_closed=True,
                                             allow_periodic_tangent=True)
    if not entity.get('fit_closed') or type(station) is not int or not 0 <= station < len(base.x) - 1:
        raise ValueError('Choose one authored point on a closed fit spline.')
    slots = entity.get(PERIODIC_FIT_TANGENTS)
    targets = periodic_tangent_slots(slots, len(base.x)-1, 2) if slots is not None else ()
    return params, entity, base, targets


def periodic_tangent_graph(graph, sketch_id, index, station, derivative=None, *, remove=False):
    params, entity, base, targets = periodic_tangent_source(graph, sketch_id, index, station)
    slots = entity.get(PERIODIC_FIT_TANGENTS, [None] * (len(base.x)-1))
    if remove:
        if slots[station] is None:
            return graph
        slots[station] = None
    else:
        value = curve_with_periodic_tangents(base, targets)(base.x[station], 1) if derivative is None else derivative
        vector = np.asarray(value, dtype=float)
        if slots[station] is not None and vector.shape == (2,) and np.allclose(slots[station], vector, atol=1.e-10, rtol=0.):
            return graph
        slots[station] = vector.tolist()
    if any(value is not None for value in slots):
        periodic_tangent_slots(slots, len(base.x)-1, 2)
        entity[PERIODIC_FIT_TANGENTS] = slots
    else:
        entity.pop(PERIODIC_FIT_TANGENTS, None)
    return verified_periodic_handle_edit(graph, sketch_id, index, params)


def verified_periodic_handle_edit(graph, sketch_id, index, params):
    from UI.model.feature_graph import FeatureGraph

    candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
    candidate.edit(sketch_id, parameters=params)
    before, after = graph.results[sketch_id], candidate.results[sketch_id]
    p, q = before.constraint_status.points, after.constraint_status.points
    if set(p) != set(q) or any(np.linalg.norm(q[name]-value) > 1.e-7 for name, value in p.items()):
        raise ValueError('The periodic tangent would move existing authored fit points.')
    if (set(graph.blocked) != set(candidate.blocked) or graph.link_issues != candidate.link_issues
            or graph.body_names != candidate.body_names):
        raise ValueError('The periodic tangent would change a reviewed sketch dependency.')
    if before.profiles:
        if set(after.profile_keys) != set(before.profile_keys):
            raise ValueError('The periodic tangent would change an existing named profile.')
        previous_entities = graph.feature_step(sketch_id).parameters['entities']
        known_key = certify_periodic_fit_profile(before, previous_entities, index)
        key = certify_periodic_fit_profile(after, params['entities'], index, known_key)
        validate_profile_consumers(candidate, sketch_id, key)
    elif after.profiles:
        raise ValueError('The periodic tangent would add an unreviewed profile.')
    return candidate


def has_periodic_fit_tangents_manifest(manifest):
    return _has_sketch_fit_manifest(manifest, PERIODIC_FIT_TANGENTS)
