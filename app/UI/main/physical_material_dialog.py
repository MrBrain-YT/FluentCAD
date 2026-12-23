"""Edit solid density and optional inherited tint without editing Appearance."""

from PySide6 import QtCore, QtWidgets

from UI.main.material_library_dialog import MaterialBaseColor, MaterialLibraryDialog, material_entry


class PhysicalMaterialDialog(QtWidgets.QDialog):
    def __init__(self, selection_count, current=None, parent=None, *, translate=None, settings=None, run_tool=None, legacy_base=False,
                 component_name=None, preset=None, reviewed_id_count=0):
        super().__init__(parent)
        self.text = translate or (lambda value: value)
        self.material = None
        self.settings = settings
        self.run_tool = run_tool or (lambda dialog: dialog.exec())
        self.setWindowTitle(self.text('Physical Material'))
        form = QtWidgets.QFormLayout(self)
        self.name = QtWidgets.QLineEdit()
        self.name.setMaxLength(80)
        self.density = QtWidgets.QLineEdit()
        self.density.setMaxLength(24)
        initial = preset if preset is not None else current
        if initial is not None:
            self.name.setText(initial['name'])
            self.density.setText(format(initial['density_kg_m3'], '.15g'))
        self.base_color = MaterialBaseColor(initial.get('base_color', '') if initial else '', translate=self.text)
        if settings is not None:
            self.library_button = QtWidgets.QPushButton(self.text('Choose From Library…'))
            self.library_button.setAutoDefault(False)
            self.library_button.clicked.connect(self.choose_from_library)
            form.addRow(self.library_button)
        form.addRow(self.text('Material name'), self.name)
        form.addRow(self.text('Density (kg/m³)'), self.density)
        form.addRow(self.text('Base color'), self.base_color)
        note = QtWidgets.QLabel(self.text('Selected bodies: {count}. Explicit Appearance overrides are preserved.')
                                .format(count=selection_count))
        note.setWordWrap(True)
        note.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(note)
        if component_name is not None:
            component = QtWidgets.QLabel(self.text('Target component: {name}').format(name=component_name))
            component.setWordWrap(True)
            component.setTextFormat(QtCore.Qt.PlainText)
            form.addRow(component)
        if legacy_base:
            conversion = QtWidgets.QLabel(self.text(
                'This model has no body IDs. Applying creates a frozen base with stable IDs. '
                'The solid geometry and old history are retained. Undo restores the old model.'))
            conversion.setWordWrap(True)
            conversion.setTextFormat(QtCore.Qt.PlainText)
            form.addRow(conversion)
        if reviewed_id_count:
            review = QtWidgets.QLabel(self.text(
                'Selected bodies without IDs: {count}. Applying assigns IDs and material together. '
                'Geometry and earlier Timeline features stay unchanged.').format(count=reviewed_id_count))
            review.setObjectName('materialIdentityReview')
            review.setWordWrap(True)
            review.setTextFormat(QtCore.Qt.PlainText)
            form.addRow(review)
        self.error = QtWidgets.QLabel()
        self.error.setTextFormat(QtCore.Qt.PlainText)
        self.error.setWordWrap(True)
        form.addRow(self.error)
        self.buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.remove = None
        if not legacy_base and not reviewed_id_count:
            self.remove = self.buttons.addButton(self.text('Remove Assignment'), QtWidgets.QDialogButtonBox.ActionRole)
            self.remove.clicked.connect(self.clear_assignment)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)
        self.resize(360, self.sizeHint().height())

    def clear_assignment(self):
        self.material = None
        super().accept()

    def choose_from_library(self):
        dialog = MaterialLibraryDialog(self.settings, self, choose=True, translate=self.text, run_tool=self.run_tool)
        try:
            if self.run_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.material is None:
                return False
            self.name.setText(dialog.material['name'])
            self.density.setText(format(dialog.material['density_kg_m3'], '.15g'))
            self.base_color.setText(dialog.material.get('base_color', ''))
            self.error.clear()
            return True
        finally:
            dialog.deleteLater()

    def accept(self):
        try:
            self.material = material_entry(self.name.text(), self.density.text(), self.base_color.text())
        except ValueError as exc:
            self.error.setText(self.text(str(exc)))
            return
        super().accept()
