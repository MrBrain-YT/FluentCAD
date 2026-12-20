"""Hosted Section and Detail previews on the same paper coordinate system."""
from dataclasses import replace

from PySide6 import QtCore, QtWidgets

from UI.main.drawing_annotation_canvas import DrawingAnnotationCanvas
from UI.main.external_component_commands import _document_context, _translate
from UI.model.drawing_annotation_anchors import projection_frame
from UI.model.drawing_base_view import DRAWING_BASE_VIEW_KIND, SCALES
from UI.model.drawing_detail_view import DRAWING_DETAIL_VIEW_KIND
from UI.model.drawing_section_view import DRAWING_SECTION_VIEW_KIND, SECTION_PLACEMENTS, oblique_cut_preview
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
    if edit_id is not None and (editing is None or editing.kind != kind or editing.input_id not in graph.results):
        return False
    panel = QtWidgets.QDialog(owner.window)
    panel.setObjectName('drawingSectionView' if section else 'drawingDetailView')
    panel.setWindowTitle(title)
    panel.setProperty('anchorUnderCube', True)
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

    picker = QtWidgets.QCheckBox(tr('Pick cut points on sheet' if section else 'Pick detail centre on sheet'))
    pair = []
    canvas = DrawingAnnotationCanvas()
    if section:
        axis = QtWidgets.QComboBox()
        axis.addItem(tr('Horizontal'), 'horizontal')
        axis.addItem(tr('Vertical'), 'vertical')
        axis.addItem(tr('Oblique cut through two points'), 'oblique')
        form.addRow(tr('Cut line'), axis)
        station = number('Paper offset', -140., 140., 0.)
        side = QtWidgets.QComboBox()
        side.addItem(tr('Positive'), 1)
        side.addItem(tr('Negative'), -1)
        form.addRow(tr('Viewing side'), side)
        cut_a_x = number('Cut start X', -1.e7, 1.e7, -5.)
        cut_a_y = number('Cut start Y', -1.e7, 1.e7, -5.)
        cut_b_x = number('Cut end X', -1.e7, 1.e7, 5.)
        cut_b_y = number('Cut end Y', -1.e7, 1.e7, 5.)
        cut_fields = cut_a_x, cut_a_y, cut_b_x, cut_b_y
        placement = QtWidgets.QComboBox()
        for value in SECTION_PLACEMENTS:
            placement.addItem(tr(value.title()), value)
        form.addRow(tr('Section placement'), placement)
        gap = number('Section gap', 8., 40., 14.)
        form.addRow(picker)
        if editing:
            params = editing.parameters
            axis.setCurrentIndex(axis.findData(params['axis']))
            station.setValue(params.get('station', 0.))
            side.setCurrentIndex(side.findData(params['side']))
            if params['axis'] == 'oblique':
                for widget,value in zip(cut_fields, (*params['points'][0],*params['points'][1]), strict=True):
                    widget.setValue(value)
                placement.setCurrentIndex(placement.findData(params['placement']))
                gap.setValue(params['gap'])
        controls = (axis.currentIndexChanged, station.valueChanged, side.currentIndexChanged,
                    *(field.valueChanged for field in cut_fields), placement.currentIndexChanged,gap.valueChanged)

        def settings():
            if axis.currentData() != 'oblique':
                return {'axis': axis.currentData(), 'station': station.value(), 'side': side.currentData()}
            parent = graph.results[base.currentData()]
            return {'axis':'oblique','frame':projection_frame(parent),
                    'points':[[cut_a_x.value(),cut_a_y.value()],[cut_b_x.value(),cut_b_y.value()]],
                    'placement':placement.currentData(),'gap':gap.value(),'side':side.currentData()}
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
        form.addRow(picker)

        def settings():
            return {'x': x.value(), 'y': y.value(), 'radius': radius.value(), 'scale': scale.currentData()}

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
        parent = graph.results[base.currentData()]
        canvas.set_views((parent,(0.,0.)))
        if section:
            tilted = axis.currentData() == 'oblique'
            form.setRowVisible(station,not tilted)
            for field in (*cut_fields,placement,gap,picker):
                form.setRowVisible(field,tilted)
            if not tilted:
                picker.setChecked(False)
            if tilted:
                try:
                    cut = oblique_cut_preview(parent,settings()['points'])
                    canvas.set_annotations(lines=(cut,))
                except ValueError:
                    canvas.set_annotations()
            else:
                canvas.set_annotations()
        else:
            canvas.set_annotations(circles=((x.value(),y.value(),radius.value()),))

    def canvas_mode(value):
        pair.clear()
        canvas.set_paper_mode(value)
        if value:
            clear()
            if section:
                message.setText(tr('Pick the first point of the oblique cut on the base view.'))

    def paper_pick(point):
        if not picker.isChecked():
            return
        if not section:
            with QtCore.QSignalBlocker(x),QtCore.QSignalBlocker(y):
                x.setValue(point[0])
                y.setValue(point[1])
            picker.setChecked(False)
            clear()
            return
        parent=graph.results[base.currentData()]
        x0,x1,y0,y1=parent.bounds
        factor=SCALES[parent.scale]
        from UI.model.drawing_base_view import view_bounds

        lo,hi,bottom,top=view_bounds(parent)
        if not lo-15. <= point[0] <= hi+15. or not bottom-15. <= point[1] <= top+15.:
            message.setText(tr('Pick near the base view, not on another view or outside the sheet.'))
            return
        pair.append((.5*(x0+x1)+point[0]/factor,.5*(y0+y1)+point[1]/factor))
        if len(pair)==1:
            message.setText(tr('Pick the second point of the oblique cut.'))
            return
        values=(*pair[0],*pair[1])
        for field,value in zip(cut_fields,values,strict=True):
            with QtCore.QSignalBlocker(field):
                field.setValue(value)
        picker.setChecked(False)
        clear()

    def build():
        nonlocal candidate
        picker.setChecked(False)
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
                canvas.set_annotations(lines=(view.cut_line,*view.arrows,*hatch))
            else:
                canvas.set_annotations(circles=(view.parent_circle, view.child_circle))
            candidate = draft
            ok.setEnabled(True)
        except (ValueError, RuntimeError) as exc:
            message.setText(tr(str(exc)))

    picker.toggled.connect(canvas_mode)
    canvas.paperPicked.connect(paper_pick)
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
