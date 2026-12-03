"""Editable sketch text with a live geometry preview."""
from copy import deepcopy
from uuid import uuid4

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.model.feature_graph import FeatureGraph


class SketchTextDialog(QtWidgets.QDialog):
    def __init__(self, manager, parent=None, *, index=None, path=None):
        super().__init__(parent)
        self.manager = manager
        self.graph = manager.history_edit_graph
        self.feature_id = manager.history_edit_id
        self.index = index
        self.path = path
        self.candidate = None
        feature = next(item for item in self.graph.features if item.id == self.feature_id)
        self.parameters = feature.parameters
        self.setWindowTitle('Edit Sketch Text' if index is not None else 'Text on Path' if path else 'Sketch Text')
        saved = self.parameters['entities'][index] if index is not None else {}
        self.center = saved.get('center', f'Text.{uuid4().hex[:8]}')
        state = self.graph.results[self.feature_id].constraint_status
        point = state.points.get(self.center, (0, 0)) if state is not None else (0, 0)
        if path is None and 'curve' in saved:
            path = saved['curve'], saved.get('segment', 0)
        self.path = path
        layout = QtWidgets.QFormLayout(self)
        self.text = QtWidgets.QLineEdit(saved.get('text', 'Text'))
        self.text.setMaxLength(256)
        self.font = QtWidgets.QFontComboBox()
        if 'font' in saved:
            self.font.setCurrentFont(QtGui.QFont(saved['font']))
        layout.addRow('Text', self.text)
        layout.addRow('Font', self.font)
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(140)
        self.timer.timeout.connect(self.update_preview)
        self.text.textChanged.connect(lambda: self.timer.start())
        self.font.currentFontChanged.connect(lambda: self.timer.start())

        def number(label, value, limits, length=False):
            field = ExpressionSpinBox()
            field.setRange(*limits)
            field.setDecimals(3)
            field.setValue(value)
            if length:
                field.set_length_unit(manager.document_units)
            layout.addRow(label, field)
            field.valueChanged.connect(lambda: self.timer.start())
            return field

        self.size = number('Height', float(saved.get('size', 5)), (.001, 100000.), True)
        self.angle = number('Rotation', float(saved.get('rotation', 0)), (-360., 360.))
        if self.path is None:
            self.x = number('Position X', float(point[0]), (-1e6, 1e6), True)
            self.y = number('Position Y', float(point[1]), (-1e6, 1e6), True)
        else:
            self.position = number('Position on path (%)', float(saved.get('path_position', 0)) * 100, (0., 100.))
        self.construction = bool(saved.get('construction', False))
        self.error = QtWidgets.QLabel()
        self.error.setWordWrap(True)
        layout.addRow(self.error)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addRow(self.buttons)
        self.finished.connect(self.finish_preview)
        self.update_preview()

    def update_preview(self):
        self.timer.stop()
        args = deepcopy(self.parameters)
        entity = {'type': 'text', 'center': self.center, 'text': self.text.text(), 'size': self.size.value(),
                  'font': self.font.currentFont().family(), 'rotation': self.angle.value(), 'construction': self.construction}
        if self.path is None:
            args['points'][self.center] = [self.x.value(), self.y.value()]
        else:
            args['points'].setdefault(self.center, [0, 0])
            entity.update(curve=self.path[0], segment=self.path[1], path_position=self.position.value() / 100)
        if self.index is None:
            args['entities'].append(entity)
        else:
            args['entities'][self.index] = entity
        try:
            candidate = FeatureGraph(self.graph.features, self.graph.parameters)
            candidate.edit(self.feature_id, parameters=args)
            self.manager.render_history_sketch(candidate)
        except (ValueError, RuntimeError) as exc:
            self.candidate = None
            self.error.setText(str(exc))
        else:
            self.candidate = candidate
            self.error.clear()
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(self.candidate is not None)

    def accept(self):
        self.update_preview()
        if self.candidate is not None:
            super().accept()

    def finish_preview(self, result):
        self.timer.stop()
        if result == self.DialogCode.Accepted and self.candidate is not None:
            self.manager.history_edit_graph = self.candidate
        self.manager.render_history_sketch()
