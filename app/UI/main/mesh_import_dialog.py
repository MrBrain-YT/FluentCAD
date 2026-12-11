"""Positioning settings and source units for mesh import."""
from PySide6 import QtWidgets

from UI.model.document_units import LENGTH_UNITS


class MeshImportDialog(QtWidgets.QDialog):
    def __init__(self, unit, parent=None, *, translate=None, use_file_units=False):
        super().__init__(parent)
        text = translate or (lambda value: value)
        self.setWindowTitle(text('Insert Mesh'))
        layout = QtWidgets.QFormLayout(self)
        self.units = QtWidgets.QComboBox()
        if use_file_units:
            self.units.addItem(text('From 3MF file'), None)
            self.units.setEnabled(False)
        else:
            for value in LENGTH_UNITS:
                self.units.addItem(value, value)
            self.units.setCurrentIndex(max(0, self.units.findData(unit)))
        layout.addRow(text('Mesh source units'), self.units)
        self.center = QtWidgets.QCheckBox(text('Center in XY'))
        self.ground = QtWidgets.QCheckBox(text('Move to Ground (Z = 0)'))
        layout.addRow(self.center)
        layout.addRow(self.ground)
        note = QtWidgets.QLabel(text('Inserted as a separate mesh, not a solid body.'))
        note.setWordWrap(True)
        layout.addRow(note)
        if use_file_units:
            limit = QtWidgets.QLabel(text('Only 3MF geometry is imported, not colors or print settings.'))
            limit.setWordWrap(True)
            layout.addRow(limit)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def options(self):
        return {'units': self.units.currentData(), 'center': self.center.isChecked(), 'ground': self.ground.isChecked()}
