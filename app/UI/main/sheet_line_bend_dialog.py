"""One reviewed sketch-line sheet bend in the hosted viewport panel."""
import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.main.external_component_commands import _document_context
from UI.main.panel_inputs import PanelInputs, run_viewport_tool
from UI.main.sheet_line_scene_pick import BendLineScenePicker
from UI.model.document_units import LENGTH_UNITS, length_expression
from UI.model.feature_graph import Feature
from UI.model.sheet_line_bend import LINE_BEND_KIND, line_bend_bounds, line_bend_station


def open_sheet_line_bend(owner, *, edit_id=None):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    pin = _document_context(owner)
    graph = pin[1]
    if graph is None or manager.active_component_occurrence is not None:
        return False
    editing = graph.feature_step(edit_id) if edit_id else None
    if edit_id and (editing is None or editing.kind != LINE_BEND_KIND or editing.suppressed):
        return False
    prefix = graph.before(editing.id) if editing else graph
    base = prefix.feature_step(editing.input_id if editing else prefix.latest_solid_id)
    try:
        if base is None or base.kind != 'sheet_base_flange' or base.id != prefix.latest_solid_id:
            raise ValueError('Bend needs the active flat Base Flange as its source.')
        sheet = prefix.results[base.input_id]
        bounds = line_bend_bounds(sheet, base.parameters)
    except (ValueError, KeyError) as error:
        owner.report_status(tr(str(error)))
        return False

    original = graph.to_data()
    args = editing.parameters if editing else {}
    dialog = QtWidgets.QDialog(owner.window)
    dialog.setObjectName('sheetLineBend')
    dialog.setWindowTitle(tr('Bend from Sketch Line'))
    layout = QtWidgets.QFormLayout(dialog)
    line = QtWidgets.QComboBox()
    line.setObjectName('sheetLineBendReference')
    rows = []
    for index, step in enumerate(prefix.features, 1):
        if line.count() >= 256:
            break
        if step.kind != 'planar_sketch' or step.id == base.input_id or step.id not in prefix.results:
            continue
        curves = prefix.results[step.id].projectable_curves
        for position, (key, edge) in enumerate(curves, 1):
            if line.count() >= 256:
                break
            try:
                line_bend_station(sheet, bounds, edge)
            except ValueError:
                continue
            line.addItem(tr('{timeline}. {name} · line {number}').format(timeline=index, name=step.name,
                                                                        number=position), (step.id, key))
            rows.append(((step.id, key), *(np.asarray(tuple(edge.position_at(t))) for t in (0., 1.))))
    if not line.count():
        dialog.deleteLater()
        owner.report_status(tr('Create a separate saved sketch with a straight line between opposite sheet edges.'))
        return False
    if args:
        selected = args.get('line_sketch'), args.get('line_edge')
        line.setCurrentIndex(next((i for i in range(line.count()) if tuple(line.itemData(i)) == selected), -1))
    hosted = getattr(owner, 'panel_inputs', None)
    view = getattr(manager, 'plotter', None)
    source_actor = view.actors.get('main_part') if isinstance(view, QtWidgets.QWidget) else None
    scene_picker = None
    if (editing is None and isinstance(hosted, PanelInputs) and source_actor is not None
            and source_actor.GetVisibility() and manager.operation_scene_click is None
            and manager.current_part is prefix.latest_solid):
        scene_picker = BendLineScenePicker(manager, manager.current_part, sheet.plane, rows)
        if not scene_picker.available:
            scene_picker = None
    pick_line = None
    if scene_picker is not None:
        pick_line = QtWidgets.QPushButton(tr('Pick bend line on sheet'))
        pick_line.setObjectName('sheetLineBendPickReference')
        pick_line.setCheckable(True)
        field = QtWidgets.QHBoxLayout()
        field.addWidget(line, 1)
        field.addWidget(pick_line)
        layout.addRow(tr('Bend line'), field)
    else:
        layout.addRow(tr('Bend line'), line)
    toward = QtWidgets.QComboBox()
    for label, key in (('Higher coordinate side', 'max'), ('Lower coordinate side', 'min')):
        toward.addItem(tr(label), key)
    toward.setCurrentIndex(toward.findData(args.get('toward', 'max')))
    layout.addRow(tr('Moving side'), toward)
    direction = QtWidgets.QComboBox()
    for label, key in (('Positive', 'positive'), ('Negative', 'negative')):
        direction.addItem(tr(label), key)
    direction.setCurrentIndex(direction.findData(args.get('direction', 'positive')))
    layout.addRow(tr('Bend direction'), direction)
    unit = manager.document_units
    radius_raw = args.get('radius', base.parameters['rule'].get('bend_radius', 1.))
    try:
        radius_text = f'{float(radius_raw) / LENGTH_UNITS[unit]:.12g}'
    except ValueError:
        radius_text = str(radius_raw)
    radius = QtWidgets.QLineEdit(radius_text)
    angle = QtWidgets.QLineEdit(str(args.get('angle', 90.)))
    for field in (radius, angle):
        field.setMaxLength(256)
    layout.addRow(f"{tr('Inside bend radius')} ({unit})", radius)
    layout.addRow(f"{tr('Bend angle')} (°)", angle)
    message = QtWidgets.QLabel()
    message.setTextFormat(QtCore.Qt.PlainText)
    message.setWordWrap(True)
    layout.addRow(message)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
    preview_button = buttons.addButton(tr('Preview'), QtWidgets.QDialogButtonBox.ActionRole)
    layout.addRow(buttons)
    candidate = actor = None
    stamp = editing or Feature.create(tr('Bend from Sketch Line'), LINE_BEND_KIND, {}, base.id)

    def intact():
        return (owner.action_manager is manager and manager.active_component_occurrence is None
                and all(left is right for left, right in zip(pin, _document_context(owner), strict=True))
                and graph.to_data() == original and manager.document_units == unit)

    def clear():
        nonlocal actor
        if actor is not None:
            manager.plotter.remove_actor(actor, render=False)
            actor = None
            manager.plotter.render()

    def invalidate(*_):
        nonlocal candidate
        candidate = None
        clear()
        message.clear()

    reference_prompt = 'Choose one highlighted bend line on the visible sheet.'
    ref_indices = {identity: i for i, (identity, _, _) in enumerate(rows)}

    def arm_reference(checked):
        invalidate()
        if checked:
            if not intact() or manager.plotter is not view or view.actors.get('main_part') is not source_actor:
                dialog.reject()
                return
            scene_picker.show()
            message.setText(tr(reference_prompt))
        else:
            scene_picker.clear()

    def pick_reference():
        if hosted.active_dialog is not dialog or not pick_line.isChecked():
            return False
        if not intact() or manager.plotter is not view or view.actors.get('main_part') is not source_actor:
            dialog.reject()
            return True
        scenes = (getattr(owner, 'mesh_scene', None), getattr(owner, 'surface_body_scene', None))
        occluders = tuple(actor for scene in scenes if scene is not None for actor in scene.actors.values())
        identity = scene_picker.hit(occluders)
        if identity is not None:
            pick_line.setChecked(False)
            line.setCurrentIndex(ref_indices[identity])
        else:
            message.setText(tr(reference_prompt))
        return True

    if pick_line is not None:
        pick_line.toggled.connect(arm_reference)
        line.currentIndexChanged.connect(lambda _: pick_line.setChecked(False))

    def build(*, preview):
        nonlocal candidate, actor
        if pick_line is not None:
            pick_line.setChecked(False)
        invalidate()
        try:
            if not intact():
                raise ValueError('The sheet changed. Reopen Bend from Sketch Line.')
            pick = line.currentData()
            if pick is None:
                raise ValueError('The saved bend line is unavailable or ambiguous.')
            r = radius.text().strip()
            a = angle.text().strip().replace(',', '.')
            params = {'line_sketch': pick[0], 'line_edge': pick[1], 'toward': toward.currentData(),
                      'direction': direction.currentData(), 'angle': a,
                      'radius': radius_raw if r == radius_text else length_expression(r.replace(',', '.'), unit)}
            feature = Feature(stamp.id, stamp.name, LINE_BEND_KIND, params, base.id)
            proposed = graph.replacing(feature) if editing else graph.inserting(len(graph.features), [feature])
            if feature.id not in proposed.results:
                raise ValueError(proposed.blocked.get(feature.id, 'The sheet bend failed.'))
            if preview:
                from UI.model.ModelConverter import b123d_to_pro_mesh

                mesh = b123d_to_pro_mesh(proposed.results[feature.id], .1, .2)
                actor = manager.plotter.add_mesh(mesh, name='sheet-line-bend-preview', color='#8bbdf2',
                                                 opacity=.65, pickable=False, reset_camera=False, render=False)
                manager.plotter.render()
            candidate = proposed
            return True
        except (ValueError, RuntimeError) as error:
            message.setText(tr(str(error)))
            return False

    for combo in (line, toward, direction):
        combo.currentIndexChanged.connect(invalidate)
    for field in (radius, angle):
        field.textChanged.connect(invalidate)
    preview_button.clicked.connect(lambda: build(preview=True))
    buttons.accepted.connect(lambda: dialog.accept() if build(preview=False) else None)
    buttons.rejected.connect(dialog.reject)
    try:
        try:
            if scene_picker is not None:
                was_locked = manager.interaction_locked
                manager.interaction_locked = True
                manager.operation_scene_click = pick_reference
            accepted = run_viewport_tool(owner, dialog) == QtWidgets.QDialog.Accepted
        finally:
            if scene_picker is not None:
                scene_picker.clear()
                if manager.operation_scene_click is pick_reference:
                    manager.operation_scene_click = None
                    manager.interaction_locked = was_locked
        if not accepted or candidate is None:
            return False
        if not intact() or not owner._direct_model_allowed() or candidate.to_data() == original:
            return False
        if manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True) is False:
            return False
    finally:
        clear()
        dialog.deleteLater()
    owner.report_status(tr('Sketch-line bend saved.'))
    return True
