"""Edit a sketch dimension while previewing the rebuilt sketch."""
from PySide6 import QtCore, QtWidgets

from UI.model.sketch_dimensions import ANGULAR_DIMENSIONS, DIMENSION_NAMES
from UI.model.document_units import LENGTH_UNITS, length_expression


def edit_sketch_dimension(parent, dimension, preview, exec_dialog=None, *, unit='mm'):
    dialog = QtWidgets.QDialog(parent)
    dialog.setWindowTitle(DIMENSION_NAMES[dimension['kind']])
    layout = QtWidgets.QVBoxLayout(dialog)
    angular = dimension['kind'] in ANGULAR_DIMENSIONS
    initial = dimension['value']
    if not angular and unit != 'mm' and isinstance(initial, (int, float)):
        initial = f'{initial / LENGTH_UNITS[unit]:.12g}'
    field = QtWidgets.QLineEdit(str(initial), dialog)
    field.setMaxLength(256)
    label = QtWidgets.QLabel('Value in degrees' if angular else f'Value in {unit}', dialog)
    label.setBuddy(field)
    reference = QtWidgets.QCheckBox('Reference dimension', dialog)
    original_reference = dimension.get('driven', False)
    original_name = dimension.get('parameter_name', '')
    reference.setChecked(original_reference)
    field.setReadOnly(original_reference)
    name = QtWidgets.QLineEdit(original_name, dialog)
    name.setPlaceholderText('Parameter name (optional)')
    name.setAccessibleName('Reference parameter name')
    name.setMaxLength(64)
    name.setVisible(original_reference)
    error = QtWidgets.QLabel(dialog)
    error.setWordWrap(True)
    error.hide()
    buttons = QtWidgets.QDialogButtonBox(
        QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel, dialog)
    ok = buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok)
    layout.addWidget(label)
    layout.addWidget(field)
    layout.addWidget(reference)
    layout.addWidget(name)
    layout.addWidget(error)
    layout.addWidget(buttons)
    dialog.setMinimumWidth(270)
    timer = QtCore.QTimer(dialog)
    timer.setSingleShot(True)
    timer.setInterval(220)
    candidate = None

    def update():
        nonlocal candidate
        timer.stop()
        try:
            text = field.text()
            if not angular and not (isinstance(dimension['value'], str) and text == initial):
                text = length_expression(text, unit)
            options = {}
            if reference.isChecked() != original_reference:
                options['driven'] = reference.isChecked()
            if reference.isChecked() and name.text() != original_name:
                options['parameter_name'] = name.text()
            candidate = preview(text, **options)
        except (ValueError, RuntimeError) as exc:
            candidate = None
            error.setText(str(exc))
        else:
            error.clear()
        error.setVisible(candidate is None)
        ok.setEnabled(candidate is not None)

    def accept():
        update()
        if candidate is not None:
            dialog.accept()

    timer.timeout.connect(update)
    reference.toggled.connect(field.setReadOnly)
    reference.toggled.connect(name.setVisible)
    reference.toggled.connect(update)
    field.textChanged.connect(lambda: timer.start())
    name.textChanged.connect(lambda: timer.start())
    field.returnPressed.connect(accept)
    name.returnPressed.connect(accept)
    buttons.accepted.connect(accept)
    buttons.rejected.connect(dialog.reject)
    field.selectAll()
    field.setFocus()
    update()
    if exec_dialog is None:
        result = dialog.exec()
    else:
        QtCore.QTimer.singleShot(0, field, field.setFocus)
        result = exec_dialog(dialog)
    return candidate if result == QtWidgets.QDialog.DialogCode.Accepted else None
