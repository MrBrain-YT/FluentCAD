"""Docked creation and Timeline editing for a two-bend corner relief."""
from dataclasses import replace

from PySide6 import QtCore, QtWidgets

from UI.main.external_component_commands import _document_context
from UI.main.move_display_preview import MoveDisplayPreview
from UI.main.panel_inputs import PanelInputs,run_viewport_tool
from UI.main.sheet_corner_scene_pick import SheetCornerScenePick
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.document_units import LENGTH_UNITS, length_expression
from UI.model.feature_graph import Feature, RebuildError
from UI.model.sheet_corner_relief import (
    CORNER_BEND_SETTINGS, CORNER_RELIEF_CORNERS, CORNER_RELIEF_PROFILE, CORNER_Y_LENGTH, CORNER_Y_SETBACK,
    SHEET_CORNER_RELIEF_KIND, corner_relief_parameters,
)
from UI.model.sheet_edge_flange import has_base_cutouts


def open_sheet_corner_relief(owner, *, edit_id=None):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    pin = _document_context(owner)
    graph = pin[1]
    if graph is None or manager.active_component_occurrence is not None:
        owner.report_status(tr('Corner Relief needs the active flat Base Flange.'))
        return False
    editing = graph.feature_step(edit_id) if edit_id is not None else None
    if edit_id is not None and (editing is None or editing.kind != SHEET_CORNER_RELIEF_KIND or editing.suppressed):
        return False
    if editing is not None:
        from UI.model.sheet_perimeter_relief import PERIMETER_RELIEF
        if PERIMETER_RELIEF in editing.parameters:
            from UI.main.sheet_perimeter_relief_dialog import open_sheet_perimeter_relief
            return open_sheet_perimeter_relief(owner, edit_id=edit_id)
    prefix = graph.before(editing.id) if editing else graph
    base = prefix.feature_step(prefix.latest_solid_id)
    if base is None or base.kind != 'sheet_base_flange' or editing is not None and editing.input_id != base.id:
        owner.report_status(tr('Corner Relief needs the active flat Base Flange.'))
        return False
    original = graph.to_data()
    args = editing.parameters if editing else {}
    unit = manager.document_units
    scale = LENGTH_UNITS[unit]
    target_id = prefix.body_names[base.id][-1]
    dialog = QtWidgets.QDialog(owner.window)
    dialog.setObjectName('sheetCornerRelief')
    dialog.setProperty('anchorUnderCube', True)
    dialog.setWindowTitle(tr('Corner Relief'))
    layout = QtWidgets.QFormLayout(dialog)
    instructions = QtWidgets.QLabel(tr('Choose a corner cutout and two returns on a flat rectangular sheet. Use Flat Pattern for the cutting outline and both bend guides.'))
    instructions.setWordWrap(True)
    layout.addRow(instructions)
    corner = QtWidgets.QComboBox()
    corner.setObjectName('sheetCornerReliefCorner')
    for key in CORNER_RELIEF_CORNERS:
        corner.addItem(key.replace('/', ' / '), key)
    corner.setCurrentIndex(corner.findData(args.get('corner', 'x-max/y-max')))
    picker_button=QtWidgets.QPushButton(tr('Pick two outside edges'))
    picker_button.setObjectName('sheetCornerPickEdges')
    picker_button.setCheckable(True)
    hosted=getattr(owner,'panel_inputs',None)
    view=manager.plotter
    main_actor=view.actors.get('main_part') if view is not None else None
    can_pick=(editing is None and isinstance(hosted,PanelInputs) and isinstance(view,QtWidgets.QWidget)
              and main_actor is not None and main_actor.GetVisibility()
              and getattr(manager,'operation_scene_click',None) is None)
    if can_pick:
        corner_row=QtWidgets.QHBoxLayout()
        corner_row.addWidget(corner,1)
        corner_row.addWidget(picker_button)
        layout.addRow(tr('Corner in sketch coordinates'),corner_row)
    else:
        picker_button.setParent(dialog)
        picker_button.hide()
        layout.addRow(tr('Corner in sketch coordinates'),corner)

    direction = QtWidgets.QComboBox()
    direction.setObjectName('sheetCornerReliefDirection')
    for key in ('positive', 'negative'):
        direction.addItem(tr(key.title()), key)
    direction.setCurrentIndex(direction.findData(args.get('direction', 'positive')))
    layout.addRow(tr('Bend direction'), direction)
    shape = QtWidgets.QComboBox()
    shape.setObjectName('sheetCornerReliefProfile')
    shape.addItem(tr('Square cutout'), None)
    shape.addItem(tr('Round cutout'), 'round')
    shape.addItem(tr('Triangular cutout'), 'triangle')
    shape.setCurrentIndex(max(0, shape.findData(args.get(CORNER_RELIEF_PROFILE))))
    layout.addRow(tr('Cutout shape'), shape)
    def display_value(value, factor):
        try:
            return f'{float(value) / factor:.12g}'
        except (ValueError, TypeError):
            return str(value)

    fields = {}
    for key, label, default in (
            ('radius', 'Inside bend radius', base.parameters['rule'].get('bend_radius', 1.)),
            ('length', 'Flange leg length at X edge', 8.),
            (CORNER_Y_LENGTH, 'Flange leg length at Y edge', args.get('length', 8.)),
            ('setback', 'Square cutout size', 2.),
            (CORNER_Y_SETBACK, 'Cutout size along Y', args.get('setback', 2.))):
        raw = args.get(key, default)
        shown = display_value(raw, scale)
        edit = QtWidgets.QLineEdit(shown)
        edit.setObjectName('sheetCornerRelief' + key.title())
        edit.setMaxLength(256)
        layout.addRow(f'{tr(label)} ({unit})', edit)
        fields[key] = edit, raw, shown

    independent = QtWidgets.QCheckBox(tr('Use different flange lengths'))
    independent.setObjectName('sheetCornerReliefDifferentLengths')
    independent.setChecked(CORNER_Y_LENGTH in args)
    layout.insertRow(layout.rowCount() - 3, independent)
    fields[CORNER_Y_LENGTH][0].setEnabled(independent.isChecked())
    independent.toggled.connect(fields[CORNER_Y_LENGTH][0].setEnabled)

    independent_cut = QtWidgets.QCheckBox(tr('Set X and Y corner setbacks separately'))
    independent_cut.setObjectName('sheetCornerReliefDifferentSetbacks')
    independent_cut.setChecked(CORNER_Y_SETBACK in args)
    layout.insertRow(layout.rowCount() - 1, independent_cut)
    def show_setbacks(*_):
        allowed = shape.currentData() != 'round'
        independent_cut.setEnabled(allowed)
        visible = allowed and independent_cut.isChecked()
        fields[CORNER_Y_SETBACK][0].setEnabled(visible)
        layout.setRowVisible(fields[CORNER_Y_SETBACK][0], visible)
        update_shape_label()

    bend_data = args.get(CORNER_BEND_SETTINGS, {})
    change_bends = QtWidgets.QCheckBox(tr('Set each corner bend separately'))
    change_bends.setObjectName('sheetCornerReliefDifferentBends')
    change_bends.setChecked(CORNER_BEND_SETTINGS in args)
    layout.addRow(change_bends)
    second_direction = QtWidgets.QComboBox()
    second_direction.setObjectName('sheetCornerReliefDirectionY')
    for key in ('positive', 'negative'):
        second_direction.addItem(tr(key.title()), key)
    second_direction.setCurrentIndex(second_direction.findData(
        bend_data.get('direction_y', args.get('direction', 'positive'))))
    layout.addRow(tr('Bend direction at Y edge'), second_direction)
    bend_fields = {}
    for key, label, default in (('radius_y', 'Inside bend radius at Y edge',
                                args.get('radius', base.parameters['rule'].get('bend_radius', 1.))),
                               ('angle_x', 'Bend angle at X edge', 90.), ('angle_y', 'Bend angle at Y edge', 90.)):
        raw = bend_data.get(key, default)
        shown = display_value(raw, scale if key == 'radius_y' else 1.)
        edit = QtWidgets.QLineEdit(shown)
        edit.setObjectName('sheetCornerRelief' + key.title())
        edit.setMaxLength(256)
        layout.addRow(f"{tr(label)} ({unit if key == 'radius_y' else '°'})", edit)
        bend_fields[key] = edit, raw, shown

    def show_bend_fields(visible):
        layout.labelForField(fields['radius'][0]).setText(
            f"{tr('Inside bend radius at X edge' if visible else 'Inside bend radius')} ({unit})")
        for field in (second_direction, *(entry[0] for entry in bend_fields.values())):
            layout.setRowVisible(field, visible)
            field.setEnabled(visible)

    change_bends.toggled.connect(show_bend_fields)
    show_bend_fields(change_bends.isChecked())

    def update_shape_label():
        key = {'round': 'Round cutout radius', 'triangle': 'Triangular cutout setback'}.get(
            shape.currentData(), 'Square cutout size')
        if independent_cut.isEnabled() and independent_cut.isChecked():
            key = 'Cutout size along X'
        layout.labelForField(fields['setback'][0]).setText(f'{tr(key)} ({unit})')

    show_setbacks()
    shape.currentIndexChanged.connect(show_setbacks)
    independent_cut.toggled.connect(show_setbacks)
    message = QtWidgets.QLabel()
    message.setTextFormat(QtCore.Qt.PlainText)
    message.setWordWrap(True)
    layout.addRow(message)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
    preview_button = buttons.addButton(tr('Preview'), QtWidgets.QDialogButtonBox.ActionRole)
    layout.addRow(buttons)
    candidate = None
    stamp = editing or Feature.create(tr('Corner Relief'), SHEET_CORNER_RELIEF_KIND, {}, base.id)
    previous = MoveDisplayPreview(manager, actor_prefix='sheet-corner-relief-before-')
    preview_actor = 'sheet-corner-relief-preview'
    preview_active = False

    def intact():
        return (owner.action_manager is manager and manager.active_component_occurrence is None
                and all(left is right for left, right in zip(pin, _document_context(owner), strict=True))
                and graph.to_data() == original and manager.document_units == unit)

    def clear():
        nonlocal preview_active
        if preview_active:
            manager.plotter.remove_actor(preview_actor, render=False)
            preview_active = False
        previous.close(refresh_clipping=False)

    def invalidate(*_):
        nonlocal candidate
        was_active = preview_active
        candidate = None
        clear()
        message.clear()
        if was_active:
            manager.refresh_camera_clipping()
            manager.plotter.render()

    corner_pick=None
    if can_pick:
        target=manager.current_part.solids()[prefix.body_names[base.id].index(target_id)]
        corner_pick=SheetCornerScenePick(manager,target,prefix.results[base.input_id],base.parameters)

    def arm_picker(checked):
        if corner_pick is None:
            return
        if checked:
            invalidate()
            message.setText(tr('Pick the first visible outside edge of the flat sheet.'))
        else:
            corner_pick.clear()
            message.clear()

    def pick_scene_corner():
        if hosted.active_dialog is not dialog or not picker_button.isChecked():
            return False
        if not intact():
            dialog.reject()
            return True
        meshes=getattr(owner,'mesh_scene',None)
        surfaces=getattr(owner,'surface_body_scene',None)
        occluders=tuple(actor for scene in (meshes,surfaces) if scene is not None for actor in scene.actors.values())
        hit=corner_pick.hit(occluders)
        if hit is None:
            message.setText(tr('Choose one visible full straight outside edge of the selected sheet.'))
            return True
        try:
            key=corner_pick.choose(*hit)
        except ValueError as error:
            message.setText(tr(str(error)))
            return True
        if key is None:
            message.setText(tr('Pick the second outside edge, perpendicular to the first.'))
        else:
            picker_button.setChecked(False)
            corner.setCurrentIndex(corner.findData(key))
        return True

    picker_button.toggled.connect(arm_picker)
    corner.currentIndexChanged.connect(lambda _:picker_button.setChecked(False))

    def build(show):
        nonlocal candidate,preview_active
        if picker_button.isChecked():
            message.setText(tr('Finish choosing both outside edges or turn off edge picking.'))
            return False
        invalidate()
        try:
            if not intact():
                raise ValueError('The sheet changed. Reopen Corner Relief.')
            values = {}
            for key, (edit, raw, shown) in fields.items():
                if key == CORNER_Y_LENGTH and not independent.isChecked():
                    continue
                if key == CORNER_Y_SETBACK and not (independent_cut.isEnabled() and independent_cut.isChecked()):
                    continue
                text = edit.text().strip()
                values[key] = raw if text == shown else length_expression(text.replace(',', '.'), unit)
            if change_bends.isChecked():
                bends = {'direction_y': second_direction.currentData()}
                for key, (edit, raw, shown) in bend_fields.items():
                    text = edit.text().strip().replace(',', '.')
                    if text == shown:
                        bends[key] = raw
                    elif key == 'radius_y':
                        bends[key] = length_expression(text, unit)
                    else:
                        try:
                            bends[key] = float(text)
                        except ValueError:
                            bends[key] = text
                values[CORNER_BEND_SETTINGS] = bends
            params = corner_relief_parameters(corner.currentData(), direction.currentData(),
                                              relief_profile=shape.currentData(),
                                              base_cutouts=has_base_cutouts(prefix.results[base.input_id],
                                                                            base.parameters), **values)
            feature = replace(stamp, parameters=params)
            next_graph = graph.replacing(feature) if editing else graph.inserting(len(graph.features), [feature])
            if feature.id not in next_graph.results:
                raise ValueError(next_graph.blocked.get(feature.id, 'The corner bends could not be created.'))
            if next_graph.blocked.keys() - graph.blocked.keys():
                raise ValueError('This change would break a later sheet operation.')
            if show:
                active = next_graph.latest_solid_id
                old_ids = graph.body_names[graph.latest_solid_id]
                new_ids = next_graph.body_names[active]
                if old_ids.count(target_id) != 1 or new_ids.count(target_id) != 1:
                    raise ValueError('The original sheet cannot be isolated for preview.')
                source = manager.plotter.actors.get('main_part')
                mesh = b123d_to_pro_mesh(next_graph.latest_solid.solids()[new_ids.index(target_id)], .1, .2)
                if source is not None and source.GetVisibility():
                    if not previous.prepare_display(source, (old_ids.index(target_id),)):
                        raise ValueError('The original sheet cannot be isolated for preview.')
                    previous.actors['moving'].SetVisibility(False)
                preview_active = True
                manager.plotter.add_mesh(mesh, name=preview_actor, color='#8bbdf2', pickable=False,
                                         reset_camera=False, render=False)
                manager.refresh_camera_clipping()
                manager.plotter.render()
            candidate = next_graph
            return True
        except (ValueError, RuntimeError) as error:
            invalidate()
            reason = error
            if isinstance(error, RebuildError) and error.feature_id == stamp.id and error.__cause__ is not None:
                reason = error.__cause__
            message.setText(tr(str(reason)))
            return False

    independent.toggled.connect(invalidate)
    independent_cut.toggled.connect(invalidate)
    change_bends.toggled.connect(invalidate)
    for combo in (corner, direction, shape, second_direction):
        combo.currentIndexChanged.connect(invalidate)
    for edit, _, _ in (*fields.values(), *bend_fields.values()):
        edit.textChanged.connect(invalidate)
    preview_button.clicked.connect(lambda: build(True))
    buttons.accepted.connect(lambda: dialog.accept() if build(False) else None)
    buttons.rejected.connect(dialog.reject)
    was_locked=manager.interaction_locked
    try:
        if can_pick:
            manager.interaction_locked=True
            manager.operation_scene_click=pick_scene_corner
        approved=run_viewport_tool(owner,dialog)==QtWidgets.QDialog.Accepted
    finally:
        if can_pick and manager.operation_scene_click is pick_scene_corner:
            manager.operation_scene_click=None
            manager.interaction_locked=was_locked
        if corner_pick is not None:
            corner_pick.clear()
        if preview_active:
            clear()
            manager.refresh_camera_clipping()
            manager.plotter.render()
        dialog.deleteLater()
    if (not approved or candidate is None or not intact() or not owner._direct_model_allowed()
            or candidate.to_data() == original):
        return False
    if manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True) is False:
        return False
    owner.report_status(tr('Corner Relief saved with two bends.'))
    return True
