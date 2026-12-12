"""Preview exact mesh section linework without editing the source mesh."""
import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from UI.model.document_units import LENGTH_UNITS


class MeshSectionDisplay(QtWidgets.QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.paths = ()
        self.setMinimumSize(320, 180)

    def paintEvent(self, event):
        paint = QtGui.QPainter(self)
        try:
            area = QtCore.QRectF(self.rect()).adjusted(10, 10, -10, -10)
            paint.fillRect(self.rect(), self.palette().color(QtGui.QPalette.Base))
            if not self.paths or area.isEmpty():
                return
            coords = np.vstack(self.paths)
            low, high = coords.min(axis=0), coords.max(axis=0)
            span = np.maximum(high - low, 1.e-12)
            scale = min(area.width() / span[0], area.height() / span[1])
            mid = (low + high) / 2.
            paint.setRenderHint(QtGui.QPainter.Antialiasing)
            paint.setPen(QtGui.QPen(QtGui.QColor('#de8c30'), 2.))
            for chain in self.paths:
                line = QtGui.QPolygonF([QtCore.QPointF(area.center().x() + scale * (x - mid[0]),
                                                      area.center().y() - scale * (y - mid[1]))
                                        for x, y in chain])
                paint.drawPolyline(line)
        finally:
            paint.end()


class MeshSectionDialog(QtWidgets.QDialog):
    def __init__(self, parent, mesh, unit, text, calculate):
        super().__init__(parent)
        self.factor = LENGTH_UNITS[unit]
        self.calculate = calculate
        self.text = text
        self.preview_options = None
        self.paths = None
        self.setWindowTitle(text('Create Mesh Section Sketch'))
        layout = QtWidgets.QVBoxLayout(self)
        name = QtWidgets.QLabel(mesh.name)
        name.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(name)
        form = QtWidgets.QFormLayout()
        self.plane = QtWidgets.QComboBox()
        self.plane.addItems(('XY', 'XZ', 'YZ'))
        form.addRow(text('Section plane'), self.plane)
        self.offset = QtWidgets.QDoubleSpinBox()
        self.offset.setDecimals(6)
        self.offset.setRange(-1.e9 / self.factor, 1.e9 / self.factor)
        self.offset.setSuffix(' ' + unit)
        self.offset.setKeyboardTracking(False)
        z = mesh.geometry.points[:, 2]
        self.offset.setValue(float(z.min() + (z.max() - z.min()) / 2.) / self.factor)
        form.addRow(text('Offset'), self.offset)
        layout.addLayout(form)
        self.view = MeshSectionDisplay(self)
        self.view.setAccessibleName(text('Mesh section preview'))
        layout.addWidget(self.view)
        self.status = QtWidgets.QLabel(text('Create independent construction lines. The source mesh stays unchanged.'))
        self.status.setWordWrap(True)
        self.status.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.status)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        for button, label in ((QtWidgets.QDialogButtonBox.Ok, 'OK'), (QtWidgets.QDialogButtonBox.Cancel, 'Cancel')):
            self.buttons.button(button).setText(text(label))
        preview = self.buttons.addButton(text('Preview'), QtWidgets.QDialogButtonBox.ActionRole)
        preview.clicked.connect(self.preview)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.plane.currentIndexChanged.connect(self.invalidate)
        self.offset.valueChanged.connect(self.invalidate)
        layout.addWidget(self.buttons)

    def options(self):
        return self.plane.currentText(), self.offset.value() * self.factor

    def invalidate(self, *_):
        self.paths = None
        self.preview_options = None
        self.view.paths = ()
        self.view.update()
        self.status.setText(self.text('Create independent construction lines. The source mesh stays unchanged.'))

    def preview(self):
        self.invalidate()
        options = self.options()
        try:
            result = self.calculate(options)
        except (ValueError, RuntimeError) as error:
            self.status.setText(self.text(str(error)))
            return
        if result is not None and self.options() == options:
            self.preview_options, self.paths = options, result
            self.view.paths = result
            self.view.update()
            self.status.setText(self.text('{count} section contours').format(count=len(result)))
