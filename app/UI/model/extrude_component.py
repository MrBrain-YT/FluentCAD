"""One CAD-history transaction for new geometry and its component owner."""
from dataclasses import replace
from UI.model.component_graph import active_component_creation, component_projection, new_component_parameters
from UI.model.feature_graph import Feature


def extrude_new_component(graph, extrusion, requested_name=None):
    if requested_name is not None and (not isinstance(requested_name, str)
                                       or requested_name.strip() and (len(requested_name.strip()) > 80
                                                                      or not requested_name.strip().isprintable())):
        raise ValueError('Enter a printable component name of at most 80 characters.')
    candidate, new_bodies = _build_extrusion_and_bodies(graph, extrusion)
    if requested_name is not None:
        name = requested_name.strip()
    else:
        name = ''
    if not name:
        current, _ = component_projection(graph)
        used = {entry.definition.name.casefold() for entry in current.values()}
        label, number = 'Extruded Component', 1
        name = label
        while name.casefold() in used:
            number += 1
            name = f'{label} {number}'
    component = Feature.create(name, 'component_create', new_component_parameters(name))
    ownership = _assignment(extrusion, new_bodies, component.id)
    result = candidate.inserting(len(candidate.features), [component, ownership])
    if ownership.id not in result.results:
        raise ValueError('The new bodies could not be assigned to their component.')
    return result, component



def extrude_into_active_component(graph, extrusion, occurrence):
    destination = active_component_creation(graph, occurrence)
    if destination is None:
        raise ValueError('The active component is no longer available.')
    from UI.model.component_extrude_scope import COMPONENT_EXTRUDE_TARGET,validate_component_extrude_target
    if extrusion.parameters.get('operation') in ('join','cut','intersect'):
        record=validate_component_extrude_target(extrusion.parameters.get(COMPONENT_EXTRUDE_TARGET))
        if (record['component']!=destination[0] or record['occurrence']!=occurrence
                or extrusion.parameters.get('base_id')!=graph.latest_solid_id):
            raise ValueError('The active component Extrude context changed.')
        candidate=graph.inserting(len(graph.features),[extrusion])
        if extrusion.id not in candidate.results:
            raise ValueError('The component Extrude operation did not rebuild.')
        return candidate
    profiles = extrusion.parameters.get('profiles')
    if isinstance(profiles, list) and len(profiles) > 1:
        from UI.model.component_multi_profile_extrude import OWNED_EXTRUDE_PROFILES, owned_extrude_profile_keys

        keys = owned_extrude_profile_keys(extrusion.parameters)
        extrusion = replace(extrusion, parameters={**extrusion.parameters, OWNED_EXTRUDE_PROFILES: {
            'component': destination[0], 'occurrence': occurrence, 'keys': keys,
        }})
    candidate, new_bodies = _build_extrusion_and_bodies(graph, extrusion)
    ownership = _assignment(extrusion, new_bodies, destination[0])
    result = candidate.inserting(len(candidate.features), [ownership])
    if ownership.id not in result.results:
        raise ValueError('The new bodies could not be assigned to their component.')
    return result


def _assignment(extrusion, bodies, destination):
    return Feature.create('Assign extruded bodies', 'component_assign',
                          {'body_ids': bodies, 'destination': destination}, extrusion.id)


def _build_extrusion_and_bodies(graph, extrusion):
    if extrusion.kind != 'extrude' or extrusion.parameters.get('operation') != 'new_body':
        raise ValueError('Component extrusion must create new independent bodies.')
    before = len(graph.features)
    base_id = extrusion.parameters.get('base_id')
    if base_id != graph.latest_solid_id:
        raise ValueError('The active solid set changed. Open Extrude again.')
    stock_names = tuple(graph.body_names.get(base_id, ()))
    stock = graph.results.get(base_id)
    candidate = graph.inserting(before, [extrusion])
    names = tuple(candidate.body_names.get(extrusion.id, ()))
    result = candidate.results.get(extrusion.id)
    if (result is None or len(names) != len(result.solids()) or len(set(names)) != len(names)
            or not set(stock_names).issubset(names)):
        raise ValueError('The new and existing extrusion bodies could not be separated reliably.')
    new_bodies = [name for name in names if name not in stock_names]
    if not new_bodies:
        raise ValueError('The extrusion did not create an independent body.')
    if stock is not None:
        previous = dict(zip(stock_names, stock.solids(), strict=True))
        current = dict(zip(names, result.solids(), strict=True))
        if any(not body.wrapped.IsSame(current[identity].wrapped) for identity, body in previous.items()):
            raise ValueError('Existing stock changed while assigning extruded bodies.')
    return candidate, new_bodies
