"""Hosted, transactional dialogs for supported sheet development operations."""
from dataclasses import replace

from PySide6 import QtCore, QtWidgets

from UI.main.move_display_preview import MoveDisplayPreview
from UI.main.panel_inputs import run_viewport_tool
from UI.model.component_graph import COMPONENT_CONTEXT_UNSUPPORTED
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature
from UI.model.sheet_line_bend import LINE_BEND_KIND
from UI.model.sheet_unfold import REFOLD_KIND, UNFOLD_HOLE_KIND, UNFOLD_KIND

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
    valid_source = (('sheet_edge_flange', LINE_BEND_KIND) if kind == UNFOLD_KIND else (UNFOLD_KIND, UNFOLD_HOLE_KIND))
    if source is None or source.kind not in valid_source:
        owner.report_status(tr('Unfold needs a supported Edge Flange or sketch-line bend.' if kind == UNFOLD_KIND
                               else 'Open a sheet with Unfold first.'))
        return False

    dialog = QtWidgets.QDialog(owner.window)
    dialog.setWindowTitle(tr(TITLES[kind]))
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

    if kind == UNFOLD_KIND:
        base = graph.feature_step(source.input_id)
        rule = base.parameters.get('rule', {}) if base is not None and base.kind == 'sheet_base_flange' else {}
        k = add_number('K-factor', initial.get('k', rule.get('k_factor', .5)), 0., 1.)
        stationary = QtWidgets.QComboBox()
        stationary.addItem(tr('Base Flange'), 'base')
        if not source.parameters.get('rolled_hem'):
            stationary.addItem(tr('Straight flange'), 'flange')
        stationary.setCurrentIndex(max(0, stationary.findData(initial.get('stationary', 'base'))))
        form.addRow(tr('Stationary leg'), stationary)
        info('Supported: one bend or hem on a rectangular sheet.')

        def arguments():
            return {'k': k.value(), 'stationary': stationary.currentData()}

    elif kind == UNFOLD_HOLE_KIND:
        info('X runs from the far end of the base toward the bend; Y runs along the bend.')
        shape = QtWidgets.QComboBox()
        shape.addItem(tr('Round'), 'round')
        shape.addItem(tr('Rectangle'), 'rectangle')
        shape.addItem(tr('Obround Slot'), 'slot')
        shape.setCurrentIndex(shape.findData('slot' if 'slot_length' in initial else
                                             'rectangle' if 'width_x' in initial else 'round'))
        form.addRow(tr('Shape'), shape)
        x = add_number('X', initial.get('x', 5.) / factor, 0., 1.e6 / factor, ' ' + unit)
        y = add_number('Y', initial.get('y', 5.) / factor, 0., 1.e6 / factor, ' ' + unit)
        dia = add_number('Diameter', initial.get('diameter', 2.) / factor, 0., 1.e6 / factor, ' ' + unit)
        w = add_number('Width', initial.get('width_x', 2.) / factor, 0., 1.e6 / factor, ' ' + unit)
        h = add_number('Height', initial.get('width_y', 2.) / factor, 0., 1.e6 / factor, ' ' + unit)
        slot_length = add_number('Overall slot length', initial.get('slot_length', 5.) / factor,
                                 0., 1.e6 / factor, ' ' + unit)
        slot_width = add_number('Slot width', initial.get('slot_width', 2.) / factor, 0., 1.e6 / factor, ' ' + unit)
        angle = add_number('Rotation', initial.get('angle', 0.), -180., 180., '°')

        def update_shape():
            selected = shape.currentData()
            for field, visible in ((dia, selected == 'round'), (w, selected == 'rectangle'),
                                   (h, selected == 'rectangle'), (slot_length, selected == 'slot'),
                                   (slot_width, selected == 'slot'), (angle, selected != 'round')):
                form.setRowVisible(field, visible)

        shape.currentIndexChanged.connect(update_shape)
        update_shape()

        def arguments():
            station = {'x': x.value() * factor, 'y': y.value() * factor}
            if shape.currentData() == 'round':
                return {**station, 'diameter': dia.value() * factor}
            if shape.currentData() == 'slot':
                return {**station, 'slot_length': slot_length.value() * factor,
                        'slot_width': slot_width.value() * factor, 'angle': angle.value()}
            return {**station, 'width_x': w.value() * factor, 'width_y': h.value() * factor, 'angle': angle.value()}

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
                and manager.active_component_occurrence is None and graph.to_data() == revision)

    plotter = getattr(manager, 'plotter', None)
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
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    try:
        if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted or not intact() or candidate is None:
            return False
        if not owner._direct_model_allowed() or candidate.to_data() == revision:
            return False
        return manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True) is not False
    finally:
        clear_preview()
        dialog.deleteLater()
