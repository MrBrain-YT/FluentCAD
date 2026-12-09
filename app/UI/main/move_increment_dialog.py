"""Increment settings for distance and angle drag handles."""
from PySide6 import QtWidgets

from UI.model.document_units import LENGTH_UNITS
from UI.model.incremental_move import validate_move_increments


class MoveIncrementDialog(QtWidgets.QDialog):
    def __init__(self, settings, unit, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Set Increments')
        self.scale = LENGTH_UNITS[unit]
        layout = QtWidgets.QVBoxLayout(self)
        help_label = QtWidgets.QLabel('These increments apply to dragging handles, not to values you type.')
        help_label.setWordWrap(True)
        layout.addWidget(help_label)
        form = QtWidgets.QFormLayout()
        layout.addLayout(form)

        self.distance = QtWidgets.QDoubleSpinBox(self)
        self.distance.setDecimals(8)
        self.distance.setRange(.001 / self.scale, 1.e6 / self.scale)
        self.distance.setSuffix(f' {unit}')
        self.distance.setValue(settings['distance_mm'] / self.scale)
        self.distance.setKeyboardTracking(False)
        form.addRow('Move Distance', self.distance)

        self.angle = QtWidgets.QDoubleSpinBox(self)
        self.angle.setDecimals(2)
        self.angle.setRange(.01, 180.)
        self.angle.setSuffix('°')
        self.angle.setValue(settings['angle_deg'])
        self.angle.setKeyboardTracking(False)
        form.addRow('Rotation Angle', self.angle)

        self.activation = QtWidgets.QCheckBox('Incremental Move', self)
        self.activation.setChecked(settings['enabled'])
        layout.addWidget(self.activation)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel,
                                             parent=self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def settings(self):
        # Rounded UI display of the minimum inch value may otherwise undershoot.
        length = max(.001, min(1.e6, round(self.distance.value() * self.scale, 8)))
        return validate_move_increments({'enabled': self.activation.isChecked(), 'distance_mm': length,
                                         'angle_deg': self.angle.value()})
