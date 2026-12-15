"""Edit a named, portable color in the project's appearance palette."""
from PySide6 import QtCore, QtGui, QtWidgets

from UI.model.appearance_finish import FINISH_KEYS, finish_key
from UI.model.appearance_palette import MAX_SWATCH_NAME, edit_appearance_asset, edit_appearance_palette, swatch_index
from UI.model.body_appearance import validate_appearance_color


class AppearanceSwatchDialog(QtWidgets.QDialog):
    def __init__(self, palette, color, name, *, replaces=None, used=False, asset=None, create=False, finish=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Edit Saved Color' if replaces or (asset and not create) else 'Save Color to Design')
        self.palette = palette
        self.replaces = replaces
        self.asset = asset
        self.create_asset = create
        self.edited = None
        self.new_color = None
        self.name = QtWidgets.QLineEdit(name)
        self.name.setMaxLength(MAX_SWATCH_NAME)
        self.name.setAccessibleName('Saved color name')
        self.hex = QtWidgets.QLineEdit(color.upper())
        self.hex.setMaxLength(7)
        self.hex.setAccessibleName('Saved color in hexadecimal')
        pick = QtWidgets.QPushButton('Choose…')
        pick.setAccessibleName('Choose saved color')
        pick.clicked.connect(self._choose_color)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.hex, 1)
        row.addWidget(pick)
        form = QtWidgets.QFormLayout()
        form.addRow('Name:', self.name)
        form.addRow('Color:', row)
        self.finish_enabled = QtWidgets.QCheckBox('Customize Surface Finish')
        self.roughness = QtWidgets.QSpinBox()
        self.metalness = QtWidgets.QSpinBox()
        if asset:
            index = swatch_index(palette, asset)
            initial = palette[index].get('finish') if index is not None else finish
            self.finish_enabled.setChecked(initial is not None)
            form.addRow(self.finish_enabled)
            for caption, description, spin, value in zip(
                    ('Roughness:', 'Metalness:'),
                    ('Lower values give sharper highlights.',
                     'Higher values make the surface reflect light like metal.'),
                    (self.roughness, self.metalness), finish_key(initial)):
                spin.setRange(0, 100)
                spin.setSuffix(' %')
                spin.setValue(value)
                spin.setAccessibleName(caption[:-1])
                spin.setToolTip(description)
                spin.setEnabled(initial is not None)
                form.addRow(caption, spin)
                spin.valueChanged.connect(self._refresh)
            self.finish_enabled.toggled.connect(self._toggle_finish)
        else:
            for control in (self.finish_enabled, self.roughness, self.metalness):
                control.hide()
        self.update_bodies = QtWidgets.QCheckBox('Also update bodies and faces using the previous color')
        self.update_bodies.setVisible(bool(replaces and used))
        self.update_bodies.setEnabled(False)
        self.error = QtWidgets.QLabel()
        self.error.setTextFormat(QtCore.Qt.PlainText)
        self.error.setWordWrap(True)
        self.error.setAccessibleName('Saved color validation')
        self.error.hide()
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.update_bodies)
        if asset and not create:
            info = QtWidgets.QLabel('Only bodies and faces linked to this swatch will change.')
            info.setWordWrap(True)
            layout.addWidget(info)
        layout.addWidget(self.error)
        layout.addWidget(self.buttons)
        self.name.textChanged.connect(self._refresh)
        self.hex.textChanged.connect(self._refresh)
        self.name.selectAll()
        self.name.setFocus()
        self._refresh()

    def _choose_color(self):
        current = QtGui.QColor(self.hex.text())
        color = QtWidgets.QColorDialog.getColor(current if current.isValid() else QtGui.QColor('gray'),
                                                self, 'Custom Appearance')
        if color.isValid():
            self.hex.setText(color.name().upper())

    def _toggle_finish(self, enabled):
        self.roughness.setEnabled(enabled)
        self.metalness.setEnabled(enabled)
        self._refresh()

    def _refresh(self):
        try:
            if self.asset:
                self.edited = edit_appearance_asset(self.palette, self.asset, self.name.text(),
                                                    self.hex.text(), create=self.create_asset,
                                                    finish=(dict(zip(FINISH_KEYS, (self.roughness.value(),
                                                                                  self.metalness.value())))
                                                            if self.finish_enabled.isChecked() else None))
            else:
                self.edited = edit_appearance_palette(self.palette, self.name.text(), self.hex.text(),
                                                      replaces=self.replaces)
            self.new_color = validate_appearance_color(self.hex.text())
            error = ''
        except ValueError as exc:
            self.edited = self.new_color = None
            error = str(exc)
        self.error.setText(error)
        self.error.setVisible(bool(error))
        self.update_bodies.setEnabled(bool(self.new_color and self.new_color != self.replaces))
        self.buttons.button(QtWidgets.QDialogButtonBox.Save).setEnabled(self.edited is not None)

    def accept(self):
        if self.edited is not None:
            super().accept()
