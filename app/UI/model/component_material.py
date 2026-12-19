"""Resolve an independent component's own bodies for physical material assignment."""

from dataclasses import dataclass

from UI.model.component_graph import component_occurrence_projection


@dataclass(frozen=True)
class ComponentMaterialTarget:
    body_ids: tuple[str, ...]
    indices: tuple[int, ...]


def component_material_target(graph, occurrence):
    if graph is None or graph.latest_solid is None:
        raise ValueError('Select a component with solid bodies.')
    creations, _, owners = component_occurrence_projection(graph)
    matches = [(source, item) for source, item in creations.items()
               if item.occurrence.identity == occurrence]
    if len(matches) != 1:
        raise ValueError('Choose an active component.')
    source, item = matches[0]
    definition = item.definition.identity
    if (graph.feature_step(source).kind != 'component_create'
            or sum(record.definition.identity == definition for record in creations.values()) != 1):
        raise ValueError('Only independent native components can receive a physical material as a group.')
    names = tuple(graph.body_names.get(graph.latest_solid_id, ()))
    indices = tuple(index for index, identity in enumerate(names) if owners.get(identity) == occurrence)
    if not indices:
        raise ValueError('Select a component with solid bodies.')
    if any(not names[index] or names.count(names[index]) != 1 for index in indices):
        raise ValueError('Physical Material requires parametric bodies with unique identities.')
    return ComponentMaterialTarget(tuple(names[index] for index in indices), indices)
