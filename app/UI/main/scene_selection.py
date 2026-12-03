"""Drag a selection rectangle without treating its starting point as a click."""
from PySide6 import QtCore, QtGui, QtWidgets


class SelectionBand(QtWidgets.QFrame):
    def __init__(self, parent):
        super().__init__(parent)
        self.path = None

    def paintEvent(self, event):
        if self.path is None:
            super().paintEvent(event)
            return
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setPen(QtGui.QPen(QtGui.QColor('#54d6a3'), 1, QtCore.Qt.DashLine))
        painter.setBrush(QtGui.QColor(63, 200, 147, 42))
        painter.drawPolygon(QtGui.QPolygon(self.path))


class SceneSelectionGesture(QtCore.QObject):
    def __init__(self, viewport, manager):
        super().__init__(viewport)
        self.viewport = viewport
        self.manager = manager
        self.press = None
        self.dragging = False
        self.points = None
        self.band = SelectionBand(viewport)
        self.band.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.band.hide()
        viewport.installEventFilter(self)

    def cancel(self):
        active = self.press is not None
        self.press = None
        self.dragging = False
        self.points = None
        self.band.path = None
        self.band.hide()
        return active

    def _display_point(self, point):
        width, height = self.viewport.ren_win.GetSize()
        return (point.x() * (width / max(1, self.viewport.width())),
                height - 1 - point.y() * (height / max(1, self.viewport.height())))

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind in (QtCore.QEvent.Leave, QtCore.QEvent.Hide, QtCore.QEvent.WindowDeactivate,
                    QtCore.QEvent.UngrabMouse):
            self.manager.clear_scene_hover()
            if kind != QtCore.QEvent.Leave:
                self.cancel()
        if kind == QtCore.QEvent.Wheel:
            self.manager.clear_scene_hover()
        if kind == QtCore.QEvent.MouseButtonPress:
            if (event.button() == QtCore.Qt.LeftButton and self.manager.scene_selection_enabled()
                    and not getattr(self.manager, 'viewport_navigation_mode', None)):
                if not event.modifiers() & QtCore.Qt.ControlModifier:
                    if self.manager.sketch_point_drag_at(self._display_point(event.position())):
                        return False
                self.press = event.clone()
                if getattr(self.manager, 'selection_shape', 'window') == 'lasso':
                    self.points = [event.position().toPoint()]
                return True
            self.manager.clear_scene_hover()
        if self.press is None:
            return False
        if not self.manager.scene_selection_enabled():
            self.cancel()
            return False
        start = self.press.position().toPoint()
        if kind == QtCore.QEvent.MouseMove and event.buttons() & QtCore.Qt.LeftButton:
            end = event.position().toPoint()
            if not self.dragging and (end - start).manhattanLength() < QtWidgets.QApplication.startDragDistance():
                return True
            if not self.dragging:
                self.manager.clear_scene_hover()
                self.dragging = True
            if self.points is not None:
                if (self.points[-1] - end).manhattanLength() >= 3:
                    self.points.append(end)
                self.band.path = self.points
                self.band.setGeometry(self.viewport.rect())
                self.band.raise_()
                self.band.show()
                self.band.update()
                return True
            crossing = end.x() < start.x()
            style = ('border: 1px dashed #54d6a3; background: rgba(63, 200, 147, 42);' if crossing else
                     'border: 1px solid #71bcff; background: rgba(58, 156, 244, 42);')
            if style != self.band.styleSheet():
                self.band.setStyleSheet(style)
            self.band.setGeometry(QtCore.QRect(start, end).normalized())
            if self.band.isHidden():
                self.band.raise_()
                self.band.show()
            return True
        if kind == QtCore.QEvent.MouseButtonRelease and event.button() == QtCore.Qt.LeftButton:
            press, dragging = self.press, self.dragging
            points = self.points
            self.cancel()
            if dragging:
                end = event.position().toPoint()
                modifiers = event.modifiers()
                selection = {'subtract': True} if modifiers & QtCore.Qt.ShiftModifier else {}
                if points is not None and len(points) >= 3:
                    points.append(end)
                    polygon = [self._display_point(point) for point in points]
                    selection['polygon'] = polygon
                    low = (min(point[0] for point in polygon), min(point[1] for point in polygon))
                    high = (max(point[0] for point in polygon), max(point[1] for point in polygon))
                else:
                    low, high = self._display_point(start), self._display_point(end)
                self.manager.select_scene_rectangle(
                    low, high, crossing=end.x() < start.x(),
                    extend=bool(modifiers & QtCore.Qt.ControlModifier), **selection)
                return True
            self.viewport.mousePressEvent(press)
        return False
