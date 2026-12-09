"""A small live-preview editor for the intensity of occluded CAD edges."""
from PySide6 import QtCore, QtWidgets

from UI.model.display_styles import DEFAULT_EDGE_STRENGTH


class HiddenEdgeDialog(QtWidgets.QDialog):
    preview = QtCore.Signal(int)

    def __init__(self, value, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Hidden Edge Dimming')
        layout = QtWidgets.QVBoxLayout(self)
        help_text = QtWidgets.QLabel(
            'Control the strength of edges behind a surface. This only affects styles that show hidden edges.')
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        row = QtWidgets.QHBoxLayout()
        self.slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.slider.setRange(0, 100)
        self.slider.setPageStep(10)
        self.slider.setAccessibleName('Hidden edge strength')
        self.slider.setValue(value)
        self.spin = QtWidgets.QSpinBox()
        self.spin.setRange(0, 100)
        self.spin.setSuffix('%')
        self.spin.setAccessibleName('Hidden edge strength in percent')
        self.spin.setValue(value)
        self.slider.valueChanged.connect(self._set_strength)
        self.spin.valueChanged.connect(self.slider.setValue)
        row.addWidget(self.slider, 1)
        row.addWidget(self.spin)
        layout.addLayout(row)
        labels = QtWidgets.QHBoxLayout()
        labels.addWidget(QtWidgets.QLabel('Invisible'))
        labels.addStretch(1)
        labels.addWidget(QtWidgets.QLabel('Full strength'))
        layout.addLayout(labels)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok |
                                             QtWidgets.QDialogButtonBox.Cancel |
                                             QtWidgets.QDialogButtonBox.RestoreDefaults)
        buttons.button(QtWidgets.QDialogButtonBox.RestoreDefaults).clicked.connect(
            lambda: self.slider.setValue(DEFAULT_EDGE_STRENGTH))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(360, self.sizeHint().height())

    @property
    def value(self):
        return self.slider.value()

    def _set_strength(self, value):
        with QtCore.QSignalBlocker(self.spin):
            self.spin.setValue(value)
        self.preview.emit(value)
