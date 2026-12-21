"""Positioning settings and source units for mesh import."""
from PySide6 import QtCore, QtWidgets

from UI.model.document_units import LENGTH_UNITS


class MeshImportDialog(QtWidgets.QDialog):
    def __init__(self, unit, parent=None, *, translate=None, use_file_units=False, destination=None):
        super().__init__(parent)
        text = translate or (lambda value: value)
        self.setWindowTitle(text('Insert Mesh'))
        layout = QtWidgets.QFormLayout(self)
        if destination is not None:
            owner = QtWidgets.QLabel(destination, self)
            owner.setObjectName('insert-mesh-component-destination')
            owner.setTextFormat(QtCore.Qt.PlainText)
            owner.setWordWrap(True)
            layout.addRow(text('Active component'), owner)
        self.units = QtWidgets.QComboBox()
        if use_file_units:
            self.units.addItem(text('From 3MF file'), None)
            self.units.setEnabled(False)
        else:
            for value in LENGTH_UNITS:
                self.units.addItem(value, value)
            self.units.setCurrentIndex(max(0, self.units.findData(unit)))
        layout.addRow(text('Mesh source units'), self.units)
        self.center = QtWidgets.QComboBox()
        self.center.addItem(text('Keep source position'), 'source')
        self.center.addItem(text('Center in XY'), 'xy')
        self.center.addItem(text('Center at origin (XYZ)'), 'xyz')
        self.ground = QtWidgets.QCheckBox(text('Move to Ground (Z = 0)'))
        self.ground.setToolTip(text('When enabled, the bottom is placed at Z = 0 regardless of centering.'))
        layout.addRow(text('Mesh placement'), self.center)
        layout.addRow(self.ground)
        note = QtWidgets.QLabel(text('Center and Ground use the active component’s local axes.' if destination is not None
                                    else 'Inserted as a separate mesh, not a solid body.'))
        note.setWordWrap(True)
        layout.addRow(note)
        self.group_colors = None
        if use_file_units:
            self.group_colors = QtWidgets.QCheckBox(text('Use flat 3MF colors or materials as face groups'))
            self.group_colors.setObjectName('insert-mesh-3mf-face-groups')
            self.group_colors.setChecked(True)
            layout.addRow(self.group_colors)
            limit = QtWidgets.QLabel(text('Gradients, textures, and printer settings are not imported.'))
            limit.setWordWrap(True)
            layout.addRow(limit)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def options(self):
        result = {'units': self.units.currentData(), 'center': self.center.currentData(), 'ground': self.ground.isChecked()}
        if self.group_colors is not None:
            result['group_colors'] = self.group_colors.isChecked()
        return result
