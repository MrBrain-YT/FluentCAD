"""Validated New Body or single-target Cut from an exact planar surface."""

from PySide6 import QtCore, QtWidgets

from UI.model.document_units import LENGTH_UNITS, length_expression


class ThickenSurfaceDialog(QtWidgets.QDialog):
    def __init__(self, build_candidate, unit, source_name, initial, symmetric, parent=None, *,
                 translate=None, targets=(), operation='new_body', target_body=None):
        super().__init__(parent)
        text = translate or (lambda value: value)
        self.text = text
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
        self.operation = QtWidgets.QComboBox()
        self.operation.addItem(text('New Body'), 'new_body')
        if targets:
            self.operation.addItem(text('Cut'), 'cut')
        self.operation.setCurrentIndex(max(0, self.operation.findData(operation)))
        form.addRow(text('Operation'), self.operation)
        self.target = QtWidgets.QComboBox()
        self.target.addItem(text('Select one solid'), None)
        for identity, name in targets:
            self.target.addItem(name, identity)
        self.target.setCurrentIndex(max(0, self.target.findData(target_body)))
        form.addRow(text('Target Body'), self.target)
        cut_index = self.operation.findData('cut')
        self.target.setEnabled(cut_index >= 0 and self.operation.currentIndex() == cut_index)
        if cut_index >= 0:
            # Bind the actual widgets, not a dynamically registered dialog
            # slot which may outlive a modal Qt wrapper between invocations.
            self.operation.currentIndexChanged.connect(
                lambda index, widget=self.target, choice=cut_index: widget.setEnabled(index == choice))
        for message in (
            'A negative one-sided thickness reverses the direction.',
            'The source surface stays unchanged. Cut affects one solid and must leave it in one piece.',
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
        operation = self.operation.currentData()
        target = self.target.currentData() if operation == 'cut' else None
        if operation == 'cut' and target is None:
            self.message.setText(self.text('Choose one solid target for Thicken Cut.'))
            return
        try:
            self.candidate = self.build_candidate(length_expression(raw, self.unit), self.direction.currentData(),
                                                  operation, target)
        except (ValueError, RuntimeError) as exc:
            self.message.setText(str(exc))
            return
        super().accept()
