"""Install a single new modeled body and its component owner in one transaction."""
from UI.model.component_graph import active_component_creation, component_projection, new_component_parameters
from UI.model.feature_graph import Feature
from UI.model.sketch_pipe import PIPE_KIND


def install_new_pipe(graph, feature, *, occurrence=None, create_name=None):
    if feature.kind != PIPE_KIND:
        raise ValueError('Choose a new pipe body for component assignment.')
    return install_component_result(graph, feature, occurrence=occurrence, create_name=create_name)


def install_component_result(graph, feature, *, occurrence=None, create_name=None):
    label = feature.kind.replace('_', ' ').title()
    if (feature.kind not in (PIPE_KIND, 'loft', 'sweep', 'coil', 'boundary_fill') or feature.parameters.get('operation') != 'new_body'
            or feature.parameters.get('base_id') != graph.latest_solid_id):
        raise ValueError(f'The {label} component operation must create a new body from the current model.')
    if occurrence is not None and create_name is not None:
        raise ValueError('Choose New Body in the active component or New Component at Root.')
    if occurrence is None and create_name is None:
        return graph.inserting(len(graph.features), [feature])
    if feature.kind == 'boundary_fill':
        body_graph = graph.inserting(len(graph.features), [feature])
        if body_graph.body_names.get(feature.id, ()).count(f'body:{feature.id}') != 1:
            raise ValueError('Select connected boundary cells that create one body for component assignment.')
    if occurrence is not None:
        destination = active_component_creation(graph, occurrence)
        if destination is None:
            raise ValueError('The active component is no longer available.')
        component = None
        component_id = destination[0]
    else:
        if not isinstance(create_name, str):
            raise ValueError('Enter a printable component name of at most 80 characters.')
        name = create_name.strip()
        if len(name) > 80 or name and not name.isprintable():
            raise ValueError('Enter a printable component name of at most 80 characters.')
        if not name:
            records, _ = component_projection(graph)
            used = {record.definition.name.casefold() for record in records.values()}
            stem, number = f'{label} Component', 1
            name = stem
            while name.casefold() in used:
                number += 1
                name = f'{stem} {number}'
        component = Feature.create(name, 'component_create', new_component_parameters(name))
        component_id = component.id

    owner = Feature.create(f'Assign {label.lower()} body', 'component_assign', {
        'body_ids': [f'body:{feature.id}'], 'destination': component_id,
    }, feature.id)
    appended = [feature, component, owner] if component is not None else [feature, owner]
    result = graph.inserting(len(graph.features), appended)
    if owner.id not in result.results:
        raise ValueError(result.blocked.get(owner.id, f'The {label} body could not be assigned to the component.'))
    return result
