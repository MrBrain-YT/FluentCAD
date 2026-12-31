"""Use the viewport deletion path for both badges and the ribbon list."""

from UI.model.sketch_constraint_feedback import constraint_title
from UI.model.scene_constraint_rules import SCENE_CONSTRAINTS


def remove_constraint(owner):
    manager = owner.action_manager
    indices = [index for kind, index in manager.history_selection_items if kind == 'constraint']
    if indices:
        return manager.delete_history_constraints(indices)

    # Keep the list available for hidden or unplaced annotations.
    manager._prepare_named_sketch()
    graph, sketch_id = manager.history_edit_graph, manager.history_edit_id
    items = graph.feature_step(sketch_id).parameters.get('constraints', [])
    russian = getattr(getattr(owner, 'shell_language', None), 'locale', None) == 'Russian'
    if not items:
        manager.status_callback('В эскизе нет ограничений.' if russian else 'The sketch has no constraints.')
        return False

    def label(index, item):
        kind = item['kind']
        title = constraint_title(kind, russian) if kind in SCENE_CONSTRAINTS else kind.replace('_', ' ').capitalize()
        refs = ', '.join('–'.join(map(str, ref)) if isinstance(ref, (list, tuple)) else str(ref)
                         for ref in item['entities'])
        return f'{index + 1}. {title}  ·  {refs}'

    choices = [label(i, item) for i, item in enumerate(items)]

    def preview(choice):
        if manager.history_edit_graph is graph and manager.history_edit_id == sketch_id and choice in choices:
            manager.preview_browser_sketch_annotation(choices.index(choice))

    try:
        choice, accepted = owner.panel_inputs.getItem(
            owner.window, 'Снять ограничение' if russian else 'Remove constraint',
            'Ограничение' if russian else 'Constraint', choices, 0, False, on_current=preview)
    finally:
        manager.preview_browser_sketch_annotation(None)
    if not accepted:
        return False
    if manager.history_edit_graph is not graph or manager.history_edit_id != sketch_id:
        manager.status_callback('Эскиз изменился. Выберите ограничение заново.' if russian else
                                'The sketch changed. Select the constraint again.')
        return False
    return manager.delete_history_constraints([choices.index(choice)])
