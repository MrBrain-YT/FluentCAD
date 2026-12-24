"""Hosted Section and Detail previews on the same paper coordinate system."""
from dataclasses import replace
import math

from PySide6 import QtCore, QtWidgets

from UI.main.drawing_annotation_canvas import DrawingAnnotationCanvas
from UI.main.external_component_commands import _document_context, _translate
from UI.model.drawing_annotation_anchors import projection_frame
from UI.model.drawing_annotations import CHILD_VIEW_KINDS
from UI.model.drawing_base_view import DRAWING_BASE_VIEW_KIND, SCALES, view_bounds
from UI.model.drawing_detail_view import (DRAWING_DETAIL_VIEW_KIND, MANUAL_DETAIL_DESTINATION,
                                         detail_destination_circle)
from UI.model.drawing_section_view import (DRAWING_SECTION_VIEW_KIND, MANUAL_SECTION_DESTINATION,
                                          SECTION_PLACEMENTS, oblique_cut_preview,
                                          orthogonal_cut_preview)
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
    picker.setObjectName('drawingChildPointPick')
    size_picker = destination_picker = None
    peer_views = ()
    pair = []
    detail_center = None
    canvas = DrawingAnnotationCanvas()
    canvas.setObjectName('drawingChildPaper')
    if section:
        axis = QtWidgets.QComboBox()
        axis.setObjectName('drawingSectionAxis')
        axis.addItem(tr('Horizontal'), 'horizontal')
        axis.addItem(tr('Vertical'), 'vertical')
        axis.addItem(tr('Oblique cut through two points'), 'oblique')
        form.addRow(tr('Cut line'), axis)
        station = number('Paper offset', -140., 140., 0.)
        station.setObjectName('drawingSectionStation')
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
                args = {'axis': axis.currentData(), 'station': station.value(), 'side': side.currentData()}
            else:
                parent = graph.results[base.currentData()]
                args = {'axis': 'oblique', 'frame': projection_frame(parent),
                        'points': [[cut_a_x.value(), cut_a_y.value()], [cut_b_x.value(), cut_b_y.value()]],
                        'placement': placement.currentData(), 'gap': gap.value(), 'side': side.currentData()}
            if editing is not None and MANUAL_SECTION_DESTINATION in editing.parameters:
                args[MANUAL_SECTION_DESTINATION] = editing.parameters[MANUAL_SECTION_DESTINATION]
            return args

    else:
        x = number('Paper X', -140., 140., 0.)
        y = number('Paper Y', -100., 100., 0.)
        radius = number('Detail radius', 1., 60., 8.)
        for field, name in ((x, 'drawingDetailX'), (y, 'drawingDetailY'), (radius, 'drawingDetailRadius')):
            field.setObjectName(name)
        scale = QtWidgets.QComboBox()
        scale.setObjectName('drawingDetailScale')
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
        form.addRow(picker)
        size_picker = QtWidgets.QCheckBox(tr('Pick detail centre and rim on sheet'))
        size_picker.setObjectName('drawingDetailCentreAndRim')
        form.addRow(size_picker)
        manual = QtWidgets.QCheckBox(tr('Place the enlarged detail manually'))
        manual.setObjectName('drawingDetailManual')
        form.addRow(manual)
        destination_x = number('Detail position X on sheet', -148.5, 148.5, 0.)
        destination_y = number('Detail position Y on sheet', -105., 105., 0.)
        destination_x.setObjectName('drawingDetailDestinationX')
        destination_y.setObjectName('drawingDetailDestinationY')
        destination_picker = QtWidgets.QCheckBox(tr('Pick enlarged detail position on sheet'))
        destination_picker.setObjectName('drawingDetailDestinationPick')
        form.addRow(destination_picker)
        if editing and (destination := editing.parameters.get(MANUAL_DETAIL_DESTINATION)) is not None:
            manual.setChecked(True)
            destination_x.setValue(destination[0])
            destination_y.setValue(destination[1])
        controls = (x.valueChanged, y.valueChanged, radius.valueChanged, scale.currentIndexChanged,
                    manual.toggled, destination_x.valueChanged, destination_y.valueChanged)

        def settings():
            args = {'x': x.value(), 'y': y.value(), 'radius': radius.value(), 'scale': scale.currentData()}
            if manual.isChecked():
                args[MANUAL_DETAIL_DESTINATION] = [destination_x.value(), destination_y.value()]
            return args

        def destination_guide(point):
            return detail_destination_circle(graph.results[base.currentData()], scale.currentData(), radius.value(),
                                             point, peer_views)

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
        nonlocal candidate, peer_views
        candidate = None
        ok.setEnabled(False)
        message.clear()
        parent = graph.results[base.currentData()]
        canvas.set_views((parent,(0.,0.)))
        if section:
            tilted = axis.currentData() == 'oblique'
            form.setRowVisible(station,not tilted)
            picker.setText(tr('Pick cut points on sheet' if tilted else 'Pick section station on sheet'))
            for field in (*cut_fields, placement, gap):
                form.setRowVisible(field, tilted)
            try:
                cut = (oblique_cut_preview(parent, settings()['points']) if tilted else
                       orthogonal_cut_preview(parent, axis.currentData(), station.value()))
                canvas.set_annotations(lines=(cut,))
            except ValueError:
                canvas.set_annotations()
        else:
            for field in (destination_x, destination_y, destination_picker):
                form.setRowVisible(field, manual.isChecked())
            related = (graph.results[feature.id] for feature in graph.features
                       if feature.input_id == base.currentData() and feature.kind in CHILD_VIEW_KINDS
                       and (editing is None or editing.id != feature.id)
                       and feature.id in graph.results and not feature.suppressed)
            peer_views = tuple((child.child, child.offset) for child in related) if manual.isChecked() else ()
            canvas.set_views((parent, (0., 0.)), *peer_views)
            circles = ((x.value(), y.value(), radius.value()),)
            if manual.isChecked():
                try:
                    circles += (destination_guide((destination_x.value(), destination_y.value())),)
                except ValueError:
                    pass  # The exact validated Preview reports an invalid saved or typed placement.
            canvas.set_annotations(circles=circles)

    def stop_pick():
        for toggle in (picker, size_picker, destination_picker):
            if toggle is not None:
                toggle.setChecked(False)

    def inputs_changed(*_):
        stop_pick()
        clear()

    def canvas_mode(toggle, value):
        nonlocal detail_center
        available = tuple(item for item in (picker, size_picker, destination_picker) if item is not None)
        if value:
            for other in available:
                if other is not toggle:
                    with QtCore.QSignalBlocker(other):
                        other.setChecked(False)
        pair.clear()
        detail_center = None
        active = any(item.isChecked() for item in available)
        canvas.set_paper_mode(active)
        clear()
        if value:
            if section:
                hint = ('Pick the first point of the oblique cut on the base view.' if axis.currentData() == 'oblique'
                        else 'Pick the section line station within the base view.')
            elif toggle is destination_picker:
                hint = 'Pick a clear position for the enlarged detail on the sheet.'
            else:
                hint = 'Pick the detail centre within the base view.'
            message.setText(tr(hint))

    def paper_hover(point):
        if destination_picker is not None and destination_picker.isChecked():
            circles = ((x.value(), y.value(), radius.value()),)
            if point is not None:
                try:
                    circles += (destination_guide(point),)
                except ValueError:
                    pass
            canvas.set_annotations(circles=circles)
            return
        if detail_center is None or size_picker is None or not size_picker.isChecked():
            return
        cx, cy = detail_center
        proposed = math.dist(detail_center, point) if point is not None else 0.
        if radius.minimum() <= proposed <= radius.maximum():
            caption = tr('R {radius} mm').format(radius=f'{proposed:.2f}')
            canvas.set_annotations(circles=((cx, cy, proposed),), labels=((caption, (cx, cy + 2.)),))
        else:
            canvas.set_annotations(lines=(((cx - 1., cy), (cx + 1., cy)), ((cx, cy - 1.), (cx, cy + 1.))))

    def paper_pick(point):
        nonlocal detail_center
        if destination_picker is not None and destination_picker.isChecked():
            destination = (round(point[0], destination_x.decimals()), round(point[1], destination_y.decimals()))
            try:
                destination_guide(destination)
            except ValueError as exc:
                message.setText(tr(str(exc)))
                return
            with QtCore.QSignalBlocker(destination_x), QtCore.QSignalBlocker(destination_y):
                destination_x.setValue(destination[0])
                destination_y.setValue(destination[1])
            stop_pick()
            return
        sizing = size_picker is not None and size_picker.isChecked()
        if not picker.isChecked() and not sizing:
            return
        parent = graph.results[base.currentData()]
        lo, hi, bottom, top = view_bounds(parent)
        inside = lo <= point[0] <= hi and bottom <= point[1] <= top
        if not section:
            if sizing and detail_center is not None:
                value = math.dist(detail_center, point)
                if not radius.minimum() <= value <= radius.maximum():
                    message.setText(tr('Pick a detail rim giving a radius from 1 to 60 mm.'))
                    return
                with QtCore.QSignalBlocker(x), QtCore.QSignalBlocker(y), QtCore.QSignalBlocker(radius):
                    x.setValue(detail_center[0])
                    y.setValue(detail_center[1])
                    radius.setValue(value)
            else:
                rounded = (round(point[0], x.decimals()), round(point[1], y.decimals()))
                if not inside or not (lo <= rounded[0] <= hi and bottom <= rounded[1] <= top):
                    message.setText(tr('Pick the detail centre within the base view.'))
                    return
                if sizing:
                    detail_center = rounded
                    paper_hover(None)
                    message.setText(tr('Pick the rim of the detail circle.'))
                    return
                with QtCore.QSignalBlocker(x), QtCore.QSignalBlocker(y):
                    x.setValue(rounded[0])
                    y.setValue(rounded[1])
            stop_pick()
            return
        if axis.currentData() != 'oblique':
            value = round(point[1] if axis.currentData() == 'horizontal' else point[0], station.decimals())
            try:
                if not inside or not station.minimum() <= value <= station.maximum():
                    raise ValueError
                orthogonal_cut_preview(parent, axis.currentData(), value)
            except ValueError:
                message.setText(tr('Pick the section line station within the base view.'))
                return
            with QtCore.QSignalBlocker(station):
                station.setValue(value)
            stop_pick()
            return
        x0, x1, y0, y1 = parent.bounds
        factor = SCALES[parent.scale]
        if not lo - 15. <= point[0] <= hi + 15. or not bottom - 15. <= point[1] <= top + 15.:
            message.setText(tr('Pick near the base view, not on another view or outside the sheet.'))
            return
        pair.append((.5 * (x0 + x1) + point[0] / factor, .5 * (y0 + y1) + point[1] / factor))
        if len(pair) == 1:
            message.setText(tr('Pick the second point of the oblique cut.'))
            return
        values = (*pair[0], *pair[1])
        for field, value in zip(cut_fields, values, strict=True):
            with QtCore.QSignalBlocker(field):
                field.setValue(value)
        stop_pick()

    def build():
        nonlocal candidate
        stop_pick()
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

    picker.toggled.connect(lambda checked: canvas_mode(picker, checked))
    if size_picker is not None:
        size_picker.toggled.connect(lambda checked: canvas_mode(size_picker, checked))
        destination_picker.toggled.connect(lambda checked: canvas_mode(destination_picker, checked))
    canvas.paperPicked.connect(paper_pick)
    canvas.paperHovered.connect(paper_hover)
    clear()
    for signal in (base.currentIndexChanged, *controls):
        signal.connect(inputs_changed)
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
