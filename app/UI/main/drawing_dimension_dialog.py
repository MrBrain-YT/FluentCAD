"""Preview and commit overall dimensions within the fixed viewport panel."""

from dataclasses import replace
import math

from PySide6 import QtCore, QtWidgets

from UI.main.drawing_base_view_dialog import DrawingSheetPreview
from UI.main.external_component_commands import _document_context, _translate
from UI.model.drawing_annotations import annotations_at_sheet
from UI.model.drawing_base_view import DRAWING_BASE_VIEW_KIND
from UI.model.drawing_dimensions import (DRAWING_DIMENSIONS_KIND, MAX_PAPER_OFFSET,
                                         default_arc_leader,
                                         drawing_dimension_arcs, drawing_dimension_circles)
from UI.model.feature_graph import Feature


DRAWING_CHILD_VIEWS = ('drawing_projected_view', 'drawing_section_view', 'drawing_detail_view')


def sheet_children(graph, base_id):
    return tuple(graph.results[step.id] for step in graph.features
                 if step.kind in DRAWING_CHILD_VIEWS and step.input_id == base_id
                 and not step.suppressed and step.id in graph.results)


def sheet_dimensions(graph, base_id):
    steps = [step for step in graph.features if step.kind == DRAWING_DIMENSIONS_KIND
             and step.input_id == base_id and not step.suppressed]
    if len(steps) > 1 or any(step.id not in graph.results for step in steps):
        raise ValueError('Resolve the overall dimensions before reviewing the drawing.')
    return graph.results[steps[0].id] if steps else None


def validate_drawing_sheet(graph, base_id):
    from UI.model.drawing_svg import drawing_sheet_rows

    _, annotations = annotations_at_sheet(graph, base_id)
    return drawing_sheet_rows(graph.results[base_id], sheet_children(graph, base_id),
                              dimensions=sheet_dimensions(graph, base_id), annotations=annotations)


def open_drawing_dimensions(owner):
    tr = _translate(owner)
    manager = owner.action_manager
    pin = _document_context(owner)
    graph = pin[1]
    if graph is None or not owner._direct_model_allowed() or manager.active_component_occurrence is not None:
        return False
    bases = [step for step in graph.features if step.kind == DRAWING_BASE_VIEW_KIND and step.id in graph.results]
    if not bases:
        owner.report_status(tr('Create a base drawing view first.'))
        return False
    revision = graph.to_data()

    def current():
        return (owner.action_manager is manager and manager.active_component_occurrence is None
                and all(a is b for a, b in zip(pin, _document_context(owner), strict=True))
                and graph.to_data() == revision)

    saved = {step.input_id: step for step in graph.features
             if step.kind == DRAWING_DIMENSIONS_KIND and not step.suppressed}
    panel = QtWidgets.QDialog(owner.window)
    panel.setObjectName('drawingOverallDimensions')
    panel.setWindowTitle(tr('Drawing Dimensions'))
    layout = QtWidgets.QFormLayout(panel)
    base = QtWidgets.QComboBox()
    for step in bases:
        base.addItem(step.name, step.id)
    width, height = QtWidgets.QComboBox(), QtWidgets.QComboBox()
    for widget, choices in ((width, ('none', 'bottom', 'top')), (height, ('none', 'left', 'right'))):
        for side in choices:
            widget.addItem(tr(side.title()), side)
    offset = QtWidgets.QDoubleSpinBox()
    offset.setRange(4., MAX_PAPER_OFFSET)
    offset.setSuffix(' mm')
    layout.addRow(tr('Base drawing view'), base)
    layout.addRow(tr('Overall width'), width)
    layout.addRow(tr('Overall height'), height)
    layout.addRow(tr('Paper offset'), offset)
    circle = QtWidgets.QComboBox()
    circle.setObjectName('drawingCircularEdge')
    circular_kind = QtWidgets.QComboBox()
    circular_kind.addItem(tr('Diameter'), 'diameter')
    circular_kind.addItem(tr('Radius'), 'radius')
    angle = QtWidgets.QDoubleSpinBox()
    angle.setRange(-180., 180.)
    angle.setDecimals(5)
    angle.setValue(35.)
    angle.setSuffix('°')
    layout.addRow(tr('Visible circular edge'), circle)
    layout.addRow(tr('Circular dimension'), circular_kind)
    layout.addRow(tr('Leader angle'), angle)
    center_marks = QtWidgets.QCheckBox(tr('Mark visible circle centers'))
    center_marks.setObjectName('drawingCenterMarks')
    layout.addRow(center_marks)
    preview = DrawingSheetPreview()
    layout.addRow(preview)
    message = QtWidgets.QLabel()
    message.setTextFormat(QtCore.Qt.PlainText)
    message.setWordWrap(True)
    layout.addRow(message)
    button = QtWidgets.QPushButton(tr('Preview'))
    layout.addRow(button)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    layout.addRow(buttons)
    ok = buttons.button(QtWidgets.QDialogButtonBox.Ok)
    candidate = None

    def display(g, identity, dimensions=None):
        parent = g.results[identity]
        parts = sheet_children(g, identity)
        preview.set_views((parent, (0., 0.)), *((child.child, child.offset) for child in parts))
        preview.set_annotations(
            lines=tuple(line for item in (*dimensions.items, *dimensions.center_marks) for line in item.lines) if dimensions else (),
            labels=tuple((item.caption, item.label_at) for item in dimensions.items) if dimensions else (),
        )

    def invalidate(*_):
        nonlocal candidate
        candidate = None
        ok.setEnabled(False)
        message.clear()
        choice = circle.currentData()
        arc_selected = isinstance(choice, dict)
        if arc_selected:
            with QtCore.QSignalBlocker(circular_kind):
                circular_kind.setCurrentIndex(circular_kind.findData('radius'))
        angle.setEnabled(choice is not None and choice != 'unavailable')
        circular_kind.setEnabled(isinstance(choice, list))
        if current():
            display(graph, base.currentData())

    def select_base():
        old = saved.get(base.currentData())
        args = old.parameters if old else {'width': 'bottom', 'height': 'left', 'offset': 8.}
        for widget, key in ((width, 'width'), (height, 'height')):
            with QtCore.QSignalBlocker(widget):
                widget.setCurrentIndex(widget.findData(args[key]))
        with QtCore.QSignalBlocker(offset):
            offset.setValue(args['offset'])
        with QtCore.QSignalBlocker(center_marks):
            center_marks.setChecked(args.get('center_marks', False))
        view = graph.results[base.currentData()]
        prior = args.get('circular')
        prior_arc = args.get('arc')
        selected = 0
        with QtCore.QSignalBlocker(circle), QtCore.QSignalBlocker(circular_kind), QtCore.QSignalBlocker(angle):
            circle.clear()
            circle.addItem(tr('None'), None)
            for center, radius in drawing_dimension_circles(view):
                circle.addItem(tr('Circle at ({x:.5g}, {y:.5g}), ⌀{diameter:.5g} mm').format(
                    x=center[0], y=center[1], diameter=2. * radius), list(center))
                if (prior is not None and prior['orientation'] == view.orientation
                        and math.dist(prior['center'], center) <= 1.e-6):
                    selected = circle.count() - 1
            for (center, start, span), radius in drawing_dimension_arcs(view):
                circle.addItem(tr('Arc at ({x:.5g}, {y:.5g}), R{radius:.5g} mm, {start:.1f}° + {span:.1f}°').format(
                    x=center[0], y=center[1], radius=radius, start=start, span=span),
                    {'center': list(center), 'start': start, 'span': span})
                if (prior_arc is not None and prior_arc['orientation'] == view.orientation
                        and math.dist(prior_arc['center'], center) <= 1.e-6
                        and abs((prior_arc['start'] - start + 180.) % 360. - 180.) <= 1.e-5
                        and abs(prior_arc['span'] - span) <= 1.e-5):
                    selected = circle.count() - 1
            if (prior is not None or prior_arc is not None) and selected == 0:
                circle.addItem(tr('Saved curve unavailable'), 'unavailable')
                selected = circle.count() - 1
            circle.setCurrentIndex(selected)
            circular_kind.setCurrentIndex(circular_kind.findData(prior['kind'] if prior else 'diameter'))
            angle.setValue((prior or prior_arc or {}).get('angle', 35.))
        invalidate()

    def choose_curve():
        selected = circle.currentData()
        if isinstance(selected, dict):
            with QtCore.QSignalBlocker(angle):
                angle.setValue(default_arc_leader((selected['center'], selected['start'], selected['span'])))
        invalidate()

    def build():
        nonlocal candidate
        invalidate()
        try:
            if not current():
                raise ValueError('The drawing changed. Reopen Overall Drawing Dimensions.')
            identity = base.currentData()
            args = {'width': width.currentData(), 'height': height.currentData(), 'offset': offset.value()}
            if center_marks.isChecked():
                args['center_marks'] = True
            center = circle.currentData()
            if center == 'unavailable':
                raise ValueError('The saved curve moved, disappeared, or became ambiguous. Select it again.')
            if isinstance(center, dict):
                args['arc'] = {**center, 'orientation': graph.results[identity].orientation, 'angle': angle.value()}
            elif center is not None:
                args['circular'] = {'center': list(center), 'orientation': graph.results[identity].orientation,
                                    'kind': circular_kind.currentData(), 'angle': angle.value()}
            old = saved.get(identity)
            if old is None:
                step = Feature.create(tr('Overall Drawing Dimensions'), DRAWING_DIMENSIONS_KIND, args, identity)
                proposed = graph.inserting(len(graph.features), (step,))
            else:
                step = replace(old, parameters=args)
                proposed = graph.replacing(step)
            if step.id not in proposed.results:
                raise ValueError(proposed.blocked.get(step.id, 'Could not build the overall dimensions.'))
            dimensions = proposed.results[step.id]
            validate_drawing_sheet(proposed, identity)
            display(proposed, identity, dimensions)
            labels = {'top': 'Overall width', 'bottom': 'Overall width',
                      'left': 'Overall height', 'right': 'Overall height',
                      'radius': 'Radius', 'diameter': 'Diameter'}
            summary = [f'{tr(labels[item.side])}: {item.caption}' for item in dimensions.items]
            if center_marks.isChecked():
                summary.append(tr('Additional center marks: {count}').format(count=len(dimensions.center_marks)))
            message.setText(' · '.join(summary))
            candidate = proposed
            ok.setEnabled(True)
        except (ValueError, RuntimeError) as exc:
            message.setText(tr(str(exc)))

    base.currentIndexChanged.connect(select_base)
    circle.currentIndexChanged.connect(choose_curve)
    for signal in (width.currentIndexChanged, height.currentIndexChanged, offset.valueChanged,
                   circular_kind.currentIndexChanged, angle.valueChanged, center_marks.toggled):
        signal.connect(invalidate)
    button.clicked.connect(build)
    buttons.accepted.connect(panel.accept)
    buttons.rejected.connect(panel.reject)
    select_base()
    try:
        if owner.exec_viewport_tool(panel) != QtWidgets.QDialog.Accepted or candidate is None:
            return False
        if not current() or not owner._direct_model_allowed():
            raise ValueError('The drawing changed. Reopen Overall Drawing Dimensions.')
        if candidate.to_data() == revision:
            return False
        if manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True) is False:
            return False
        owner.report_status(tr('Drawing dimensions saved.'))
        return True
    except (RuntimeError, ValueError) as exc:
        owner.report_status(tr(str(exc)))
        return False
    finally:
        panel.deleteLater()
