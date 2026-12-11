"""Edit solid material density without altering its visual appearance."""

from PySide6 import QtCore, QtWidgets

from UI.model.body_material import validate_body_material


class PhysicalMaterialDialog(QtWidgets.QDialog):
    def __init__(self, selection_count, current=None, parent=None, *, translate=None):
        super().__init__(parent)
        self.text = translate or (lambda value: value)
        self.material = None
        self.setWindowTitle(self.text('Physical Material'))
        form = QtWidgets.QFormLayout(self)
        self.name = QtWidgets.QLineEdit()
        self.name.setMaxLength(80)
        self.density = QtWidgets.QLineEdit()
        self.density.setMaxLength(24)
        if current is not None:
            self.name.setText(current['name'])
            self.density.setText(format(current['density_kg_m3'], '.15g'))
        form.addRow(self.text('Material name'), self.name)
        form.addRow(self.text('Density (kg/m³)'), self.density)
        note = QtWidgets.QLabel(self.text('Selected bodies: {count}. Appearance is not changed.')
                                .format(count=selection_count))
        note.setWordWrap(True)
        note.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(note)
        self.error = QtWidgets.QLabel()
        self.error.setTextFormat(QtCore.Qt.PlainText)
        self.error.setWordWrap(True)
        form.addRow(self.error)
        self.buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.remove = self.buttons.addButton(self.text('Remove Assignment'), QtWidgets.QDialogButtonBox.ActionRole)
        self.remove.clicked.connect(self.clear_assignment)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)
        self.resize(360, self.sizeHint().height())

    def clear_assignment(self):
        self.material = None
        super().accept()

    def accept(self):
        try:
            density = float(self.density.text().strip().replace(',', '.'))
        except ValueError:
            self.error.setText(self.text('Enter a positive finite density in kg/m³.'))
            self.density.setFocus()
            return
        try:
            self.material = validate_body_material({'name': self.name.text(), 'density_kg_m3': density})
        except ValueError as exc:
            self.error.setText(self.text(str(exc)))
            return
        super().accept()
