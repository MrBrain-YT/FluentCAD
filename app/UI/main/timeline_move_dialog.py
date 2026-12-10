"""XYZ move of the solid at the read-only Timeline marker."""
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.model.timeline_move import insert_timeline_move


class TimelineMoveDialog(QtWidgets.QDialog):
    def __init__(self, preview, step, unit):
        super().__init__()
        self.setWindowTitle('Move at Marker')
        self.preview = preview
        self.step = step
        self.candidate = None
        self.start = tuple(preview.actor.GetPosition())
        self.offset = []
        layout = QtWidgets.QVBoxLayout(self)
        hint = QtWidgets.QLabel('Move the body at this history step. Later operations are rebuilt before applying.')
        hint.setWordWrap(True)
        layout.addWidget(hint)
        form = QtWidgets.QFormLayout()
        for axis in 'XYZ':
            field = ExpressionSpinBox()
            field.setRange(-1.e6, 1.e6)
            field.setDecimals(5)
            field.set_length_unit(unit)
            field.setKeyboardTracking(False)
            field.setAccessibleName(f'Translation {axis}')
            field.valueChanged.connect(self.update_preview)
            form.addRow(axis, field)
            self.offset.append(field)
        layout.addLayout(form)
        self.issue = QtWidgets.QLabel()
        self.issue.setTextFormat(QtCore.Qt.PlainText)
        self.issue.setWordWrap(True)
        self.issue.hide()
        layout.addWidget(self.issue)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.update_preview()

    def translation(self):
        return tuple(field.value() for field in self.offset)

    def update_preview(self):
        translation = self.translation()
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(any(translation))
        self.issue.hide()
        self.preview.actor.SetPosition(tuple(a + b for a, b in zip(self.start, translation)))
        self.preview.plotter.reset_camera_clipping_range()
        self.preview.plotter.render()

    def reset_preview(self):
        self.preview.actor.SetPosition(self.start)
        self.preview.plotter.reset_camera_clipping_range()
        self.preview.plotter.render()

    def accept(self):
        for field in self.offset:
            field.interpretText()
        try:
            self.candidate = insert_timeline_move(self.preview.graph, self.step, self.translation())
        except (ValueError, RuntimeError) as exc:
            self.issue.setText(str(exc))
            self.issue.show()
            return
        super().accept()
