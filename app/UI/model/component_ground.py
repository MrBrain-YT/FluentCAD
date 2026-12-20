"""Persistent child-to-parent lock for native hierarchy placement."""
from dataclasses import dataclass
from types import SimpleNamespace

from UI.model.component_graph import component_projection, valid_component_identity


GROUND_KIND = 'component_ground_to_parent'


@dataclass(frozen=True)
class ParentGround:
    child: str
    parent: str
    child_occurrence: str
    parent_occurrence: str
    enabled: bool


def ground_arguments(feature):
    args = feature.parameters
    if (feature.input_id is not None or set(args) != {
            'child', 'parent', 'child_occurrence', 'parent_occurrence', 'enabled'}
            or any(not isinstance(args[key], str) or not 1 <= len(args[key]) <= 128 for key in ('child', 'parent'))
            or args['child'] == args['parent']
            or any(not valid_component_identity(args[key]) for key in ('child_occurrence', 'parent_occurrence'))
            or args['child_occurrence'] == args['parent_occurrence'] or type(args['enabled']) is not bool):
        raise ValueError('Invalid Ground To Parent data.')
    return ParentGround(**args)


def active_grounds(features, results):
    active = {}
    for feature in features:
        if feature.kind == GROUND_KIND and isinstance(ground := results.get(feature.id), ParentGround):
            if ground.enabled:
                active[ground.child] = ground
            else:
                active.pop(ground.child, None)
    return active


def _binds(ground, records):
    child, parent = records.get(ground.child), records.get(ground.parent)
    return (child is not None and parent is not None
            and child.occurrence.identity == ground.child_occurrence
            and parent.occurrence.identity == ground.parent_occurrence
            and child.occurrence.owner_definition_id == parent.definition.identity)


def grounded_descendants(records, active, definition):
    """Only chains in which *all* intervening child-to-parent links are grounded."""
    known = {definition}
    selected = {}
    for key, child in records.items():
        ground = active.get(key)
        if ground and child.occurrence.owner_definition_id in known and _binds(ground, records):
            selected[key] = child
            known.add(child.definition.identity)
    return selected


def build_parent_ground(feature, prefix, results):
    ground = ground_arguments(feature)
    native = {step.id for step in prefix if step.kind == 'component_create'}
    if not {ground.child, ground.parent} <= native:
        raise ValueError('Ground To Parent requires earlier native parent and child components.')
    records, _ = component_projection(SimpleNamespace(features=prefix, results=results))
    if not _binds(ground, records):
        return None, 'The original parent and child are no longer related in this Timeline position.'
    return ground, None


def guard_grounded_body_move(features, results, names, indices):
    active = active_grounds(features, results)
    if not active:
        return
    records, owners = component_projection(SimpleNamespace(features=features, results=results))
    touching = {records[key].definition.identity for ground in active.values() if _binds(ground, records)
                for key in (ground.child, ground.parent)}
    if any(i >= len(names) or names[i] is None or owners.get(names[i]) in touching for i in indices):
        raise ValueError('Use assembly position controls to move a grounded parent and child together.')


def guard_grounded_assignment(features, results, assigned, destination):
    active = active_grounds(features, results)
    if not active:
        return
    records, owners = component_projection(SimpleNamespace(features=features, results=results))
    bound = {records[key].definition.identity for key, ground in active.items() if _binds(ground, records)}
    if destination in active or any(owners.get(identity) in bound for identity in assigned):
        raise ValueError('Unground the child before transferring its bodies.')


def guard_grounded_removal(occurrence, features, results):
    if any(occurrence == ground.child_occurrence for ground in active_grounds(features, results).values()):
        raise ValueError('Unground the component before removing it.')


def set_parent_ground(graph, occurrence, enabled):
    from UI.model.component_graph import ASSEMBLY_JOINT_KINDS
    from UI.model.feature_graph import Feature

    if (graph is None or type(enabled) is not bool
            or any(step.kind in ASSEMBLY_JOINT_KINDS and not step.suppressed for step in graph.features)):
        raise ValueError('Ground or unground before adding an active assembly joint or group.')
    records, _ = component_projection(graph)
    child_id = next((key for key, record in records.items() if record.occurrence.identity == occurrence), None)
    child = records.get(child_id)
    if child is None or child.occurrence.owner_definition_id is None:
        raise ValueError('Choose a native child component with a parent.')
    parent_id, parent = next((key, record) for key, record in records.items()
                             if record.definition.identity == child.occurrence.owner_definition_id)
    if (child_id in active_grounds(graph.features, graph.results)) == enabled:
        return graph
    args = {'child': child_id, 'parent': parent_id, 'child_occurrence': occurrence,
            'parent_occurrence': parent.occurrence.identity, 'enabled': enabled}
    feature = Feature.create('Ground To Parent' if enabled else 'Unground From Parent', GROUND_KIND, args)
    candidate = graph.inserting(len(graph.features), (feature,))
    if feature.id not in candidate.results or candidate.latest_solid is not graph.latest_solid:
        raise ValueError(candidate.blocked.get(feature.id, 'Ground state could not be changed.'))
    return candidate
