"""Authored ownership of a planar sketch inside a native component."""

from types import SimpleNamespace

from UI.model.component_graph import active_component_creation, valid_component_identity


COMPONENT_SKETCH_ARCHIVE_VERSION = 312
SKETCH_SCOPE = 'component_scope'


def read_sketch_scope(parameters):
    if SKETCH_SCOPE not in parameters:
        return None
    data = parameters[SKETCH_SCOPE]
    if (not isinstance(data, dict) or set(data) != {'component', 'occurrence'}
            or not isinstance(data['component'], str) or not 1 <= len(data['component']) <= 128
            or not valid_component_identity(data['occurrence'])):
        raise ValueError('Invalid component sketch ownership.')
    return data['component'], data['occurrence']


def sketch_scope_for(graph, occurrence):
    if occurrence is None:
        return {}
    destination = active_component_creation(graph, occurrence) if graph is not None else None
    if destination is None:
        raise ValueError('Activate an editable component before creating its sketch.')
    return {SKETCH_SCOPE: {'component': destination[0], 'occurrence': occurrence}}


def check_sketch_owner(parameters, features, results):
    scope = read_sketch_scope(parameters)
    if scope is None:
        return None
    # The prefix is authoritative: a feature may not borrow a later
    # occurrence or silently become a root sketch after suppression.
    graph = SimpleNamespace(features=features, results=results,
                            feature_step=lambda key: next((step for step in features if step.id == key), None))
    actual = active_component_creation(graph, scope[1])
    if actual is None or actual[0] != scope[0]:
        raise ValueError('The sketch no longer belongs to its original editable component.')
    return scope


def check_component_sketch_commit(before, after, identity, occurrence):
    """Permit only the reviewed sketch and, for new sketches, its new datum."""
    if before is None:
        return False
    old, new = {step.id: step for step in before.features}, {step.id: step for step in after.features}
    feature = new.get(identity)
    if (feature is None or feature.kind != 'planar_sketch' or identity not in after.results
            or read_sketch_scope(feature.parameters) != read_sketch_scope(sketch_scope_for(before, occurrence))
            or set(old) - set(new)):
        return False
    if identity in old:
        original = old[identity]
        if (original.input_id != feature.input_id or read_sketch_scope(original.parameters) != read_sketch_scope(feature.parameters)
                or set(new) != set(old)):
            return False
    else:
        plane = new.get(feature.input_id)
        if (plane is None or plane.kind != 'datum_plane' or set(new) - set(old) != {identity, plane.id}
                or plane.id not in after.results):
            return False
        from UI.model.component_datum_scope import read_datum_scope
        if (scope:=read_datum_scope(plane.parameters)) is not None and scope!=read_sketch_scope(feature.parameters):
            return False
    return all(key == identity or step == new[key] for key, step in old.items())


def check_component_sketch_redefinition(before, after, identifier, occurrence):
    """Allow exactly the reviewed change of parent datum for one owned sketch."""
    from UI.model.component_datum_scope import COMPONENT_LOCAL_DATUM, read_datum_scope
    from UI.model.component_graph import component_projection

    if before is None:
        return False
    owner = active_component_creation(before, occurrence)
    previous, revised = before.feature_step(identifier), after.feature_step(identifier)
    from UI.model.lost_sketch_support import has_lost_sketch_support,recover_lost_sketch_plane
    if has_lost_sketch_support(before,identifier):
        if owner is None or previous is None or revised is None or revised.kind!='planar_sketch':return False
        try:
            plan=recover_lost_sketch_plane(before,identifier,revised.input_id,component_occurrence=occurrence)
            return (plan.restored_lost_support and plan.graph.to_data()==after.to_data()
                    and plan.graph.body_names==after.body_names and plan.graph.blocked==after.blocked
                    and plan.graph.link_issues==after.link_issues and plan.graph.measurements==after.measurements
                    and component_projection(plan.graph)==component_projection(after))
        except (ValueError,RuntimeError,KeyError):return False
    if (owner is None or previous is None or revised is None or previous.kind != 'planar_sketch'
            or identifier not in before.results or identifier not in after.results
            or previous.input_id == revised.input_id
            or read_sketch_scope(previous.parameters) != (owner[0], occurrence)):
        return False
    target = before.feature_step(revised.input_id)
    earlier = set()
    for item in before.features:
        if item.id == identifier:
            break
        earlier.add(item.id)
    if (target is None or target.id not in before.results
            or target.kind != 'datum_plane' or target.parameters.get('method') != COMPONENT_LOCAL_DATUM
            or read_datum_scope(target.parameters) != (owner[0], occurrence)):
        return False
    if target.id not in earlier:
        from UI.model.sketch_redefine_plane import _stage_later_datum

        try:
            before, _ = _stage_later_datum(before, identifier, target.id, component_occurrence=occurrence)
        except (ValueError, RuntimeError):
            return False
    from dataclasses import replace

    # A moved live point may refresh its derived fallback. Use the exact
    # replay as the sole authority for that difference; never trust supplied
    # link metadata or a candidate's edited geometry as a new recipe.
    if previous.parameters != revised.parameters:
        from UI.model.component_origin_redefine import review_component_origin_redefinition
        from UI.model.sketch_redefine_plane import SketchFrameChange, redefine_sketch_plane

        try:
            plan = redefine_sketch_plane(before, identifier, target.id, allow_reorient=True, allow_coplanar=True,
                                         allow_reproject=True, component_occurrence=occurrence)
            if (not plan.reprojected_links or plan.graph.to_data() != after.to_data()
                    or before.latest_solid is not after.latest_solid
                    or plan.graph.body_names != after.body_names or plan.graph.blocked != after.blocked
                    or plan.graph.link_issues != after.link_issues or plan.graph.measurements != after.measurements):
                return False
            frame = SketchFrameChange(before.results[identifier].plane, after.results[identifier].plane)
            review, _ = review_component_origin_redefinition(before, after, identifier, frame)
            return review.link_ids == plan.reprojected_links
        except (ValueError, RuntimeError, KeyError):
            return False
    expected = [replace(item, input_id=target.id) if item.id == identifier else item for item in before.features]
    unchanged = (tuple(expected) == after.features
            and {key: value for key, value in before.to_data().items() if key != 'features'} ==
                {key: value for key, value in after.to_data().items() if key != 'features'}
            and before.body_names == after.body_names and component_projection(before) == component_projection(after))

    if not unchanged or before.link_issues != after.link_issues or before.blocked != after.blocked:
        return False
    from UI.model.component_sketch_body_redefine import check_owned_body_consumer, owned_body_consumer
    from UI.model.sketch_redefine_plane import SketchFrameChange, _fixed_spatial_curves, _same_local_sketch

    try:
        witness = owned_body_consumer(before, previous, (owner[0], occurrence))
        original, changed = before.results[identifier], after.results[identifier]
        transform = SketchFrameChange(original.plane, changed.plane)
        return (_same_local_sketch(original, changed, transform,
                                  _fixed_spatial_curves(previous.parameters, original))
                and before.measurements.get(identifier) == after.measurements.get(identifier)
                and (before.latest_solid is after.latest_solid if witness is None else
                     check_owned_body_consumer(before, after, witness, transform)))
    except (ValueError, RuntimeError):
        return False
