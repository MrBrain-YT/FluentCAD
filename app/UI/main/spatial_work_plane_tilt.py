"""Small, collapsed palette control for the next 3D drawing frame."""
from PySide6 import QtCore, QtWidgets

from UI.model.document_units import canonical_sketch_input
from UI.model.expressions import evaluate_expression


class SpatialWorkPlaneTilt(QtWidgets.QWidget):
    submitted = QtCore.Signal()
    cleared = QtCore.Signal()

    def __init__(self, translate=str):
        super().__init__()
        self.translate = translate
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.toggle = QtWidgets.QToolButton()
        self.toggle.setObjectName('spatialWorkPlaneTiltToggle')
        self.toggle.setText(translate('Next work plane angle'))
        self.toggle.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.toggle.setArrowType(QtCore.Qt.RightArrow)
        self.toggle.setCheckable(True)
        self.toggle.setToolTip(translate('Rotate the next drawing frame about a local axis without moving the camera.'))
        layout.addWidget(self.toggle)
        self.fields = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(self.fields)
        form.setContentsMargins(0, 0, 0, 0)
        self.axis = QtWidgets.QComboBox()
        self.axis.setObjectName('spatialWorkPlaneTiltAxis')
        self.axis.setAccessibleName(translate('Work plane rotation axis'))
        for index, name in enumerate('XYZ'):
            self.axis.addItem(name, index)
        form.addRow(translate('Local rotation axis'), self.axis)
        self.angle = QtWidgets.QLineEdit('0')
        self.angle.setObjectName('spatialWorkPlaneTiltAngle')
        self.angle.setAccessibleName(translate('Work plane angle'))
        self.angle.setToolTip(translate('Enter degrees, radians, or a formula. Typed XYZ coordinates stay in the sketch frame.'))
        self.angle.setMaxLength(1024)
        self.angle.returnPressed.connect(self.submitted.emit)
        form.addRow(translate('Angle'), self.angle)
        buttons = QtWidgets.QHBoxLayout()
        self.apply = QtWidgets.QPushButton(translate('Set Angle'))
        self.apply.setObjectName('applySpatialWorkPlaneTilt')
        self.apply.clicked.connect(lambda _checked=False: self.submitted.emit())
        self.reset = QtWidgets.QPushButton(translate('Reset Angle'))
        self.reset.setObjectName('resetSpatialWorkPlaneTilt')
        self.reset.clicked.connect(lambda _checked=False: self.cleared.emit())
        buttons.addWidget(self.apply)
        buttons.addWidget(self.reset)
        form.addRow(buttons)
        layout.addWidget(self.fields)
        self.fields.hide()
        self.toggle.toggled.connect(self._visibility)

    def _visibility(self, opened):
        self.toggle.setArrowType(QtCore.Qt.DownArrow if opened else QtCore.Qt.RightArrow)
        self.fields.setVisible(opened)

    def resolve(self, variables):
        source = self.angle.text()
        if len(source) > 256:
            raise ValueError('Enter an arithmetic expression of at most 256 characters.')
        return self.axis.currentData(), evaluate_expression(canonical_sketch_input(source), variables, expected='angle')

    def invalidate(self):
        self.angle.setProperty('invalid', True)
        self.angle.setFocus()
        self.angle.selectAll()

    def clear(self):
        self.angle.setText('0')
        self.angle.setProperty('invalid', False)
