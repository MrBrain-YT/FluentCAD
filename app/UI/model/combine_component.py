"""Install a Combine and move its reviewed result to a new component atomically."""
from UI.model.body_visibility import resolve_solid_body_reference
from UI.model.component_graph import component_projection, new_component_parameters
from UI.model.feature_graph import Feature


def install_combined_component(graph, parameters, create_name=''):
    source_id = graph.latest_solid_id
    source = graph.latest_solid
    if source_id is None:
        raise ValueError('Combine requires a parametric target solid.')
    names = graph.body_names[source_id]
    index = resolve_solid_body_reference(parameters['target'], source.solids(), names)
    identity = names[index]
    if not identity or names.count(identity) != 1:
        raise ValueError('New Component requires a target body with a unique persistent identity.')
    name = create_name.strip() if isinstance(create_name, str) else None
    if name is None or len(name) > 80 or name and not name.isprintable():
        raise ValueError('Enter a printable component name of at most 80 characters.')
    if not name:
        current, _ = component_projection(graph)
        used = {record.definition.name.casefold() for record in current.values()}
        stem, seq = 'Combine Component', 1
        name = stem
        while name.casefold() in used:
            seq += 1
            name = f'{stem} {seq}'
    combine = Feature.create('Combine', 'combine', parameters, source_id)
    combined = graph.inserting(len(graph.features), [combine])
    if combined.body_names.get(combine.id, ()).count(identity) != 1:
        raise ValueError('Combine must leave one identifiable result body for the new component.')
    component = Feature.create(name, 'component_create', new_component_parameters(name))
    assignment = Feature.create('Assign combined body', 'component_assign', {
        'body_ids': [identity], 'destination': component.id,
    }, combine.id)
    output = combined.inserting(len(combined.features), [component, assignment])
    if assignment.id not in output.results:
        raise ValueError(output.blocked.get(assignment.id, 'The Combine result could not be assigned.'))
    return output, combine
