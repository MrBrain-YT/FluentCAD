"""Review and confirm a root-object Delete without conflating it with Remove."""

from UI.main.remove_objects import selected_root_bodies
from UI.model.delete_objects import review_object_deletion


def delete_object_reason(manager, *, indices=(), occurrence=None):
    if manager.active_component_occurrence is not None:
        return 'Activate Root before deleting original operations.'
    try:
        review_object_deletion(manager.parametric_graph, indices=indices, occurrence=occurrence)
    except ValueError as exc:
        return str(exc)
    return ''


def delete_object(owner, *, key=None, indices=(), occurrence=None):
    manager = owner.action_manager
    graph, part = manager.parametric_graph, manager.current_part
    if graph is None or not owner._direct_model_allowed():
        return False
    if manager.active_component_occurrence is not None:
        owner.report_status('Activate Root before deleting original operations.')
        return False
    translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda value: value)
    document = getattr(getattr(owner, 'documents', None), 'current', None)
    browser = owner.model_browser
    try:
        if key is not None:
            indices = selected_root_bodies(browser, key)
        indices = tuple(indices)
        plan = review_object_deletion(graph, indices=indices, occurrence=occurrence)
        current_data = graph.to_data()
        candidate = plan.build()
        if occurrence is not None:
            row = browser.object_rows.get(('component', occurrence))
            name = row.text(0) if row is not None else translate('Selected component')
        elif len(indices) == 1 and (row := browser.object_rows.get(('body', indices[0]))) is not None:
            name = row.text(0)
        else:
            name = translate('Selected bodies')
        if not owner.confirm_browser_deletion(
            name, [step.name for step in plan.steps],
            translate('These original steps will be deleted. No Remove step will be added.'),
        ):
            return False
        if (owner.action_manager is not manager or manager.parametric_graph is not graph
                or getattr(getattr(owner, 'documents', None), 'current', None) is not document
                or manager.current_part is not part or graph.to_data() != current_data or manager.active_component_occurrence is not None
                or not owner._direct_model_allowed()):
            raise ValueError('The model changed. Review Delete again.')
        manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
    except (ValueError, RuntimeError) as exc:
        owner.report_status(translate(str(exc)))
        return False
    return True
