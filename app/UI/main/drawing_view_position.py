"""Move one existing drawing view on its sheet without remaking its source cut."""

from dataclasses import replace

from PySide6 import QtCore, QtWidgets

from UI.main.drawing_annotation_canvas import DrawingAnnotationCanvas
from UI.main.drawing_dimension_dialog import validate_drawing_sheet
from UI.main.external_component_commands import _document_context, _translate
from UI.main.panel_inputs import run_viewport_tool
from UI.model.drawing_annotation_anchors import finite_pair
from UI.model.drawing_base_view import PAPER_HEIGHT, PAPER_WIDTH
from UI.model.drawing_detail_view import (DRAWING_DETAIL_VIEW_KIND, MANUAL_DETAIL_DESTINATION,
                                         DetailDrawingView, detail_destination_circle)
from UI.model.drawing_paper_position import (aligned_projection_position, point_for_projection_gap,
                                           require_paper_view_space)
from UI.model.drawing_projected_view import DRAWING_PROJECTED_VIEW_KIND, DrawingProjectedView
from UI.model.drawing_section_view import DRAWING_SECTION_VIEW_KIND, MANUAL_SECTION_DESTINATION, AssociatedSectionView


POSITIONABLE_DRAWING_VIEWS = (DRAWING_SECTION_VIEW_KIND, DRAWING_PROJECTED_VIEW_KIND, DRAWING_DETAIL_VIEW_KIND)


def drawing_view_offset_args(step, view, point, peers):
    """Choose paper coordinates while preserving exact cut/clip/projection inputs."""
    args = dict(step.parameters)
    if isinstance(view, DrawingProjectedView):
        offset, gap = aligned_projection_position(view, point)
        require_paper_view_space(view.child, offset, peers)
        args['gap'] = gap
    else:
        point = tuple(round(coord, 3) for coord in finite_pair(point, 'drawing view position', 297.))
        offset = require_paper_view_space(view.child, point, peers)
        if isinstance(view, AssociatedSectionView):
            args[MANUAL_SECTION_DESTINATION] = list(offset)
        elif isinstance(view, DetailDrawingView):
            detail_destination_circle(view.parent, args['scale'], args['radius'], offset)
            args[MANUAL_DETAIL_DESTINATION] = list(offset)
        else:
            raise ValueError('Choose an active section, detail or projected drawing view.')
    return args, offset


def _peer_views(rows, selected):
    if sum(record is selected for _, _, _, record in rows) != 1:
        raise ValueError('The selected view is missing from this drawing sheet.')
    return tuple((view, offset) for _, view, offset, record in rows if record is not selected)


class DrawingViewPositionDialog(QtWidgets.QDialog):
    def __init__(self, owner, step, view, peers, prepare, translate):
        super().__init__(owner.window)
        self.setObjectName('drawingViewPosition')
        self.setWindowTitle(translate('Position Drawing View on Sheet…'))
        self.setProperty('anchorUnderCube', True)
        self.step, self.view, self.peers = step, view, peers
        self.prepare, self.translate = prepare, translate
        self.candidate = None
        self.selected = None
        layout = QtWidgets.QVBoxLayout(self)
        source = QtWidgets.QLabel(step.name)
        source.setTextFormat(QtCore.Qt.PlainText)
        source.setWordWrap(True)
        layout.addWidget(source)
        hint = ('This projected view stays aligned with its parent. Click to set its gap.'
                if isinstance(view, DrawingProjectedView) else 'Click an unoccupied position on the sheet.')
        self.hint = QtWidgets.QLabel(translate(hint))
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        numbers = QtWidgets.QFormLayout()
        self.gap = self.x = self.y = None
        if isinstance(view, DrawingProjectedView):
            self.gap = self._number(numbers, 'drawingViewPositionGap', 'Paper gap', 1., 75., step.parameters['gap'])
        else:
            self.x = self._number(numbers, 'drawingViewPositionX', 'View position X on sheet',
                                  -PAPER_WIDTH / 2., PAPER_WIDTH / 2., view.offset[0])
            self.y = self._number(numbers, 'drawingViewPositionY', 'View position Y on sheet',
                                  -PAPER_HEIGHT / 2., PAPER_HEIGHT / 2., view.offset[1])
        self.numeric_preview = QtWidgets.QPushButton(translate('Preview typed position'))
        self.numeric_preview.setObjectName('previewNumericDrawingPosition')
        self.numeric_preview.clicked.connect(self._numeric_pick)
        numbers.addRow(self.numeric_preview)
        layout.addLayout(numbers)
        self.paper = DrawingAnnotationCanvas()
        self.paper.setObjectName('drawingViewPositionPaper')
        self.paper.set_paper_mode(True)
        layout.addWidget(self.paper)
        self.message = QtWidgets.QLabel()
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.reset = QtWidgets.QPushButton(translate('Preview automatic placement'))
        self.reset.setObjectName('resetDrawingViewPosition')
        self.reset.setVisible(not isinstance(view, DrawingProjectedView))
        self.reset.clicked.connect(self._automatic)
        layout.addWidget(self.reset)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.paper.paperHovered.connect(self._hover)
        self.paper.paperPicked.connect(self._pick)
        for field in (self.gap, self.x, self.y):
            if field is not None:
                field.valueChanged.connect(self._numeric_changed)
                field.lineEdit().textEdited.connect(self._numeric_changed)
        self._show(view, view.offset)

    def _number(self, form, identity, label, low, high, value):
        field = QtWidgets.QDoubleSpinBox()
        field.setObjectName(identity)
        field.setDecimals(3)
        field.setSuffix(' mm')
        field.setRange(low, high)
        field.setValue(value)
        field.setKeyboardTracking(False)
        form.addRow(self.translate(label), field)
        return field

    def _numeric_changed(self, *_):
        self._invalidate('Preview the typed position before applying it.')

    def _numeric_pick(self):
        try:
            for field in (self.gap, self.x, self.y):
                if field is not None:
                    if not field.hasAcceptableInput():
                        raise ValueError('Enter valid coordinates or an aligned projection gap.')
                    field.interpretText()
            if self.gap is not None:
                point = point_for_projection_gap(self.view, self.gap.value())
            else:
                point = (self.x.value(), self.y.value())
        except ValueError as exc:
            self._invalidate(str(exc))
            return
        self._pick(point)

    def _sync_numbers(self, args):
        if self.gap is not None:
            with QtCore.QSignalBlocker(self.gap):
                self.gap.setValue(args['gap'])
        else:
            with QtCore.QSignalBlocker(self.x), QtCore.QSignalBlocker(self.y):
                self.x.setValue(self.selected.offset[0])
                self.y.setValue(self.selected.offset[1])

    def _show(self, view, offset):
        self.paper.set_views(*self.peers, (view.child, offset))
        if isinstance(view, AssociatedSectionView):
            x, y = offset
            hatch = tuple(((a + x, b + y), (c + x, d + y)) for (a, b), (c, d) in view.hatch)
            self.paper.set_annotations(lines=(view.cut_line, *view.arrows, *hatch))
        elif isinstance(view, DetailDrawingView):
            self.paper.set_annotations(circles=(view.parent_circle, (*offset, view.child_circle[2])))
        else:
            self.paper.set_annotations()

    def _hover(self, point):
        if self.selected is not None:
            return  # Keep the confirmed paper position visible until another click.
        fallback = self.view
        if point is None:
            self._show(fallback, fallback.offset)
            return
        try:
            _, offset = drawing_view_offset_args(self.step, self.view, point, self.peers)
        except ValueError:
            self._show(fallback, fallback.offset)
            return
        self._show(self.view, offset)

    def _automatic(self):
        args = dict(self.step.parameters)
        args.pop(MANUAL_SECTION_DESTINATION if isinstance(self.view, AssociatedSectionView)
                 else MANUAL_DETAIL_DESTINATION, None)
        self._review(args)

    def _pick(self, point):
        try:
            args, _ = drawing_view_offset_args(self.step, self.view, point, self.peers)
        except ValueError as exc:
            self._invalidate(str(exc))
            return
        self._review(args)

    def _invalidate(self, reason=''):
        self.candidate = self.selected = None
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
        self.message.setText(self.translate(reason))
        self._show(self.view, self.view.offset)

    def _review(self, args):
        self._invalidate()
        try:
            self.candidate, self.selected = self.prepare(args)
        except (ValueError, RuntimeError) as exc:
            self._invalidate(str(exc))
            return
        if self.candidate is None:
            self.message.setText(self.translate('The view is already in this position.'))
            return
        self._sync_numbers(args)
        self._show(self.selected, self.selected.offset)
        self.message.setText(self.translate('Position reviewed. Apply to move this view.'))
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(True)

    def accept(self):
        if self.candidate is not None:
            super().accept()


def position_drawing_view(owner, identity):
    manager = owner.action_manager
    pin = _document_context(owner)
    graph = pin[1]
    if graph is None or not owner._direct_model_allowed():
        return False
    feature = graph.feature_step(identity)
    if feature is None or feature.kind not in POSITIONABLE_DRAWING_VIEWS or identity not in graph.results:
        return False
    snapshot = graph.to_data()
    parent_id = feature.input_id
    original = graph.results[identity]
    tr = _translate(owner)
    dialog = None

    def verify():
        if (owner.action_manager is not manager or not all(a is b for a, b in zip(
                pin, _document_context(owner), strict=True)) or graph.to_data() != snapshot):
            raise ValueError('The drawing changed. Reopen this command.')

    def prepare(args):
        verify()
        if args == feature.parameters:
            return None, original
        candidate = graph.replacing(replace(feature, parameters=args))
        if identity not in candidate.results or candidate.blocked.keys() & graph.results.keys():
            raise ValueError('This placement would invalidate a drawing view or annotation.')
        validate_drawing_sheet(candidate, parent_id)
        return candidate, candidate.results[identity]

    try:
        peers = _peer_views(validate_drawing_sheet(graph, parent_id), original)
        dialog = DrawingViewPositionDialog(owner, feature, original, peers, prepare, tr)
        if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
            return False
        verify()
        if not owner._direct_model_allowed():
            return False
        manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True)
        owner.report_status(tr('Drawing view moved on the sheet.'))
        return True
    except (RuntimeError, ValueError) as exc:
        owner.report_status(tr(str(exc)))
        return False
    finally:
        if dialog is not None:
            dialog.deleteLater()
