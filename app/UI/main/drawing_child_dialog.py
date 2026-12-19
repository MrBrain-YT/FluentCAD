"""Hosted Section and Detail previews on the same paper coordinate system."""
from dataclasses import replace

from PySide6 import QtCore, QtWidgets

from UI.main.drawing_base_view_dialog import DrawingSheetPreview
from UI.main.external_component_commands import _document_context, _translate
from UI.model.drawing_base_view import DRAWING_BASE_VIEW_KIND, SCALES
from UI.model.drawing_detail_view import DRAWING_DETAIL_VIEW_KIND
from UI.model.drawing_section_view import DRAWING_SECTION_VIEW_KIND
from UI.model.feature_graph import Feature


def open_drawing_child(owner, *, section, edit_id=None):
    from UI.main.drawing_dimension_dialog import validate_drawing_sheet

    manager = owner.action_manager
    pin = _document_context(owner)
    graph = pin[1]
    if graph is None or not owner._direct_model_allowed():
        return False
    bases = [step for step in graph.features if step.kind == DRAWING_BASE_VIEW_KIND and step.id in graph.results]
    tr = _translate(owner)
    if not bases:
        owner.report_status(tr('Create a base drawing view first.'))
        return False
    revision = graph.to_data()
    title = tr('Section Drawing View' if section else 'Detail Drawing View')
    kind = DRAWING_SECTION_VIEW_KIND if section else DRAWING_DETAIL_VIEW_KIND
    editing = graph.feature_step(edit_id) if edit_id is not None else None
    if edit_id is not None and (editing is None or editing.kind != kind or edit_id not in graph.results):
        return False
    panel = QtWidgets.QDialog(owner.window)
    panel.setObjectName('drawingSectionView' if section else 'drawingDetailView')
    panel.setWindowTitle(title)
    form = QtWidgets.QFormLayout(panel)
    base = QtWidgets.QComboBox()
    for feature in bases:
        base.addItem(feature.name, feature.id)
    if editing:
        base.setCurrentIndex(base.findData(editing.input_id))
        base.setEnabled(False)
    form.addRow(tr('Base drawing view'), base)

    def number(label, lo, hi, initial):
        field = QtWidgets.QDoubleSpinBox()
        field.setDecimals(3)
        field.setRange(lo, hi)
        field.setValue(initial)
        field.setSuffix(' mm')
        form.addRow(tr(label), field)
        return field

    if section:
        axis = QtWidgets.QComboBox()
        axis.addItem(tr('Horizontal'), 'horizontal')
        axis.addItem(tr('Vertical'), 'vertical')
        form.addRow(tr('Cut line'), axis)
        station = number('Paper offset', -140., 140., 0.)
        side = QtWidgets.QComboBox()
        side.addItem(tr('Positive'), 1)
        side.addItem(tr('Negative'), -1)
        form.addRow(tr('Viewing side'), side)
        if editing:
            params = editing.parameters
            axis.setCurrentIndex(axis.findData(params['axis']))
            station.setValue(params['station'])
            side.setCurrentIndex(side.findData(params['side']))
        controls = (axis.currentIndexChanged, station.valueChanged, side.currentIndexChanged)

        def settings():
            return {'axis': axis.currentData(), 'station': station.value(), 'side': side.currentData()}
    else:
        x = number('Paper X', -140., 140., 0.)
        y = number('Paper Y', -100., 100., 0.)
        radius = number('Detail radius', 1., 60., 8.)
        scale = QtWidgets.QComboBox()
        for value in SCALES:
            scale.addItem(value, value)
        scale.setCurrentIndex(scale.findData('2:1'))
        form.addRow(tr('Detail scale'), scale)
        if editing:
            params = editing.parameters
            x.setValue(params['x'])
            y.setValue(params['y'])
            radius.setValue(params['radius'])
            scale.setCurrentIndex(scale.findData(params['scale']))
        controls = (x.valueChanged, y.valueChanged, radius.valueChanged, scale.currentIndexChanged)

        def settings():
            return {'x': x.value(), 'y': y.value(), 'radius': radius.value(), 'scale': scale.currentData()}

    canvas = DrawingSheetPreview()
    form.addRow(canvas)
    message = QtWidgets.QLabel()
    message.setWordWrap(True)
    message.setTextFormat(QtCore.Qt.PlainText)
    form.addRow(message)
    preview = QtWidgets.QPushButton(tr('Preview'))
    form.addRow(preview)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    form.addRow(buttons)
    ok = buttons.button(QtWidgets.QDialogButtonBox.Ok)
    candidate = None

    def clear(*_):
        nonlocal candidate
        candidate = None
        ok.setEnabled(False)
        message.clear()
        canvas.set_views()
        canvas.set_annotations()

    def build():
        nonlocal candidate
        clear()
        try:
            args = settings()
            step = replace(editing, parameters=args) if editing else Feature.create(title, kind, args, base.currentData())
            draft = graph.replacing(step) if editing else graph.inserting(len(graph.features), (step,))
            view = draft.results.get(step.id)
            if view is None:
                raise ValueError(draft.blocked.get(step.id, 'The drawing view could not be created.'))
            broken = draft.blocked.keys() & graph.results.keys()
            if broken:
                raise ValueError(draft.blocked[next(f.id for f in graph.features if f.id in broken)])
            layout_views = validate_drawing_sheet(draft, step.input_id)
            canvas.set_views(*((paper_view, offset) for _, paper_view, offset, _ in layout_views))
            if section:
                ox, oy = view.offset
                hatch = tuple(((a[0]+ox, a[1]+oy), (b[0]+ox, b[1]+oy)) for a, b in view.hatch)
                canvas.set_annotations(lines=(view.cut_line, *hatch))
            else:
                canvas.set_annotations(circles=(view.parent_circle, view.child_circle))
            candidate = draft
            ok.setEnabled(True)
        except (ValueError, RuntimeError) as exc:
            message.setText(tr(str(exc)))

    clear()
    for signal in (base.currentIndexChanged, *controls):
        signal.connect(clear)
    preview.clicked.connect(build)
    buttons.accepted.connect(panel.accept)
    buttons.rejected.connect(panel.reject)
    try:
        if owner.exec_viewport_tool(panel) != QtWidgets.QDialog.Accepted or candidate is None:
            return False
        if (owner.action_manager is not manager or not all(before is after for before, after in zip(
                pin, _document_context(owner), strict=True)) or graph.to_data() != revision or not owner._direct_model_allowed()):
            raise ValueError('The drawing changed. Reopen this command.')
        manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
        owner.report_status(title)
        return True
    except (ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False
    finally:
        panel.deleteLater()
