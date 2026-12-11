"""Commands that create flat-aligned components and transfer B-rep ownership."""

from PySide6 import QtWidgets

from UI.model.component_graph import component_projection, new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph


def open_new_component(owner):
    if not owner._direct_model_allowed():
        owner.report_status('Finish the active operation before creating a component.')
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    if graph is None and manager.current_part is not None:
        owner.report_status('Convert this solid to a parametric model before creating components.')
        return False
    baseline = graph if graph is not None else FeatureGraph()
    creations, _ = component_projection(baseline)
    requested, accepted = owner.panel_inputs.getText(owner.window, 'New Component', 'Component name',
                                                     text=f'Component {len(creations) + 1}')
    if not accepted:
        return False
    try:
        name = requested.strip()
        feature = Feature.create(f'New Component: {name}', 'component_create', new_component_parameters(name))
        candidate = baseline.inserting(len(baseline.features), (feature,))
        manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
        if graph is None:
            manager.graph_undo.append(baseline.to_data())
        owner.report_status(f'Created component {name}.')
    except (ValueError, RuntimeError) as exc:
        QtWidgets.QMessageBox.warning(owner.window, 'New Component', str(exc))
        return False
    return True


def move_bodies_to_component(owner, key=None):
    if not owner._direct_model_allowed():
        owner.report_status('Finish the active operation before transferring body ownership.')
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    if graph is None or manager.current_part is None or manager.current_part is not graph.latest_solid:
        owner.report_status('Select a parametric solid body first.')
        return False
    creations, owners = component_projection(graph)
    if not creations:
        owner.report_status('Create a component first.')
        return False
    selected = set(owner.model_browser.selected_object_keys())
    if key is not None and key not in selected:
        selected = {key}
    indices = sorted(index for kind, index in selected if kind == 'body')
    source = graph.latest_solid_id
    names = graph.body_names.get(source, ())
    if not indices or any(type(index) is not int or not 0 <= index < len(names)
                          or names[index] is None or names.count(names[index]) != 1 for index in indices):
        owner.report_status('Select bodies with unique parametric identities. Ambiguous bodies cannot be transferred.')
        return False
    body_ids = [names[index] for index in indices]
    destinations = [('Root (unassigned bodies)', None, None)]
    destinations += [(f'{i}. {creation.definition.name}', feature_id, creation.definition.identity)
                     for i, (feature_id, creation) in enumerate(creations.items(), 1)]
    labels = [label for label, _, _ in destinations]
    label, accepted = owner.panel_inputs.getItem(owner.window, 'Move to Component',
        f'Ownership of {len(body_ids)} selected body/bodies (geometry stays in place)', labels, 0, False)
    if not accepted or graph is not manager.parametric_graph:
        return False
    _, dest, owner_id = destinations[labels.index(label)]
    if all(owners.get(identity) == owner_id for identity in body_ids):
        return False
    feature = Feature.create('Move to Component', 'component_assign',
                             {'body_ids': body_ids, 'destination': dest}, source)
    try:
        candidate = graph.inserting(len(graph.features), (feature,))
        if feature.id not in candidate.results:
            raise ValueError(candidate.blocked.get(feature.id, 'Component assignment is unavailable.'))
        manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
        owner.report_status(f'Moved {len(body_ids)} body/bodies to {label}. Geometry stays in place.')
    except (ValueError, RuntimeError) as exc:
        QtWidgets.QMessageBox.warning(owner.window, 'Move to Component', str(exc))
        return False
    return True
