"""Hosted, transactional dialogs for supported sheet development operations."""
from dataclasses import replace

from PySide6 import QtCore, QtWidgets

from UI.main.move_display_preview import MoveDisplayPreview
from UI.main.mesh_cut_face_picker import mesh_cut_face_at_cursor
from UI.main.panel_inputs import PanelInputs, run_viewport_tool
from UI.model.component_graph import COMPONENT_CONTEXT_UNSUPPORTED
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature
from UI.model.sheet_cross_bend_cut import CROSS_BEND_CUT, capture_cross_bend_cut, resolve_cross_bend_cut
from UI.model.sheet_line_bend import LINE_BEND_KIND
from UI.model.sheet_parallel_bends import (MIN_LEG, STRIP_SHEET_KINDS, bend_for_face, capture_strip_punch, parallel_spec_from_history,
                                           resolve_strip_punch, stationary_panel_for_face, strip_fold_frame)
from UI.model.sheet_sketch_punch import CUT_SKETCH, fully_unfolded
from UI.model.sheet_unfold import (REFOLD_KIND, UNFOLD_HOLE_KIND, UNFOLD_KIND, sheet_source_frame,
                                   stationary_leg_for_face)

TITLES = {UNFOLD_KIND: 'Unfold', UNFOLD_HOLE_KIND: 'Cut Unfolded Sheet', REFOLD_KIND: 'Refold'}


def open_sheet_unfold_operation(owner, kind, *, edit_id=None):
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    manager = owner.action_manager
    if not owner._direct_model_allowed() or kind not in TITLES:
        return False
    if getattr(manager, 'active_component_occurrence', None):
        owner.report_status(tr(COMPONENT_CONTEXT_UNSUPPORTED))
        return False
    graph, part = manager.parametric_graph, manager.current_part
    if graph is None or part is None or graph.latest_solid is not part:
        owner.report_status(tr('Select an active sheet-metal design.'))
        return False
    editing = graph.feature_step(edit_id) if edit_id is not None else None
    if edit_id is not None and (editing is None or editing.kind != kind or editing.id not in graph.results
                                or kind == REFOLD_KIND):
        return False
    initial = editing.parameters if editing is not None else {}
    source_id = editing.input_id if editing is not None else graph.latest_solid_id
    source = graph.feature_step(source_id)
    valid_source = (('sheet_edge_flange', LINE_BEND_KIND, *STRIP_SHEET_KINDS) if kind == UNFOLD_KIND else (UNFOLD_KIND, UNFOLD_HOLE_KIND))
    if source is None or source.kind not in valid_source:
        owner.report_status(tr('Unfold needs a supported Edge Flange or sketch-line bend.' if kind == UNFOLD_KIND
                               else 'Open a sheet with Unfold first.'))
        return False

    dialog = QtWidgets.QDialog(owner.window)
    dialog.setWindowTitle(tr(TITLES[kind]))
    dialog.setObjectName(kind + 'Dialog')
    dialog.setProperty('anchorUnderCube', True)
    form = QtWidgets.QFormLayout(dialog)
    message = QtWidgets.QLabel()
    message.setTextFormat(QtCore.Qt.PlainText)
    message.setWordWrap(True)
    candidate = None
    unit = manager.document_units
    factor = LENGTH_UNITS[unit]

    def add_number(label, value, minimum, maximum, suffix=''):
        box = QtWidgets.QDoubleSpinBox()
        box.setDecimals(6)
        box.setRange(minimum, maximum)
        box.setValue(value)
        box.setSuffix(suffix)
        form.addRow(tr(label), box)
        return box

    def info(text):
        note = QtWidgets.QLabel(tr(text))
        note.setWordWrap(True)
        form.addRow(note)

    frame = None
    if kind != UNFOLD_KIND:
        seed = source
        while seed is not None and seed.kind == UNFOLD_HOLE_KIND:
            seed = graph.feature_step(seed.input_id)
        folded = graph.feature_step(seed.input_id) if seed is not None and seed.kind == UNFOLD_KIND else None
        if folded is not None and folded.kind in STRIP_SHEET_KINDS:
            try:
                base = graph.feature_step(folded.input_id)
                frame = strip_fold_frame(parallel_spec_from_history(base, folded, graph.results, graph.values_for),
                                         seed.parameters)
                if kind == UNFOLD_HOLE_KIND and editing and CUT_SKETCH not in initial:
                    if CROSS_BEND_CUT in initial:
                        x, y, w, h, _ = resolve_cross_bend_cut(initial, frame.pattern).rectangle
                        initial = {CROSS_BEND_CUT: True, 'x': x, 'y': y, 'width_x': w, 'width_y': h}
                    else:
                        initial = resolve_strip_punch(initial, frame.pattern.straight_legs)
            except ValueError as exc:
                owner.report_status(tr(str(exc)))
                dialog.deleteLater()
                return False

    toggles = []
    picker = None
    station_picker = None
    station_witness = None
    if kind == UNFOLD_KIND:
        base = graph.feature_step(source.input_id)
        rule = base.parameters.get('rule', {}) if base is not None and base.kind == 'sheet_base_flange' else {}
        k = add_number('K-factor', initial.get('k', rule.get('k_factor', .5)), 0., 1.)
        stationary = QtWidgets.QComboBox()
        stationary.setObjectName('sheetUnfoldStationary')
        if source.kind in STRIP_SHEET_KINDS:
            try:
                spec = parallel_spec_from_history(base, source, graph.results, graph.values_for)
            except ValueError as exc:
                owner.report_status(tr(str(exc)))
                dialog.deleteLater()
                return False
            for index, length in enumerate(spec.legs):
                if length > MIN_LEG:
                    stationary.addItem(tr('Panel {number}').format(number=index + 1), index)
            preferred = spec.stationary
            picked_panels, picked_bends = set(), set()
            if not editing:
                face_ids = getattr(manager, 'selected_face_ids', ())
                target = part.solids()[-1]
                target_faces, faces = target.faces(), part.faces()
                # Selected faces only seed the form. Nothing is committed
                # from a VTK index; saved settings refer to native panels.
                if len(face_ids) <= 16:
                    for face_id in face_ids:
                        if not (0 <= face_id < len(faces) and any(faces[face_id].is_same(face)
                                                                   for face in target_faces)):
                            continue
                        for witness, matches in ((stationary_panel_for_face, picked_panels),
                                                 (bend_for_face, picked_bends)):
                            try:
                                matches.add(witness(spec, faces[face_id]))
                            except ValueError:
                                pass
                if len(picked_panels) == 1:
                    preferred, = picked_panels
            stationary.setCurrentIndex(stationary.findData(initial.get('stationary', preferred)))
            form.addRow(tr('Stationary leg'), stationary)
            selected = initial.get('selected_bends', picked_bends or range(spec.bend_count))
            for index, bend in enumerate(spec.bends):
                direction = tr('Positive' if bend.direction == 'positive' else 'Negative')
                label = tr('Bend {number}: {angle}° · {direction}').format(
                    number=index + 1, angle=f'{bend.angle:.8g}', direction=direction)
                toggle = QtWidgets.QCheckBox(label)
                toggle.setChecked(index in selected)
                toggle.setObjectName(f'selectParallelBend_{index}')
                toggles.append(toggle)
                form.addRow(toggle)
            def station_witness(face):
                return stationary_panel_for_face(spec, face)

            info('Only checked bends unfold; the chosen panel stays in place.')
            info('You can preselect a broad panel face and cylindrical bend faces.')

            def arguments():
                return dict(k=k.value(), stationary=stationary.currentData(),
                            selected_bends=[i for i, toggle in enumerate(toggles) if toggle.isChecked()])
        else:
            stationary.addItem(tr('Base Flange'), 'base')
            if not source.parameters.get('rolled_hem'):
                stationary.addItem(tr('Straight flange'), 'flange')
            stationary.setCurrentIndex(max(0, stationary.findData(initial.get('stationary', 'base'))))
            form.addRow(tr('Stationary leg'), stationary)
            info('Supported: one bend or hem on a rectangular sheet.')
            if not editing and base is not None:
                try:
                    folded_frame = sheet_source_frame(base, source, graph.results, graph.values_for, .5)
                except ValueError:
                    folded_frame = None
                if folded_frame is not None:
                    def station_witness(face):
                        return stationary_leg_for_face(folded_frame, face)

            def arguments():
                return {'k': k.value(), 'stationary': stationary.currentData()}

    elif kind == UNFOLD_HOLE_KIND:
        if frame is None:
            info('X runs from the far end of the base toward the bend; Y runs along the bend.')
            start_x = 5.
        else:
            info('X uses the full developed length, even when a bend is still folded.')
            info('Keep ordinary cutouts within one panel. A rectangle across bends must end on two straight panels.')
            ranges = [tr('Panel {number}: {start}–{end} {unit}').format(
                number=index + 1, start=f'{left/factor:.5g}', end=f'{right/factor:.5g}', unit=unit)
                for index, left, right in frame.pattern.straight_legs]
            info('\n'.join(ranges))
            _, first, last = frame.pattern.straight_legs[frame.spec.stationary]
            start_x = (first + last) / 2.
        method = None
        if frame is not None and (fully_unfolded(frame) or CUT_SKETCH in initial):
            from UI.main.sheet_sketch_punch_picker import SketchPunchPicker

            method = QtWidgets.QComboBox()
            method.setObjectName('sheetPunchMethod')
            method.addItem(tr('Enter dimensions'), 'numeric')
            method.addItem(tr('Use saved sketch regions'), 'sketch')
            method.setCurrentIndex(int(CUT_SKETCH in initial))
            form.addRow(tr('Cutout source'), method)
            picker_graph = graph.before(editing.id) if editing else graph
            picker = SketchPunchPicker(picker_graph, frame, initial, tr=tr)
            form.addRow(picker)
        shape = QtWidgets.QComboBox()
        shape.addItem(tr('Round'), 'round')
        shape.addItem(tr('Rectangle'), 'rectangle')
        shape.addItem(tr('Obround Slot'), 'slot')
        if frame is not None:
            shape.addItem(tr('Rectangle across bends'), 'across')
        shape.setCurrentIndex(shape.findData('across' if CROSS_BEND_CUT in initial else
                                             'slot' if 'slot_length' in initial else
                                             'rectangle' if 'width_x' in initial else 'round'))
        form.addRow(tr('Shape'), shape)
        x = add_number('X', initial.get('x', start_x) / factor, 0., 1.e6 / factor, ' ' + unit)
        y = add_number('Y', initial.get('y', 5.) / factor, 0., 1.e6 / factor, ' ' + unit)
        dia = add_number('Diameter', initial.get('diameter', 2.) / factor, 0., 1.e6 / factor, ' ' + unit)
        w = add_number('Width', initial.get('width_x', 2.) / factor, 0., 1.e6 / factor, ' ' + unit)
        h = add_number('Height', initial.get('width_y', 2.) / factor, 0., 1.e6 / factor, ' ' + unit)
        slot_length = add_number('Overall slot length', initial.get('slot_length', 5.) / factor,
                                 0., 1.e6 / factor, ' ' + unit)
        slot_width = add_number('Slot width', initial.get('slot_width', 2.) / factor, 0., 1.e6 / factor, ' ' + unit)
        angle = add_number('Rotation', initial.get('angle', 0.), -180., 180., '°')

        shape.setObjectName('sheetPunchShape')
        for field, name in ((x, 'CenterX'), (y, 'CenterY'), (w, 'Width'), (h, 'Height'), (angle, 'Rotation')):
            field.setObjectName('sheetPunch' + name)

        def update_shape():
            selected = shape.currentData()
            numeric = method is None or method.currentData() == 'numeric'
            for field, visible in ((shape, True), (x, True), (y, True),
                                   (dia, selected == 'round'), (w, selected in ('rectangle', 'across')),
                                   (h, selected in ('rectangle', 'across')), (slot_length, selected == 'slot'),
                                   (slot_width, selected == 'slot'), (angle, selected in ('rectangle', 'slot'))):
                form.setRowVisible(field, numeric and visible)
            if picker is not None:
                form.setRowVisible(picker, not numeric)

        shape.currentIndexChanged.connect(update_shape)
        if method is not None:
            method.currentIndexChanged.connect(update_shape)
        update_shape()

        def arguments():
            if picker is not None and method.currentData() == 'sketch':
                return picker.arguments()
            station = {'x': x.value() * factor, 'y': y.value() * factor}
            if shape.currentData() == 'across':
                return capture_cross_bend_cut(station['x'], station['y'], w.value()*factor,
                                              h.value()*factor, frame.pattern)
            if shape.currentData() == 'round':
                raw = {**station, 'diameter': dia.value() * factor}
            elif shape.currentData() == 'slot':
                raw = {**station, 'slot_length': slot_length.value() * factor,
                       'slot_width': slot_width.value() * factor, 'angle': angle.value()}
            else:
                raw = {**station, 'width_x': w.value() * factor, 'width_y': h.value() * factor, 'angle': angle.value()}
            return capture_strip_punch(raw, frame) if frame is not None else raw

    else:
        info('Return to the folded shape and carry straight-leg cutouts into it.')

        def arguments():
            return {}

    revision = graph.to_data()
    tabs = getattr(owner, 'documents', None)
    tab = getattr(tabs, 'current', None)

    def intact():
        return (owner.action_manager is manager and manager.parametric_graph is graph and manager.current_part is part
                and getattr(owner, 'documents', None) is tabs and getattr(tabs, 'current', None) is tab
                and manager.active_component_occurrence is None and manager.document_units == unit
                and graph.to_data() == revision)

    plotter = getattr(manager, 'plotter', None)
    hosted = getattr(owner, 'panel_inputs', None)
    actor = plotter.actors.get('main_part') if isinstance(plotter, QtWidgets.QWidget) else None
    if (station_witness is not None and not editing and isinstance(hosted, PanelInputs)
            and actor is not None and actor.GetVisibility() and manager.operation_scene_click is None):
        target_faces = tuple(part.solids()[-1].faces())
        station_picker = QtWidgets.QPushButton(tr('Pick stationary face in view'))
        station_picker.setObjectName('sheetUnfoldPickStationary')
        station_picker.setCheckable(True)
        form.insertRow(form.getWidgetPosition(stationary)[0] + 1, station_picker)
    comparison = None
    preview_name = 'sheet-development-preview'

    def clear_preview(*_args):
        nonlocal comparison
        if comparison is not None:
            plotter.remove_actor(preview_name, render=False)
            comparison.close()
            comparison = None
            if intact():
                plotter.render()

    station_prompt = 'Choose a visible broad face on a straight panel of this sheet.'

    def arm_station(checked):
        if checked:
            clear_preview()
            message.setText(tr(station_prompt))
        else:
            message.clear()

    def pick_station():
        if hosted.active_dialog is not dialog or not station_picker.isChecked():
            return False
        if not intact() or manager.plotter is not plotter:
            dialog.reject()
            return True
        scenes = (getattr(owner, 'mesh_scene', None), getattr(owner, 'surface_body_scene', None))
        occluders = tuple(actor for scene in scenes if scene is not None for actor in scene.actors.values())
        try:
            witness = mesh_cut_face_at_cursor(manager, occluders)
            if witness.actor is not actor:
                raise ValueError(station_prompt)
            face = part.faces()[witness.index]
            if not any(face.is_same(target_face) for target_face in target_faces):
                raise ValueError(station_prompt)
            index = stationary.findData(station_witness(face))
            if index < 0:
                raise ValueError(station_prompt)
        except ValueError:
            message.setText(tr(station_prompt))
            return True
        station_picker.setChecked(False)
        stationary.setCurrentIndex(index)
        return True

    if station_picker is not None:
        station_picker.toggled.connect(arm_station)
        stationary.currentIndexChanged.connect(lambda _: station_picker.setChecked(False))

    def preview(new):
        nonlocal comparison
        from UI.model.ModelConverter import b123d_to_pro_mesh

        if plotter is None:
            raise ValueError('The sheet preview is unavailable.')
        source_names = graph.body_names.get(source_id, ())
        old_names = graph.body_names.get(graph.latest_solid_id, ())
        new_names = new.body_names.get(new.latest_solid_id, ())
        target = source_names[-1] if source_names else None
        original = plotter.actors.get('main_part')
        if (target is None or old_names.count(target) != 1 or new_names.count(target) != 1
                or original is None or not original.GetVisibility()):
            raise ValueError('The original sheet cannot be isolated for preview.')
        body = new.latest_solid.solids()[new_names.index(target)]
        mesh = b123d_to_pro_mesh(body, .1, .2)
        comparison = MoveDisplayPreview(manager, actor_prefix='sheet-development-baseline-')
        if not comparison.prepare_display(original, (old_names.index(target),)):
            raise ValueError('The original sheet cannot be isolated for preview.')
        comparison.actors['moving'].SetVisibility(False)
        plotter.add_mesh(mesh, name=preview_name, color='#8bbdf2', pickable=False, reset_camera=False, render=False)
        manager.refresh_camera_clipping()
        plotter.render()

    def build(show=False):
        nonlocal candidate
        if station_picker is not None:
            station_picker.setChecked(False)
        clear_preview()
        message.clear()
        try:
            if not intact():
                raise ValueError('The model changed while editing the sheet.')
            params = arguments()
            if editing is not None:
                step = replace(editing, parameters=params)
                new = graph.replacing(step)
                if graph.results.keys() - new.results.keys() or new.latest_solid_id != graph.latest_solid_id:
                    raise ValueError('This change would break a later sheet operation.')
            else:
                step = Feature.create(tr(TITLES[kind]), kind, params, source_id)
                new = graph.inserting(len(graph.features), [step])
            if step.id not in new.results or editing is None and new.latest_solid_id != step.id:
                raise ValueError(new.blocked.get(step.id, 'The sheet operation is unavailable at this Timeline position.'))
            if show:
                preview(new)
                return
        except (ValueError, RuntimeError) as exc:
            clear_preview()
            message.setText(tr(str(exc)))
            return
        candidate = new
        dialog.accept()

    form.addRow(message)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    buttons.accepted.connect(lambda: build())
    buttons.addButton(tr('Preview'), QtWidgets.QDialogButtonBox.ActionRole).clicked.connect(lambda: build(show=True))
    for widget in dialog.findChildren(QtWidgets.QDoubleSpinBox):
        widget.valueChanged.connect(clear_preview)
    for widget in dialog.findChildren(QtWidgets.QComboBox):
        widget.currentIndexChanged.connect(clear_preview)
    for toggle in toggles:
        toggle.toggled.connect(clear_preview)
    if picker is not None:
        picker.changed.connect(clear_preview)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    try:
        try:
            if station_picker is not None:
                was_locked = manager.interaction_locked
                manager.interaction_locked = True
                manager.operation_scene_click = pick_station
            accepted = run_viewport_tool(owner, dialog) == QtWidgets.QDialog.Accepted
        finally:
            if station_picker is not None and manager.operation_scene_click is pick_station:
                manager.operation_scene_click = None
                manager.interaction_locked = was_locked
        if not accepted or not intact() or candidate is None:
            return False
        if not owner._direct_model_allowed() or candidate.to_data() == revision:
            return False
        return manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True) is not False
    finally:
        clear_preview()
        dialog.deleteLater()
