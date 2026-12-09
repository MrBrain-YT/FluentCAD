"""Build scene commands for the object beneath the pointer and the active tool."""
from PySide6 import QtWidgets

from UI.main.icons import tool_icon
from UI.model.transforms import body_index_for_face


def build_scene_context_menu(owner, position):
    manager = owner.action_manager
    menu = QtWidgets.QMenu(owner.plotter)
    radial = [None] * 8

    def add(text, callback, icon, direction=None):
        action = menu.addAction(tool_icon(icon), text)
        action.triggered.connect(lambda _checked=False: callback())
        if direction is not None:
            radial[direction] = action
        return action

    def command(key, text=None, direction=None):
        source = owner.sketch_actions.get(key) if manager.sketch_editing else None
        if source is None:
            source = owner.command_actions.get(key)
        if source is not None and source.isEnabled():
            add(text or source.text(), source.trigger, key, direction)

    if manager.interaction_locked:
        dialog = getattr(owner, 'active_operation_dialog', None)
        if dialog is not None:
            buttons = dialog.findChild(QtWidgets.QDialogButtonBox)
            hosted = getattr(owner.operation_panel, 'hosted_buttons', None)
            if buttons is None and hosted is not None and hosted[0] is dialog:
                buttons = hosted[2]
            ok = buttons.button(QtWidgets.QDialogButtonBox.Ok) if buttons is not None else None
            if ok is not None and ok.isEnabled():
                add('Confirm operation', dialog.accept, 'finish', 0)
            if getattr(dialog, 'picking_geometry', False) and hasattr(dialog, 'cancel_geometry_pick'):
                add('Finish picking', dialog.cancel_geometry_pick, 'finish', 0)
            add('Cancel operation', dialog.reject, 'delete_body', 2)
        return menu, radial
    if manager.sketch_modifier is not None or manager.sketch_editing and getattr(manager.active_tool, 'is_drawing', False):
        add('Confirm current input', owner.confirm_sketch_input, 'finish', 0)
        add('Cancel current tool', lambda: owner.cancel_selection(skip_marking=True), 'delete_body', 2)
        return menu, radial
    if manager.selecting_sketch_plane:
        add('Cancel plane selection', lambda: owner.cancel_selection(skip_marking=True), 'delete_body', 2)
        return menu, radial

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
                profiles, _ = manager._scene_actors()
                for actor, index in profiles.items():
                    if actor.GetVisibility() and manager._pick_actor([actor], tolerance=.006) is not None:
                        alternatives.append((f'Sketch profile {index + 1}', ('profile', index)))
                if manager.current_part is not None and 'face' in manager.scene_filters:
                    for index in manager.obscured_faces(x, y):
                        body = body_index_for_face(manager.current_part, index)
                        prefix = f'Body {body + 1} / ' if body is not None else ''
                        alternatives.append((f'{prefix}Face {index + 1}', ('face', index)))
                        edge = manager._edge_on_face(index) if 'edge' in manager.scene_filters else None
                        if edge is not None and all(ref != ('edge', edge) for _, ref in alternatives):
                            alternatives.append((f'{prefix}Edge {edge + 1}', ('edge', edge)))
    finally:
        interactor.SetEventPosition(*previous)

    if manager.sketch_editing:
        command('line', direction=1)
        command('dimension', direction=3)
        command('rectangle', direction=4)
        command('circle', direction=7)
        command('offset', direction=6)
        add('Finish Sketch', owner.finish_sketch_button.click, 'finish', 0)
        add('Look at sketch plane', lambda: manager.align_camera_to_normal(manager.active_normal), 'view_menu')
        if target is not None:
            menu.addSeparator()
            owner.add_sketch_context_items(menu)
        return menu, radial

    if (last := getattr(owner, 'last_ribbon_action', None)) is not None and last.isEnabled() and not owner.last_ribbon_sketch:
        add(f'Repeat {last.text()}', last.trigger, 'redo', 1)
    command('fit', direction=3)
    if empty_background and (navigation := getattr(owner, 'mouse_navigation', None)) is not None:
        def choose_orbit_center():
            owner.set_navigation_mode('orbit_center')
            navigation.choose_orbit_center()
        add('Set Orbit Center', choose_orbit_center, 'view_menu')
        if navigation.orbit_center is not None:
            add('Reset Orbit Center', navigation.set_orbit_center, 'view_menu')
    command('sketch', text='Create Sketch', direction=0)
    add('Undo', manager.undo_solid, 'undo', 2)
    add('Redo', manager.redo_solid, 'redo', 5)
    menu.addSeparator()
    if len(alternatives) > 1:
        other = menu.addMenu('Select Other')
        for label, selection in alternatives:
            action = other.addAction(label, lambda _checked=False, ref=selection: manager.select_scene_target(ref))
            action.hovered.connect(lambda ref=selection: manager.preview_scene_target(ref))
        other.aboutToHide.connect(manager.clear_scene_hover)
    commands = owner.scene_context_commands
    kind = target[0] if target is not None else None
    if kind == 'edge' and manager.selected_edge_indices:
        add('Fillet selected edges', commands['fillet_selected'], 'fillet', 0)
        add('Chamfer selected edges', commands['chamfer_selected'], 'chamfer')
        command('inspect_edges')
    elif kind == 'face' and manager.selected_face_id >= 0:
        add('Extrude selected face', commands['extrude'], 'extrude', 0)
        command('press_pull')
        command('split_face')
        command('inspect')
        add('Look at face', owner.look_at_selection, 'view_menu')
        if manager.current_part.faces()[manager.selected_face_id].geom_type.name == 'PLANE':
            add('Create Sketch on Face', owner.start_sketch_on_selected_face, 'sketch')
            add('Hole', commands['hole'], 'hole')
        add('Shell', commands['shell'], 'shell')
        add('Fillet face edges', commands['fillet_faces'], 'fillet')
        add('Chamfer face edges', commands['chamfer_faces'], 'chamfer')
    elif kind == 'profile':
        for key in ('extrude', 'revolve', 'sweep', 'loft', 'inspect'):
            command(key, direction=0 if key == 'extrude' else None)
    keys = manager.project_selection.keys() if kind is not None else set()
    body_keys = {key for key in keys if key[0] == 'body'}
    if len(body_keys) == 1:
        body, = body_keys
        add('Select body', lambda: owner.select_project_objects([body]), 'box')
        add('Zoom to body', lambda: owner.zoom_to_project_body(body[1]), 'view_menu')
        add('Find in Timeline', lambda: owner.find_body_feature(body[1]), 'timeline_first')
        add('Rename body', lambda: owner.run_browser_object_command('rename', body), 'box')
        add('Delete body…', lambda: owner.run_browser_object_command('delete', body), 'delete_body')
        command('inspect_body')
    if body_keys:
        add('Isolate selected bodies', lambda: owner.isolate_objects(body_keys), 'view_options')
        if len(body_keys) == 1:
            add('Move / Copy', commands['move'], 'move')
    sketch_keys = {key for key in keys if key[0] in ('sketch', 'legacy_sketch')}
    if len(sketch_keys) == 1:
        sketch, = sketch_keys
        add('Edit Sketch', lambda: owner.run_browser_object_command('edit_sketch', sketch), 'sketch')
    if keys:
        add('Hide selected objects', lambda: owner.set_objects_visible(keys, False), 'view_options', 4)
        add('Clear selection', manager.clear_scene_selection, 'inspect', 7)
    if getattr(owner, 'isolated_visibility', None) is not None:
        add('Restore visibility', owner.end_isolation, 'view_options')
    add('Show all bodies and sketches', owner.show_all_geometry, 'view_options')
    return menu, radial
