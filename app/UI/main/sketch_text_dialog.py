"""Editable sketch text, including an exact local frame preview."""
from copy import deepcopy
from uuid import uuid4

import build123d as cad
from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_text_frame import FRAME_ALIGNMENT_OPTIONS, text_frame_alignment, text_frame_size


class SketchTextDialog(QtWidgets.QDialog):
    def __init__(self, manager, parent=None, *, index=None, path=None, frame=False):
        super().__init__(parent)
        self.manager = manager
        self.graph = manager.history_edit_graph
        self.feature_id = manager.history_edit_id
        self.index = index
        self.candidate = None
        self.frame_actors = []
        feature = next(item for item in self.graph.features if item.id == self.feature_id)
        self.parameters = feature.parameters
        saved = self.parameters['entities'][index] if index is not None else {}
        self.was_framed = 'frame' in saved
        self.saved_alignment = saved.get('frame_alignment')
        self.original_alignment = text_frame_alignment(saved.get('frame_alignment', {}))
        self.setWindowTitle('Edit Sketch Text' if index is not None else 'Text on Path' if path
                            else 'Text Frame' if frame else 'Sketch Text')
        stored_center = saved.get('center')
        self.center = stored_center if isinstance(stored_center, str) else f'Text.{uuid4().hex[:8]}'
        state = self.graph.results[self.feature_id].constraint_status
        if isinstance(stored_center, str):
            raw_anchor = self.parameters.get('points', {}).get(self.center, [0., 0.])
            point = state.points.get(self.center, raw_anchor) if state is not None else raw_anchor
        else:
            raw_anchor = point = stored_center if isinstance(stored_center, list) else [0., 0.]
        if path is None and 'curve' in saved:
            path = saved['curve'], saved.get('segment', 0)
        self.path = path
        self.variables = self.graph.values_for(self.feature_id)
        self._initial_values = {}
        layout = QtWidgets.QFormLayout(self)
        self.text = QtWidgets.QLineEdit(saved.get('text', 'Text'))
        self.text.setMaxLength(256)
        self.font = QtWidgets.QFontComboBox()
        preferred = saved.get('font')
        if preferred is None and frame:
            preferred = QtGui.QFontInfo(self.font.currentFont()).family()
        if preferred:
            # A QFont request can resolve an installed name to an alias without
            # selecting the corresponding row. Prefer the real family item.
            row = self.font.findText(preferred, QtCore.Qt.MatchFixedString)
            if row >= 0:
                self.font.setCurrentIndex(row)
            else:
                self.font.setCurrentFont(QtGui.QFont(preferred))
        self._initial_font = self._font_family()
        self._saved_font = saved.get('font', self._initial_font)
        self._font_activated = False
        self.font.activated.connect(self._activate_font)
        layout.addRow('Text', self.text)
        layout.addRow('Font', self.font)
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(140)
        self.timer.timeout.connect(self.update_preview)
        self.text.textChanged.connect(lambda: self.timer.start())
        self.font.currentFontChanged.connect(lambda: self.timer.start())
        self.font.currentTextChanged.connect(lambda: self.timer.start())

        def number(label, raw, limits, length=False, displayed=None):
            field = ExpressionSpinBox()
            field.setAccessibleName(label)
            field.setRange(*limits)
            field.setDecimals(6)
            field.setKeyboardTracking(False)
            if length:
                field.set_length_unit(manager.document_units)
            resolved = evaluate_expression(str(raw), self.variables)
            shown = evaluate_expression(displayed, self.variables) if isinstance(displayed, str) else displayed
            if shown is None or abs(float(shown) - resolved) <= 1.e-10:
                field.load_parameter(raw, self.variables)
            else:
                field.load_parameter(float(shown), self.variables)
            self._initial_values[field] = raw, field.value(), field.stored_expression()
            layout.addRow(label, field)
            field.valueChanged.connect(lambda: self.timer.start())
            return field

        self.size = number('Height', saved.get('size', 5.), (.001, 100000.), True)
        self.angle = number('Rotation', saved.get('rotation', 0.), (-360., 360.))
        if self.path is None:
            self.frame_toggle = QtWidgets.QCheckBox('Text Frame')
            self.frame_toggle.setChecked(frame or self.was_framed)
            layout.addRow(self.frame_toggle)
            self.x = number('Position X', raw_anchor[0], (-1e6, 1e6), True, displayed=point[0])
            self.y = number('Position Y', raw_anchor[1], (-1e6, 1e6), True, displayed=point[1])
            width, height = saved.get('frame', (40., 12.))
            self.frame_width = number('Frame width', width, (.001, 1e6), True)
            self.frame_height = number('Frame height', height, (.001, 1e6), True)
            self.frame_alignment = {}
            for (axis, options), current in zip(FRAME_ALIGNMENT_OPTIONS.items(), self.original_alignment):
                select = QtWidgets.QComboBox()
                caption = f'{axis.title()} alignment'
                select.setAccessibleName(caption)
                for option in options:
                    select.addItem(option.title(), option)
                select.setCurrentIndex(select.findData(current))
                select.currentIndexChanged.connect(lambda: self.timer.start())
                self.frame_alignment[axis] = select
                layout.addRow(caption, select)
            self.frame_note = QtWidgets.QLabel('One line. The font and height are kept; text that does not fit is rejected.')
            self.frame_note.setWordWrap(True)
            layout.addRow(self.frame_note)

            def frame_changed():
                enabled = self.frame_toggle.isChecked()
                for field in (self.frame_width, self.frame_height, *self.frame_alignment.values()):
                    field.setEnabled(enabled)
                self.frame_note.setVisible(enabled)
                for field, axis in ((self.x, 'X'), (self.y, 'Y')):
                    label = f'Lower-left {axis}' if enabled else f'Position {axis}'
                    layout.labelForField(field).setText(label)
                    field.setAccessibleName(label)
                self.timer.start()

            self.frame_toggle.toggled.connect(frame_changed)
            frame_changed()
        else:
            self.frame_toggle = None
            self.position = number('Position on path (%)', float(saved.get('path_position', 0)) * 100., (0., 100.))
        self.construction = bool(saved.get('construction', False))
        self.error = QtWidgets.QLabel()
        self.error.setTextFormat(QtCore.Qt.PlainText)
        self.error.setWordWrap(True)
        layout.addRow(self.error)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addRow(self.buttons)
        self.finished.connect(self.finish_preview)
        self.update_preview()

    def _font_family(self):
        # Qt's currentFont can carry a platform alias; the actual family name
        # selected from the native list is what the sketch stores and rebuilds.
        return self.font.currentText().strip() or self.font.currentFont().family()

    def _activate_font(self, _index):
        self._font_activated = True
        self.timer.start()

    def _authored(self, field):
        raw, initial, expression = self._initial_values[field]
        if field.value() == initial and field.stored_expression() == expression:
            return raw
        return field.stored_expression() or field.value()

    def _clear_frame(self):
        for actor in self.frame_actors:
            self.manager.plotter.remove_actor(actor, render=False)
        self.frame_actors.clear()

    def _show_frame(self, graph, valid):
        if self.frame_toggle is None or not self.frame_toggle.isChecked():
            return
        sketch = graph.results[self.feature_id]
        state = sketch.constraint_status
        width, height = text_frame_size([self.frame_width.value(), self.frame_height.value()])
        anchor = (state.points[self.center] if state is not None and valid and self.center in state.points
                  else (self.x.value(), self.y.value()))
        if valid:
            feature = next(item for item in graph.features if item.id == self.feature_id)
            index = len(feature.parameters['entities']) - 1 if self.index is None else self.index
            width, height = text_frame_size(feature.parameters['entities'][index]['frame'],
                                            lambda value: evaluate_expression(str(value), self.variables))
        x, y = anchor
        corners = [sketch.plane.from_local_coords((x + u, y + v, 0.))
                   for u, v in ((0., 0.), (width, 0.), (width, height), (0., height))]
        for start, end in zip(corners, (*corners[1:], corners[0])):
            edge = cad.Edge.make_line(start, end)
            self.frame_actors.append(self.manager.draw_sketch_edge(edge, '#6c82a8' if valid else '#bb5650', 1, pickable=False))
        self.manager.plotter.render()

    def update_preview(self):
        self.timer.stop()
        self._clear_frame()
        if self.manager.history_edit_graph is not self.graph or self.manager.history_edit_id != self.feature_id:
            self.candidate = None
            self.error.setText('The sketch changed. Reopen the text editor.')
            self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
            return
        args = deepcopy(self.parameters)
        font = self._font_family()
        if not self._font_activated and font == self._initial_font:
            font = self._saved_font
        entity = {'type': 'text', 'center': self.center, 'text': self.text.text(), 'size': self._authored(self.size),
                  'font': font, 'rotation': self._authored(self.angle),
                  'construction': self.construction}
        if self.path is None:
            args.setdefault('points', {})[self.center] = [self._authored(self.x), self._authored(self.y)]
            if self.frame_toggle.isChecked():
                entity['frame'] = [self._authored(self.frame_width), self._authored(self.frame_height)]
                options = {axis: field.currentData() for axis, field in self.frame_alignment.items()}
                if self.saved_alignment is not None and text_frame_alignment(options) == self.original_alignment:
                    entity['frame_alignment'] = deepcopy(self.saved_alignment)
                elif alignment := {axis: value for axis, value in options.items() if value != 'center'}:
                    entity['frame_alignment'] = alignment
        else:
            args.setdefault('points', {}).setdefault(self.center, [0, 0])
            entity.update(curve=self.path[0], segment=self.path[1], path_position=self.position.value() / 100)
        if self.index is None:
            args['entities'].append(entity)
        else:
            args['entities'][self.index] = entity
        try:
            candidate = FeatureGraph.from_data(self.graph.to_data(), previous=self.graph)
            candidate.edit(self.feature_id, parameters=args)
            if (candidate.blocked.keys() - self.graph.blocked.keys()
                    or any(issues.keys() - self.graph.link_issues.get(key, {}).keys()
                           for key, issues in candidate.link_issues.items())):
                raise ValueError('This text change would break a dependent feature or projected link.')
            self.manager.render_history_sketch(candidate)
            self._show_frame(candidate, True)
        except (ValueError, RuntimeError) as exc:
            self.candidate = None
            self.error.setText(str(exc))
            self.manager.render_history_sketch()
            self._show_frame(self.graph, False)
        else:
            self.candidate = candidate
            self.error.clear()
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(self.candidate is not None)

    def accept(self):
        for field in self._initial_values:
            if field.isEnabled():
                if not field.hasAcceptableInput():
                    self.error.setText('Enter valid dimensions and position before applying.')
                    return
                field.interpretText()
        self.update_preview()
        if self.candidate is not None:
            super().accept()

    def finish_preview(self, result):
        self.timer.stop()
        self._clear_frame()
        manager = self.manager
        if manager.history_edit_id != self.feature_id:
            return
        if (result == self.DialogCode.Accepted and self.candidate is not None
                and manager.history_edit_graph is self.graph and self.candidate.to_data() != self.graph.to_data()):
            manager.record_sketch_constraint_change(self.candidate)
            manager.history_edit_graph = self.candidate
        manager.render_history_sketch()
