"""Validated New Body settings for an exact planar surface."""

from PySide6 import QtCore, QtWidgets

from UI.model.document_units import LENGTH_UNITS, length_expression


class ThickenSurfaceDialog(QtWidgets.QDialog):
    def __init__(self, build_candidate, unit, source_name, initial, symmetric, parent=None, *, translate=None):
        super().__init__(parent)
        text = translate or (lambda value: value)
        self.build_candidate = build_candidate
        self.candidate = None
        self.unit = unit
        self.setWindowTitle(text('Thicken Surface'))
        form = QtWidgets.QFormLayout(self)
        source = QtWidgets.QLabel(source_name)
        source.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(text('Source'), source)
        self.direction = QtWidgets.QComboBox()
        self.direction.addItem(text('One Side (signed)'), False)
        self.direction.addItem(text('Symmetric (total thickness)'), True)
        self.direction.setCurrentIndex(int(symmetric))
        form.addRow(text('Direction'), self.direction)
        self.thickness = QtWidgets.QLineEdit()
        try:
            value = f'{float(initial) / LENGTH_UNITS[unit]:.12g}'
        except (TypeError, ValueError):
            value = str(initial)
        self.thickness.setText(value)
        self.thickness.selectAll()
        form.addRow(f"{text('Thickness')} ({unit})", self.thickness)
        form.addRow(text('Operation'), QtWidgets.QLabel(text('New Body')))
        for message in (
            'A negative one-sided thickness reverses the direction.',
            'Only planar surfaces and New Body are supported. The source surface stays unchanged.',
        ):
            label = QtWidgets.QLabel(text(message))
            label.setWordWrap(True)
            form.addRow(label)
        self.message = QtWidgets.QLabel()
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.setWordWrap(True)
        form.addRow(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)
        self.resize(470, self.sizeHint().height())

    def accept(self):
        raw = self.thickness.text().strip()
        try:
            float(raw.replace(',', '.'))
            raw = raw.replace(',', '.')
        except ValueError:
            pass
        try:
            self.candidate = self.build_candidate(length_expression(raw, self.unit), self.direction.currentData())
        except (ValueError, RuntimeError) as exc:
            self.message.setText(str(exc))
            return
        super().accept()
