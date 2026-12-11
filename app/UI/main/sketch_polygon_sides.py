"""Small nonmodal polygon count field on the sketch canvas."""
import sys

from PySide6 import QtCore, QtWidgets

from UI.model.tools.StraightShape import POLYGON_KINDS


class SketchPolygonSides(QtWidgets.QFrame):
    def __init__(self, view):
        super().__init__(view)
        self.setObjectName('sketchPolygonSides')
        if sys.platform == 'win32':
            self.setAttribute(QtCore.Qt.WA_DontCreateNativeAncestors)
            self.setAttribute(QtCore.Qt.WA_NativeWindow)
        self.setAutoFillBackground(True)
        self.setFrameShape(QtWidgets.QFrame.StyledPanel)
        self.view, self.tool = view, None
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(8, 4, 8, 4)
        self.label = QtWidgets.QLabel('Sides', self)
        self.spin = QtWidgets.QSpinBox(self)
        self.spin.setRange(3, 128)
        self.spin.setAccessibleName('Number of polygon sides')
        self.label.setBuddy(self.spin)
        row.addWidget(self.label)
        row.addWidget(self.spin)
        self.spin.valueChanged.connect(self.change_sides)
        # No autofocus: picking the center stays available immediately.
        view.installEventFilter(self)
        self.hide()

    def set_tool(self, tool):
        active = getattr(tool, 'kind', None) in POLYGON_KINDS and getattr(tool, 'is_drawing', False)
        tool = tool if active else None
        if tool is self.tool:
            return
        self.tool = tool
        if tool is None:
            move_focus = self.spin.hasFocus()
            self.hide()
            if move_focus:
                self.view.setFocus()
            return
        with QtCore.QSignalBlocker(self.spin):
            self.spin.setValue(tool.sides)
        self.adjustSize()
        self.reposition()
        self.show()
        self.raise_()

    def change_sides(self, count):
        if self.tool is not None:
            self.tool.set_sides(count)

    def reposition(self):
        self.move(max(0, (self.view.width() - self.width()) // 2),
                  max(0, min(12, self.view.height() - self.height())))

    def eventFilter(self, watched, event):
        if watched is self.view and self.tool is not None and event.type() == QtCore.QEvent.Resize:
            self.reposition()
        return super().eventFilter(watched, event)
