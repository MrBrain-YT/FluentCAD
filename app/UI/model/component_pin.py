"""Occurrence-scoped lock of the current authored pose in a root assembly."""
from collections import Counter
from dataclasses import dataclass
from types import SimpleNamespace

from UI.model.component_graph import component_occurrence_projection, descendant_components, valid_component_identity


PIN_KIND = 'component_pose_pin'


@dataclass(frozen=True)
class ComponentPin:
    occurrence: str
    pinned: bool
    members: tuple[str, ...]


def pin_arguments(feature):
    args = feature.parameters
    if (feature.input_id is not None or set(args) != {'component', 'occurrence', 'pinned', 'members'}
            or not isinstance(args['component'], str) or not 1 <= len(args['component']) <= 128
            or not valid_component_identity(args['occurrence']) or type(args['pinned']) is not bool
            or not isinstance(args['members'], list) or len(args['members']) > 1024
            or any(not isinstance(body, str) or not 1 <= len(body) <= 4096 for body in args['members'])
            or len(set(args['members'])) != len(args['members']) or bool(args['members']) != args['pinned']):
        raise ValueError('Invalid assembly Pin data.')
    return args['component'], ComponentPin(args['occurrence'], args['pinned'], tuple(sorted(args['members'])))


def active_pins(features, results):
    active = {}
    for feature in features:
        if feature.kind != PIN_KIND or not isinstance(pin := results.get(feature.id), ComponentPin):
            continue
        if pin.pinned:
            active[pin.occurrence] = pin
        else:
            active.pop(pin.occurrence, None)
    return active


def require_not_pinned(features, results, occurrences):
    from UI.model.component_ground import active_grounds

    selected = set(occurrences)
    grounds = active_grounds(features, results)
    if any(ground.child_occurrence in selected for ground in grounds.values()):
        raise ValueError('Unground the child or move its parent instead.')
    active = active_pins(features, results)
    if active.keys() & selected:
        raise ValueError('Unpin the selected moving component before changing its placement.')


def guard_pinned_body_move(features, results, names, indices):
    active = active_pins(features, results)
    if not active:
        return
    affected = tuple(names[i] if i < len(names) else None for i in indices)
    if None in affected:
        raise ValueError('Move cannot resolve selected bodies while components are pinned.')
    _, _, owners = component_occurrence_projection(SimpleNamespace(features=features, results=results))
    if (any(set(pin.members).intersection(affected) for pin in active.values())
            or any(owners.get(body) in active for body in affected)):
        raise ValueError('Unpin the selected moving component before changing its placement.')


def guard_pinned_assignment(features, results, assigned, destination):
    active = active_pins(features, results)
    if not active:
        return
    occurrence = getattr(getattr(results.get(destination), 'occurrence', None), 'identity', None)
    _, _, owners = component_occurrence_projection(SimpleNamespace(features=features, results=results))
    if (occurrence in active or any(set(pin.members).intersection(assigned) for pin in active.values())
            or any(owners.get(body) in active for body in assigned)):
        raise ValueError('Unpin the component before transferring its bodies.')


def _scope(features, results, body_names, component, occurrence):
    from UI.model.feature_graph import FeatureGraph

    records, _, owners = component_occurrence_projection(SimpleNamespace(features=features, results=results))
    record = records.get(component)
    if (record is None or record.occurrence.identity != occurrence or record.occurrence.owner_definition_id is not None
            or not any(step.id == component and step.kind == 'component_create' for step in features)
            or sum(other.definition.identity == record.definition.identity for other in records.values()) != 1
            or descendant_components(records, record.definition.identity)):
        raise ValueError('Choose a native independent root component without child components.')
    solid = FeatureGraph._solid_id(features, results, len(features))
    current = body_names.get(solid, ())
    members = tuple(sorted(body for body, owner in owners.items() if owner == occurrence))
    counts = Counter(current)
    if (solid is None or len(current) != len(results[solid].solids()) or not members
            or any(counts[body] != 1 for body in members)):
        raise ValueError('The component needs uniquely identified active solid bodies.')
    return members


def build_component_pin(feature, prefix, results, body_names):
    component, pin = pin_arguments(feature)
    if not any(step.id == component and step.kind == 'component_create' for step in prefix):
        raise ValueError('The pinned component must be created earlier in the Timeline.')
    if pin.pinned:
        try:
            if _scope(prefix, results, body_names, component, pin.occurrence) != pin.members:
                raise ValueError('Pinned component ownership changed. Pin its current bodies again.')
        except ValueError as exc:
            return None, str(exc)
    else:
        # A later unpin can always clear the old occurrence lock, including
        # when prior edited geometry has since invalidated its lock witness.
        from UI.model.component_graph import ComponentCreation
        parent = results.get(component)
        if not isinstance(parent, ComponentCreation) or parent.occurrence.identity != pin.occurrence:
            return None, 'The original occurrence is unavailable.'
    return pin, None


def set_component_pin(graph, occurrence, pinned):
    from UI.model.component_graph import ASSEMBLY_JOINT_KINDS
    from UI.model.feature_graph import Feature

    if (graph is None or type(pinned) is not bool
            or any(step.kind in ASSEMBLY_JOINT_KINDS and not step.suppressed for step in graph.features)):
        raise ValueError('Pin or unpin before adding an active assembly joint or group.')
    records, _, _ = component_occurrence_projection(graph)
    component = next((key for key, record in records.items() if record.occurrence.identity == occurrence), None)
    if component is None:
        raise ValueError('Choose an active independent root component.')
    if (occurrence in active_pins(graph.features, graph.results)) == pinned:
        return graph
    members = _scope(graph.features, graph.results, graph.body_names, component, occurrence) if pinned else ()
    feature = Feature.create('Pin Component' if pinned else 'Unpin Component', PIN_KIND,
                             {'component': component, 'occurrence': occurrence, 'pinned': pinned,
                              'members': list(members)})
    candidate = graph.inserting(len(graph.features), [feature])
    if feature.id not in candidate.results or candidate.latest_solid is not graph.latest_solid:
        raise ValueError(candidate.blocked.get(feature.id, 'Could not update the component lock.'))
    return candidate
