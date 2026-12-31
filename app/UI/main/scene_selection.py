"""Window, freeform and paint selection without a spurious start click."""
from math import ceil, hypot

from PySide6 import QtCore, QtGui, QtWidgets


def lasso_crossing(points, fallback):
    # Qt widget coordinates increase downwards, so positive signed area is clockwise.
    area = sum(first.x() * last.y() - last.x() * first.y()
               for first, last in zip(points, [*points[1:], points[0]]))
    return area < 0 if area else fallback


def paint_samples(points, step=4.):
    for start, end in zip(points, points[1:]):
        delta = end - start
        intervals = max(1, ceil(hypot(delta.x(), delta.y()) / step))
        for index in range(intervals):
            yield start + delta * (index / intervals)
    yield points[-1]


class SelectionBand(QtWidgets.QFrame):
    def __init__(self, parent):
        super().__init__(parent)
        self.path = None
        self.crossing = False
        self.paint = False

    def paintEvent(self, event):
        if self.path is None:
            super().paintEvent(event)
            return
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        if self.paint:
            painter.setPen(QtGui.QPen(QtGui.QColor(51, 152, 238, 170), 3,
                                      QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
            painter.drawPolyline(QtGui.QPolygon(self.path))
        else:
            color = '#54d6a3' if self.crossing else '#71bcff'
            painter.setPen(QtGui.QPen(QtGui.QColor(color), 1,
                                      QtCore.Qt.DashLine if self.crossing else QtCore.Qt.SolidLine))
            painter.setBrush(QtGui.QColor(63, 200, 147, 42) if self.crossing else QtGui.QColor(58, 156, 244, 42))
            painter.drawPolygon(QtGui.QPolygon(self.path))


class SelectionMarquee(QtWidgets.QWidget):
    """Composite the selection once with the desktop, not into the VTK surface."""

    FILL = QtGui.QColor(66, 161, 255, 54)
    BORDER = QtGui.QColor('#1684e8')

    def __init__(self, viewport):
        super().__init__(viewport, QtCore.Qt.ToolTip | QtCore.Qt.FramelessWindowHint
                         | QtCore.Qt.NoDropShadowWindowHint
                         | QtCore.Qt.WindowDoesNotAcceptFocus | QtCore.Qt.WindowTransparentForInput)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.crossing = False

    def show_region(self, start, end):
        crossing = end.x() < start.x()
        changed = crossing != self.crossing
        self.crossing = crossing
        self.setGeometry(QtCore.QRect(start, end).normalized())
        if self.isHidden():
            self.show()
        elif changed:
            self.update()

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        # Replace the pixels rather than mixing into a previous translucent
        # fill while resizing; the OS blends the single layer over the scene.
        painter.setCompositionMode(QtGui.QPainter.CompositionMode_Source)
        painter.fillRect(self.rect(), self.FILL)
        painter.setPen(QtGui.QPen(self.BORDER, 1, QtCore.Qt.DashLine if self.crossing
                                  else QtCore.Qt.SolidLine))
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))


class SceneSelectionGesture(QtCore.QObject):
    def __init__(self, viewport, manager, *, select_other=None, begin_component_drag=None,
                 navigation_press=lambda _event: False):
        super().__init__(viewport)
        self.viewport = viewport
        self.manager = manager
        self.press = None
        self.dimension_drag = None
        self.component_drag = None
        self.begin_component_drag = begin_component_drag
        self.navigation_press = navigation_press
        self.dragging = False
        self.points = None
        self.shape = None
        self.paint_position = None
        self.paint_sampled = set()
        self.paint_hits = {}
        self.input_rect = viewport.rect
        self.select_other = select_other
        self.hold_timer = QtCore.QTimer(self)
        self.hold_timer.setSingleShot(True)
        self.hold_timer.setInterval(500)
        self.hold_timer.timeout.connect(self.open_held_selection)
        self.band = SelectionBand(viewport)
        self.band.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.band.hide()
        self.marquee = SelectionMarquee(viewport)
        viewport.installEventFilter(self)

    def cancel(self, *, render=True):
        self.hold_timer.stop()
        active = self.press is not None
        if getattr(self.manager, 'history_drag_name', None) is not None:
            active = self.manager.cancel_history_drag(render=render) or active
        if self.component_drag is not None:
            self.component_drag.cancel(render=render)
            self.component_drag = None
        if self.dimension_drag is not None:
            self.dimension_drag.cancel(render=render)
            self.dimension_drag = None
        if self.shape == 'paint':
            self.manager.clear_scene_paint_preview(render=render)
            self.paint_position = None
            self.paint_sampled.clear()
            self.paint_hits.clear()
        self.press = None
        self.dragging = False
        self.points = None
        self.shape = None
        self.band.path = None
        self.band.hide()
        self.marquee.hide()
        return active

    def open_held_selection(self):
        if (self.press is None or self.dragging or not self.manager.scene_selection_enabled()
                or getattr(self.manager, 'sketch_editing', False)
                or getattr(self.manager, 'viewport_navigation_mode', None)):
            return
        # A long press over a movable component still belongs to dragging.
        # No actors are replaced until the drag threshold is crossed.
        if self.begin_component_drag is not None and self.shape != 'paint':
            start = self._display_point(self.press.position().toPoint())
            self.component_drag = self.begin_component_drag(start, False)
            if self.component_drag is not None:
                return
        if self.select_other(self.press.position().toPoint()):
            self.cancel()

    def _bounded_point(self, point):
        point = point.toPoint()
        rect = self.input_rect()
        return QtCore.QPoint(min(rect.right(), max(rect.left(), point.x())),
                             min(rect.bottom(), max(rect.top(), point.y())))

    def _display_point(self, point):
        width, height = self.viewport.ren_win.GetSize()
        return (point.x() * (width / max(1, self.viewport.width())),
                height - 1 - point.y() * (height / max(1, self.viewport.height())))

    def sample_paint(self, end, *, preview):
        start = self.paint_position
        samples = []
        for point in paint_samples([start, end]):
            pixel = tuple(round(axis) for axis in self._display_point(point))
            if pixel not in self.paint_sampled:
                samples.append(pixel)
                self.paint_sampled.add(pixel)
        self.paint_position = end
        if samples:
            picked = self.manager.pick_scene_paint_targets(samples)
            if picked is not None:
                new_hits = dict.fromkeys(target for target in picked if target not in self.paint_hits)
                self.paint_hits.update(new_hits)
                if preview and new_hits:
                    self.manager.preview_scene_paint_targets(new_hits)

    def eventFilter(self, watched, event):
        if watched is not self.viewport:
            return False
        kind = event.type()
        spatial = getattr(self.manager,'inline_spatial_session',None)
        if kind in (QtCore.QEvent.Leave, QtCore.QEvent.Hide, QtCore.QEvent.WindowDeactivate,
                    QtCore.QEvent.UngrabMouse):
            self.manager.clear_scene_hover()
            if spatial is not None:
                spatial.clear_cursor_preview()
            self.hold_timer.stop()
            if kind != QtCore.QEvent.Leave or self.component_drag is not None:
                self.cancel()
        if kind == QtCore.QEvent.Wheel:
            self.hold_timer.stop()
            if self.shape == 'paint' or self.component_drag is not None:
                self.cancel()
            self.manager.clear_scene_hover()
            if spatial is not None:
                spatial.clear_cursor_preview()
        if kind == QtCore.QEvent.MouseButtonPress:
            if self.navigation_press(event):
                self.cancel()
                self.manager.clear_scene_hover()
                if spatial is not None:
                    spatial.clear_cursor_preview()
                return False
            if self.component_drag is not None:
                self.cancel()
            if (event.button() == QtCore.Qt.LeftButton and self.manager.scene_selection_enabled()
                    and not getattr(self.manager, 'viewport_navigation_mode', None)):
                if getattr(self.manager, 'sketch_editing', False):
                    # The gesture may consume the press before the native
                    # viewport sees it. Keep Delete on the canvas after a box/lasso.
                    self.viewport.setFocus(QtCore.Qt.MouseFocusReason)
                shape = getattr(self.manager, 'selection_shape', 'window')
                if not event.modifiers() & (QtCore.Qt.ControlModifier | QtCore.Qt.ShiftModifier):
                    cursor = self._display_point(event.position())
                    if getattr(self.manager, 'sketch_modifier_grip_at', lambda point: False)(cursor):
                        return False
                if shape != 'paint' and not event.modifiers() & (QtCore.Qt.ControlModifier | QtCore.Qt.ShiftModifier):
                    cursor = self._display_point(event.position())
                    if self.manager.sketch_point_drag_at(cursor):
                        return False
                    if getattr(self.manager, 'sketch_editing', False):
                        self.dimension_drag = self.manager.begin_placed_dimension_drag(cursor)
                self.press = event.clone()
                self.shape = shape
                if self.shape in ('lasso', 'paint'):
                    self.points = [event.position().toPoint()]
                if self.shape == 'paint':
                    self.paint_position = self.points[0]
                elif self.select_other is not None and not event.modifiers() and not getattr(
                        self.manager, 'sketch_editing', False):
                    self.hold_timer.start()
                return True
            self.hold_timer.stop()
            self.manager.clear_scene_hover()
        if self.press is None:
            return False
        if not self.manager.scene_selection_enabled():
            self.cancel()
            return False
        start = self.press.position().toPoint()
        if (kind == QtCore.QEvent.MouseMove and self.component_drag is not None
                and not event.buttons() & QtCore.Qt.LeftButton):
            self.cancel()
            return False
        if kind == QtCore.QEvent.MouseMove and event.buttons() & QtCore.Qt.LeftButton:
            end = self._bounded_point(event.position())
            if not self.dragging and (end - start).manhattanLength() < QtWidgets.QApplication.startDragDistance():
                return True
            if not self.dragging:
                self.hold_timer.stop()
                self.manager.clear_scene_hover()
                self.dragging = True
                if (self.component_drag is None and self.begin_component_drag is not None and self.shape != 'paint'
                        and not getattr(self.manager, 'sketch_editing', False)
                        and self.press.modifiers() in (QtCore.Qt.NoModifier, QtCore.Qt.AltModifier)):
                    self.component_drag = self.begin_component_drag(self._display_point(start),
                                                                   self.press.modifiers() == QtCore.Qt.AltModifier)
            if self.component_drag is not None:
                self.component_drag.update(self._display_point(end))
                return True
            if self.dimension_drag is not None:
                self.dimension_drag.update(self._display_point(end))
                return True
            if self.points is not None:
                if self.shape == 'paint':
                    self.sample_paint(end, preview=True)
                if (self.points[-1] - end).manhattanLength() >= 3:
                    self.points.append(end)
                self.band.path = [*self.points, end] if end != self.points[-1] else self.points
                self.band.paint = self.shape == 'paint'
                self.band.crossing = not self.band.paint and lasso_crossing(self.band.path, end.x() < start.x())
                self.band.setGeometry(self.viewport.rect())
                self.band.raise_()
                self.band.show()
                self.band.update()
                return True
            self.marquee.show_region(self.viewport.mapToGlobal(start), self.viewport.mapToGlobal(end))
            return True
        if kind == QtCore.QEvent.MouseButtonRelease and event.button() == QtCore.Qt.LeftButton:
            press, dragging = self.press, self.dragging
            points, shape = self.points, self.shape
            end = self._bounded_point(event.position())
            if dragging and self.component_drag is not None:
                drag, self.component_drag = self.component_drag, None
                self.cancel(render=False)
                drag.commit(self._display_point(end))
                return True
            if dragging and self.dimension_drag is not None:
                drag, self.dimension_drag = self.dimension_drag, None
                self.cancel(render=False)
                drag.commit(self._display_point(end))
                return True
            if dragging and shape == 'paint':
                self.sample_paint(end, preview=False)
                painted = tuple(self.paint_hits)
                self.cancel(render=False)
                toggle = bool(event.modifiers() & QtCore.Qt.ControlModifier)
                extend = toggle or bool(event.modifiers() & QtCore.Qt.ShiftModifier)
                self.manager.select_scene_paint_targets(painted, extend=extend, toggle=toggle)
                return True
            self.cancel()
            if dragging:
                modifiers = event.modifiers()
                toggle = bool(modifiers & QtCore.Qt.ControlModifier)
                extend = toggle or bool(modifiers & QtCore.Qt.ShiftModifier)
                selection = {'toggle': True} if toggle else {}
                crossing = end.x() < start.x()
                if points is not None and len(points) >= 3:
                    points.append(end)
                    crossing = lasso_crossing(points, crossing)
                    polygon = [self._display_point(point) for point in points]
                    selection['polygon'] = polygon
                    low = (min(point[0] for point in polygon), min(point[1] for point in polygon))
                    high = (max(point[0] for point in polygon), max(point[1] for point in polygon))
                else:
                    low, high = self._display_point(start), self._display_point(end)
                self.manager.select_scene_rectangle(
                    low, high, crossing=crossing, extend=extend, **selection)
                return True
            self.viewport.mousePressEvent(press)
        return False
