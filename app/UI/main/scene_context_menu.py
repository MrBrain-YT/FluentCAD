"""Build scene commands for the object beneath the pointer and the active tool."""
from PySide6 import QtGui, QtWidgets

from UI.main.icons import tool_icon
from UI.main.marking_menu import (
    EAST, NORTH, NORTH_EAST, NORTH_WEST, SOUTH, SOUTH_EAST, SOUTH_WEST, WEST,
    MarkingCommands,
)
from UI.model.transforms import body_index_for_face


def scene_alternatives(manager, x, y, *, hit=None):
    """Collect overlapping targets without replacing the current selection."""
    if manager.scene_priority == 'component':
        selection = manager.project_selection
        labels = selection.component_index()[2]
        components = dict.fromkeys(selection.component_at_face(index) for index in manager.obscured_faces(x, y))
        return [(labels[identity], ('component', identity)) for identity in components if identity in labels]
    if hit is None and manager._pick_scene_target() is None:
        return []
    profiles, _ = manager._scene_actors()
    alternatives = [(f'Sketch profile {index + 1}', ('profile', index))
                    for actor, index in profiles.items()
                    if actor.GetVisibility() and manager._pick_actor([actor], tolerance=.006) is not None]
    filters = manager.scene_filters
    priority = manager.scene_priority
    whole_bodies = priority == 'body' or 'body' in filters and 'face' not in filters
    faces = 'face' in filters and priority in ('auto', 'face')
    edges = 'edge' in filters and priority in ('auto', 'edge') and not whole_bodies
    if manager.current_part is not None and (whole_bodies or faces or edges):
        seen_bodies, seen_edges = set(), set()
        for index in manager.obscured_faces(x, y):
            body = body_index_for_face(manager.current_part, index)
            prefix = f'Body {body + 1} / ' if body is not None else ''
            if whole_bodies:
                if body is not None and body not in seen_bodies:
                    alternatives.append((f'Body {body + 1}', ('body', index)))
                    seen_bodies.add(body)
                continue
            if faces:
                alternatives.append((f'{prefix}Face {index + 1}', ('face', index)))
            edge = manager._edge_on_face(index) if edges else None
            if edge is not None and edge not in seen_edges:
                alternatives.append((f'{prefix}Edge {edge + 1}', ('edge', edge)))
                seen_edges.add(edge)
    return alternatives


def populate_select_other(menu, manager, alternatives):
    for label, selection in alternatives:
        action = menu.addAction(label)
        action.triggered.connect(lambda _checked=False, ref=selection: manager.select_scene_target(ref))
        action.hovered.connect(lambda ref=selection: manager.preview_scene_target(ref, through=True))
    menu.aboutToHide.connect(manager.clear_scene_hover)


def show_select_other(owner, position):
    manager = owner.action_manager
    x, y = owner.scene_selection._display_point(position)
    interactor = owner.plotter.iren.interactor
    previous = interactor.GetEventPosition()
    try:
        interactor.SetEventPosition(round(x), round(y))
        alternatives = scene_alternatives(manager, x, y)
    finally:
        interactor.SetEventPosition(*previous)
    if len(alternatives) < 2:
        return False

    title = owner.shell_language.text('Select Other')
    menu = QtWidgets.QMenu(title, owner.plotter)
    menu.setObjectName('selectOtherMenu')
    menu.setAccessibleName(title)
    populate_select_other(menu, manager, alternatives)
    menu.aboutToHide.connect(menu.deleteLater)
    menu.popup(owner.plotter.mapToGlobal(position))
    return True


def build_scene_context_menu(owner, position):
    manager = owner.action_manager
    menu = QtWidgets.QMenu(owner.plotter)
    primary = [None] * 8
    sketch = [None] * 8 if sketch_level_available(owner) else None
    commands_model = MarkingCommands(menu, primary, sketch)
    translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda value: value)

    def add(text, callback, icon, *, wheel=None, enabled=True):
        if wheel is None:
            action = menu.addAction(tool_icon(icon), translate(text))
        else:
            actions, slot = wheel
            action = QtGui.QAction(tool_icon(icon), translate(text), menu)
            actions[slot] = action
        action.setEnabled(enabled)
        if callback is not None:
            action.triggered.connect(lambda _checked=False: callback())
        return action

    def command(key, text=None, *, wheel=None):
        source = owner.sketch_actions.get(key) if manager.sketch_editing else None
        if source is None:
            source = owner.command_actions.get(key)
        if source is not None:
            available = source.isEnabled() and not owner.command_unavailable(key, source)
            if available or wheel is not None:
                add(text or source.text(), source.trigger, key, wheel=wheel, enabled=available)

    if manager.interaction_locked:
        dialog = getattr(owner, 'active_operation_dialog', None)
        if dialog is not None:
            buttons = dialog.findChild(QtWidgets.QDialogButtonBox)
            hosted = getattr(owner.operation_panel, 'hosted_buttons', None)
            if buttons is None and hosted is not None and hosted[0] is dialog:
                buttons = hosted[2]
            ok = buttons.button(QtWidgets.QDialogButtonBox.Ok) if buttons is not None else None
            picking = getattr(dialog, 'picking_geometry', False) and hasattr(dialog, 'cancel_geometry_pick')
            if picking:
                add('Finish picking', dialog.cancel_geometry_pick, 'finish', wheel=(primary, EAST))
            elif ok is not None:
                add('OK', ok.click, 'finish', wheel=(primary, EAST), enabled=ok.isEnabled())
            add('Cancel', dialog.reject, 'delete_body', wheel=(primary, WEST))
        return commands_model
    if manager.sketch_modifier is not None or manager.sketch_editing and getattr(manager.active_tool, 'is_drawing', False):
        add('OK', owner.confirm_sketch_input, 'finish', wheel=(primary, EAST))
        add('Cancel', lambda: owner.cancel_selection(skip_marking=True), 'delete_body', wheel=(primary, WEST))
        return commands_model
    if manager.selecting_sketch_plane:
        add('Cancel', lambda: owner.cancel_selection(skip_marking=True), 'delete_body', wheel=(primary, WEST))
        return commands_model

    x, y = owner.scene_selection._display_point(position)
    interactor = owner.plotter.iren.interactor
    previous = interactor.GetEventPosition()
    interactor.SetEventPosition(round(x), round(y))
    alternatives = []
    empty_background = False
    try:
        if manager.sketch_editing:
            target = manager.select_context_sketch_geometry()
        else:
            target = manager._pick_scene_target()
            empty_background = target is None and manager.current_part is not None and manager._get_face_under_mouse()[0] < 0
            if target is not None and not manager.scene_target_selected(target):
                manager.select_scene_target(target)
            if target is not None:
                alternatives = scene_alternatives(manager, x, y, hit=target)
    finally:
        interactor.SetEventPosition(*previous)

    last = owner.repeatable_command()
    repeat_text = f'{translate("Repeat")} {last.text()}' if last is not None else 'Repeat Last Command'
    add(repeat_text, owner.repeat_last_command, 'redo', wheel=(primary, NORTH), enabled=last is not None)

    if manager.sketch_editing:
        for key, slot in (('rectangle', NORTH_EAST), ('fit_spline', EAST), ('project', SOUTH_EAST),
                          ('line', SOUTH), ('offset', SOUTH_WEST), ('dimension', WEST),
                          ('circle_center_diameter', NORTH_WEST)):
            command(key, wheel=(sketch, slot))
        add('Finish Sketch', owner.finish_sketch_button.click, 'finish', wheel=(sketch, NORTH))
        add('Finish Sketch', owner.finish_sketch_button.click, 'finish')
        add('Look at sketch plane', lambda: manager.align_camera_to_normal(manager.active_normal), 'view_menu')
        if target is not None or owner.sketch_clipboard_payload() is not None:
            menu.addSeparator()
            if target is not None:
                if any(kind in ('entity', 'point') for kind, _ in manager.history_selection_items):
                    add('Copy sketch geometry', owner.copy_sketch_geometry, 'copy')
                owner.add_sketch_context_items(menu)
            if owner.sketch_clipboard_payload() is not None:
                add('Paste sketch geometry here', lambda: owner.paste_sketch_geometry(cursor=(x, y)), 'paste')
        _navigation(owner, add, menu)
        return commands_model

    command('press_pull', wheel=(primary, NORTH_EAST))
    command('hole', wheel=(primary, SOUTH_EAST))
    command('sketch', text='Create Sketch', wheel=(primary, SOUTH))
    command('move', text='Move / Copy', wheel=(primary, SOUTH_WEST))
    add('Undo', manager.undo_solid, 'undo', wheel=(primary, WEST),
        enabled=bool(manager.graph_undo or manager.undo_stack))
    add('Redo', manager.redo_solid, 'redo', wheel=(primary, EAST),
        enabled=bool(manager.graph_redo or manager.redo_stack))
    if empty_background and (navigation := getattr(owner, 'mouse_navigation', None)) is not None:
        add('Set Orbit Center', lambda: owner.set_navigation_mode('orbit_center'), 'view_menu')
        if navigation.orbit_center is not None:
            add('Reset Orbit Center', navigation.set_orbit_center, 'view_menu')
    if len(alternatives) > 1:
        other = menu.addMenu(translate('Select Other'))
        populate_select_other(other, manager, alternatives)
    has_appearance_browser = getattr(owner, 'model_browser', None) is not None

    def add_appearance_removal(keys):
        if has_appearance_browser and (review_removal := getattr(owner, 'review_appearance_removal', None)):
            if remove_override := review_removal(keys):
                add('Remove Appearance Override…', remove_override, 'appearance')

    commands = owner.scene_context_commands
    kind = target[0] if target is not None else None
    if kind == 'edge' and manager.selected_edge_indices:
        add('Fillet selected edges', commands['fillet_selected'], 'fillet')
        add('Chamfer selected edges', commands['chamfer_selected'], 'chamfer')
        command('inspect_edges')
    elif kind == 'face' and manager.selected_face_id >= 0:
        add('Extrude selected face', commands['extrude'], 'extrude')
        command('press_pull')
        command('split_face')
        command('inspect')
        add('Look at face', owner.look_at_selection, 'view_menu')
        faces = frozenset(manager.selected_face_ids) or frozenset({manager.selected_face_id})
        add('Face Appearance…', lambda: owner.open_appearance({('face', index) for index in faces}), 'appearance')
        add_appearance_removal({('face', index) for index in faces})
        if has_appearance_browser and (review_texture := getattr(owner, 'review_texture_map_controls', None)):
            if edit_texture := review_texture(faces):
                add('Texture Map Controls…', edit_texture, 'appearance')
        if manager.current_part.faces()[manager.selected_face_id].geom_type.name == 'PLANE':
            add('Create Sketch on Face', owner.open_sketch_command, 'sketch')
            add('Hole', commands['hole'], 'hole')
        add('Shell', commands['shell'], 'shell')
        add('Fillet face edges', commands['fillet_faces'], 'fillet')
        add('Chamfer face edges', commands['chamfer_faces'], 'chamfer')
    elif kind == 'profile':
        for key in ('extrude', 'revolve', 'sweep', 'loft', 'inspect'):
            command(key)
    if len(manager.selected_face_ids) == 1 and manager.selected_edge_indices:
        command('seed_boundary')
    if kind == 'component':
        add('Component Properties', lambda: owner.show_component_properties(target[1]), 'inspect_body')
        add_appearance_removal({target})
        add('Remove', lambda: owner.run_browser_command('remove_component:' + target[1]), 'delete_body',
            enabled=manager.active_component_occurrence is None)
        from UI.main.delete_objects import delete_object_reason
        add('Delete…', lambda: owner.run_browser_command('delete_component_history:' + target[1]), 'delete_body',
            enabled=not delete_object_reason(manager, occurrence=target[1]))
    keys = manager.project_selection.keys() if kind is not None else set()
    body_keys = {key for key in keys if key[0] == 'body'}
    if len(body_keys) == 1:
        body, = body_keys
        add('Select body', lambda: owner.select_project_objects([body]), 'box')
        add('Zoom to body', lambda: owner.zoom_to_project_body(body[1]), 'view_menu')
        add('Find in Timeline', lambda: owner.find_body_feature(body[1]), 'timeline_first')
        add('Rename body', lambda: owner.run_browser_object_command('rename', body), 'box')
        command('inspect_body')
    if body_keys and manager.parametric_graph is not None:
        from UI.main.remove_objects import can_remove_indices, remove_from_model
        indices = tuple(sorted(index for _, index in body_keys))
        available = can_remove_indices(manager, indices)
        remove = lambda: remove_from_model(owner, indices=indices)
        add('Remove', remove, 'delete_body', enabled=available)
        add('Remove', remove, 'delete_body', wheel=(primary, NORTH_WEST), enabled=available)
        from UI.main.delete_objects import delete_object, delete_object_reason
        add('Delete…', lambda: delete_object(owner, indices=indices), 'delete_body',
            enabled=not delete_object_reason(manager, indices=indices))
    elif len(body_keys) == 1:
        delete = lambda: owner.run_browser_object_command('delete', body)
        add('Delete body…', delete, 'delete_body')
        add('Delete', delete, 'delete_body', wheel=(primary, NORTH_WEST))
    else:
        add('Delete', None, 'delete_body', wheel=(primary, NORTH_WEST), enabled=False)
    if body_keys:
        add('Appearance…', lambda: owner.open_appearance(body_keys), 'appearance')
        if kind == 'body':
            add_appearance_removal(body_keys)
        add('Isolate selected bodies', lambda: owner.isolate_objects(body_keys), 'view_options')
        if len(body_keys) == 1:
            add('Move / Copy', commands['move'], 'move')
    sketch_keys = {key for key in keys if key[0] in ('sketch', 'legacy_sketch')}
    if len(sketch_keys) == 1:
        sketch, = sketch_keys
        add('Edit Sketch', lambda: owner.run_browser_object_command('edit_sketch', sketch), 'sketch')
    if keys:
        add('Hide selected objects', lambda: owner.set_objects_visible(keys, False), 'view_options')
        add('Clear selection', manager.clear_scene_selection, 'inspect')
    if getattr(owner, 'isolated_visibility', None) is not None:
        add('Restore visibility', owner.end_isolation, 'view_options')
    add('Show all bodies and sketches', owner.show_all_geometry, 'view_options')
    _navigation(owner, add, menu)
    return commands_model


def sketch_level_available(owner):
    manager = owner.action_manager
    return (manager.sketch_editing and not manager.interaction_locked and not manager.selecting_sketch_plane
            and manager.sketch_modifier is None and not getattr(manager.active_tool, 'is_drawing', False))


def _navigation(owner, add, menu):
    if not menu.isEmpty():
        menu.addSeparator()
    for mode, text, icon in (('pan', 'Pan', 'nav_pan'), ('zoom', 'Zoom', 'nav_zoom'),
                             ('orbit', 'Orbit', 'nav_orbit')):
        if mode != 'orbit' or not owner.action_manager.sketch_editing:
            add(text, lambda m=mode: owner.set_navigation_mode(m), icon)
    add('Fit', owner.command_actions['fit'].trigger, 'fit')
    add('Shortcuts…', owner.show_command_search, 'inspect')
