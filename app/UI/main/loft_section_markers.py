"""Clickable, camera-tracked section labels for an ordered Loft."""
import math
import sys

from PySide6 import QtCore, QtWidgets
from vtkmodules.vtkCommonCore import vtkCommand


class LoftSectionMarkers(QtCore.QObject):
    def __init__(self, plotter, select, *, viewport=None):
        viewport = viewport or (plotter if isinstance(plotter, QtWidgets.QWidget) else None)
        super().__init__(viewport)
        self.plotter, self.viewport, self.select = plotter, viewport, select
        self.entries, self.buttons = (), {}
        self.current = None
        self.camera, self.observer = None, None
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.reposition)
        if viewport is not None:
            viewport.installEventFilter(self)
            self._observe_camera()

    def _observe_camera(self):
        camera = self.plotter.renderer.GetActiveCamera()
        if camera is self.camera:
            return
        if self.camera is not None:
            self.camera.RemoveObserver(self.observer)
        self.camera = camera
        self.observer = camera.AddObserver(vtkCommand.ModifiedEvent, self._schedule)

    def _schedule(self, *_):
        if self.viewport is not None and not self.timer.isActive():
            self.timer.start(0)

    def eventFilter(self, watched, event):
        if event.type() in (QtCore.QEvent.Type.Resize, QtCore.QEvent.Type.Show, QtCore.QEvent.Type.Move):
            self._schedule()
        return False

    def _button(self, key):
        button = QtWidgets.QToolButton(self.viewport)
        if sys.platform == 'win32':
            button.setAttribute(QtCore.Qt.WA_DontCreateNativeAncestors)
            button.setAttribute(QtCore.Qt.WA_NativeWindow)
        button.setObjectName('loft-section-marker')
        button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        button.setCheckable(True)
        button.setFixedSize(27, 24)
        button.clicked.connect(lambda _checked=False, target=key: self.select(target) if self.select is not None else None)
        self.buttons[key] = button
        return button

    def set_sections(self, entries, current=None):
        self.entries = tuple(entries)
        self.current = current
        if self.viewport is None:
            return
        retained = {key for key, _point, _label in self.entries}
        for key in tuple(self.buttons.keys() - retained):
            button = self.buttons.pop(key)
            button.hide()
            button.deleteLater()
        for order, (key, _, label) in enumerate(self.entries, 1):
            button = self.buttons.get(key) or self._button(key)
            if button.text() != str(order):
                button.setText(str(order))
            button.setAccessibleName(f'Section {order}: {label}')
            button.setToolTip(label)
            button.setChecked(key == current)
        self._observe_camera()
        self.reposition()

    def reposition(self):
        if self.viewport is None:
            return
        renderer = self.plotter.renderer
        width, height = self.plotter.ren_win.GetSize()
        viewport = self.viewport.size()
        if not width or not height or not viewport.width() or not viewport.height():
            return
        occupied = []
        # Keep the active label readable when two projected sections nearly coincide.
        ordered = sorted(self.entries, key=lambda row: row[0] != self.current)
        for key, point, _ in ordered:
            button = self.buttons[key]
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            x, y, depth = renderer.GetDisplayPoint()
            if not all(math.isfinite(value) for value in (x, y, depth)) or not 0 <= depth <= 1:
                button.hide()
                continue
            x, y = x * viewport.width() / width, (height - 1 - y) * viewport.height() / height
            if not (0 <= x < viewport.width() and 0 <= y < viewport.height()):
                button.hide()
                continue
            proposed = [(x + dx, y + dy) for dx, dy in ((15, -13), (15, 13), (-42, -13), (-42, 13))]
            maximum_x, maximum_y = viewport.width() - button.width(), viewport.height() - button.height()
            rects = (QtCore.QRect(round(max(0, min(px, maximum_x))), round(max(0, min(py, maximum_y))),
                                  button.width(), button.height()) for px, py in proposed)
            rect = next((value for value in rects if not any(value.intersects(other) for other in occupied)), None)
            if rect is None:
                button.hide()
                continue
            occupied.append(rect)
            button.move(rect.topLeft())
            button.show()
            button.raise_()

    def dispose(self):
        self.timer.stop()
        if self.camera is not None:
            self.camera.RemoveObserver(self.observer)
            self.camera = self.observer = None
        if self.viewport is not None:
            self.viewport.removeEventFilter(self)
        for button in self.buttons.values():
            button.hide()
            button.deleteLater()
        self.buttons.clear()
        self.entries = ()
        self.select = self.plotter = self.viewport = None
        self.setParent(None)
        self.deleteLater()
