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
