"""Exact appearance targets for native occurrences, not shared definitions."""

from collections import Counter
from dataclasses import dataclass

from UI.model.component_graph import LINKED_KIND, component_occurrence_projection, descendant_components
from UI.model.linked_occurrence import instance_arguments, member_name


@dataclass(frozen=True)
class ComponentAppearanceTarget:
    source_feature: str
    definition: str
    body_ids: tuple[str, ...]
    indices: tuple[int, ...]


def _plain_link(graph, feature, record, records, owners):
    if set(feature.parameters) - {'component', 'original', 'occurrence', 'members', 'offset', 'rotation'}:
        return None
    try:
        source, original, occurrence, members, _, _ = instance_arguments(feature)
    except ValueError:
        return None
    canonical = records.get(source)
    source_feature = graph.feature_step(source)
    if (canonical is None or source_feature is None or source_feature.kind != 'component_create'
            or canonical.occurrence.identity != original or occurrence != record.occurrence.identity
            or canonical.definition.identity != record.definition.identity
            or canonical.occurrence.owner_definition_id is not None
            or descendant_components(records, record.definition.identity)):
        return None
    if set(members) != {body for body, owner in owners.items() if owner == original}:
        return None
    return {member_name(feature.id, body) for body in members}


def _target(graph, occurrence, names, records, owners, hidden):
    matches = [(source, record) for source, record in records.items()
               if record.occurrence.identity == occurrence]
    if len(matches) != 1:
        return None
    source, record = matches[0]
    feature = graph.feature_step(source)
    if feature is None or feature.kind not in ('component_create', LINKED_KIND):
        return None
    owned = {body for body, owner in owners.items() if owner == occurrence}
    if feature.kind == LINKED_KIND and _plain_link(graph, feature, record, records, owners) != owned:
        return None
    if not owned:
        return None
    counts = Counter(names)
    if any(not identity or counts[identity] != 1 for identity in owned):
        return None
    indices = tuple(index for index, identity in enumerate(names) if identity in owned)
    if hidden.intersection(indices):
        return None
    return ComponentAppearanceTarget(source, record.definition.identity, tuple(names[i] for i in indices), indices)


def _scene(graph):
    solid = graph.latest_solid if graph is not None else None
    if solid is None:
        return None
    names = tuple(graph.body_names.get(graph.latest_solid_id, ()))
    if not names or len(names) != len(solid.solids()):
        return None
    records, _, owners = component_occurrence_projection(graph)
    return names, records, owners


def visible_component_appearance(graph, occurrence, hidden=()):
    scene = _scene(graph)
    return _target(graph, occurrence, *scene, set(hidden)) if scene is not None else None


def visible_appearance_at_body(graph, index, hidden=()):
    if type(index) is not int:
        return None
    scene = _scene(graph)
    if scene is None:
        return None
    names, _, owners = scene
    if not 0 <= index < len(names):
        return None
    occurrence = owners.get(names[index])
    if occurrence is None:
        return None
    target = _target(graph, occurrence, *scene, set(hidden))
    if target is None or index not in target.indices:
        return None
    return occurrence, target
