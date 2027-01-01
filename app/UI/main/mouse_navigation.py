"""Mouse gestures for the CAD viewport, including cursor-anchored zoom."""
from contextlib import nullcontext
from math import atan2, degrees, pi

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
import vtk

from UI.model.modeling_orientation import DEFAULT_MODELING_ORIENTATION, world_up
from UI.model.adaptive_graphics import InteractiveGraphics
from UI.model.mouse_setup import (
    CUSTOM_MOUSE_SETUP, INVENTOR_MOUSE_SETUP, POWERMILL_MOUSE_SETUP, TINKERCAD_MOUSE_SETUP, drag_mode,
    normalized_mouse_setup, shift_middle_can_place_pivot, wheel_zooms,
)


class MouseNavigation(QtCore.QObject):
    mode_changed = QtCore.Signal(object)

    def __init__(self, viewport, manager, *, camera_edit=nullcontext, fit_view=None, pivot_shortcut_enabled=lambda: True):
        super().__init__(viewport)
        self.viewport = viewport
        self.manager = manager
        self._camera_edit = camera_edit
        self.fit_view = fit_view
        self.pivot_shortcut_enabled = pivot_shortcut_enabled
        self.pivot_click = None
        self.previous = None
        self.active_button = None
        self.gesture_mode = None
        self.transient_box = False
        self.function_keys = set()
        self.right_press = None
        self.ignore_mouse_context = False
        self.mode = None
        self.look_at_click = lambda _pixel: False
        self.look_at_origin = None
        self.window_origin = None
        self.window_band = QtWidgets.QRubberBand(QtWidgets.QRubberBand.Rectangle, viewport)
        self.window_band.setObjectName('zoomWindowBand')
        self.window_band.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.orbit_center = None
        self.pivot_marker = QtWidgets.QWidget(viewport)
        self.pivot_marker.setFixedSize(8, 8)
        self.pivot_marker.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.pivot_marker.setStyleSheet('background: #53b951; border: 1px solid #337c37; border-radius: 4px;')
        self.pivot_marker.hide()
        self.middle_orbits = False
        self.mouse_setup = CUSTOM_MOUSE_SETUP
        self.invert_zoom = False
        self.zoom_base = 1.2
        self.constrain_orbit = False
        self.touchpad_gestures = False
        self.picker = vtk.vtkCellPicker()
        self.picker.PickFromListOn()
        self.input_rect = viewport.rect
        self._input_depth = 0
        self.adaptive_graphics = InteractiveGraphics()
        self._adaptive_drag_pending = False
        self._last_frame = QtCore.QElapsedTimer()
        self._frame_timer = QtCore.QTimer(self)
        self._frame_timer.setSingleShot(True)
        self._frame_timer.setTimerType(QtCore.Qt.PreciseTimer)
        self._frame_timer.timeout.connect(self._draw_frame)
        self._top_level = None
        viewport.installEventFilter(self)
        self._watch_top_level()

    def _watch_top_level(self):
        top = self.viewport.window()
        if top is self._top_level:
            return
        if self._top_level is not None and self._top_level is not self.viewport:
            self._top_level.removeEventFilter(self)
        self._top_level = top
        if top is not self.viewport:
            top.installEventFilter(self)

    def eventFilter(self, watched, event):
        # A native Qt teardown event can reach the Python virtual override
        # after its instance attributes have already been cleared.
        viewport = getattr(self, 'viewport', None)
        if viewport is None:
            return False
        kind = event.type()
        if watched is not viewport:
            if watched is self._top_level and kind in (QtCore.QEvent.Hide, QtCore.QEvent.WindowDeactivate):
                self._lose_navigation(redraw=kind != QtCore.QEvent.Hide)
            return False
        if kind in (QtCore.QEvent.Show, QtCore.QEvent.ParentChange):
            self._watch_top_level()
        if kind in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease):
            if self._function_event(event):
                return True
        if kind == QtCore.QEvent.FocusOut:
            self.function_keys.clear()
        if kind == QtCore.QEvent.ContextMenu and event.reason() == QtGui.QContextMenuEvent.Mouse:
            if self.ignore_mouse_context:
                return True
        if kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick):
            if event.button() == QtCore.Qt.RightButton:
                self.ignore_mouse_context = False
            self.pivot_click = None
            # Some tools pick from the last rendered buffer on press.
            self.finish_adaptive_navigation()
            self._flush_frame()
        if (kind == QtCore.QEvent.MouseButtonDblClick
                and event.button() == QtCore.Qt.MiddleButton
                and not event.modifiers() and self.mode is None and self.fit_view is not None):
            self.previous = self.active_button = None
            self.pivot_marker.hide()
            self.fit_view()
            return True
        if self.mode == 'zoom_window' and self.window_event(event):
            return True
        if self.transient_box and self.window_event(event, button=QtCore.Qt.MiddleButton, transient=True):
            return True
        if self.mode == 'look_at' and self.look_at_event(event):
            return True
        if kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick):
            if self.mode == 'orbit_center' and event.button() == QtCore.Qt.LeftButton:
                self.active_button = event.button()
                return True
            gesture = self._chord_mode(event) if self.mode is None else None
            if (gesture == 'zoom_box' and kind == QtCore.QEvent.MouseButtonPress
                    and self.input_rect().contains(event.position().toPoint())):
                self.transient_box = True
                self.previous = self.active_button = None
                return self.window_event(event, button=QtCore.Qt.MiddleButton, transient=True)
            if (gesture is not None or event.button() == QtCore.Qt.MiddleButton
                    or self.mode is not None and event.button() == QtCore.Qt.LeftButton):
                self.previous = event.position()
                self.active_button = event.button()
                self.gesture_mode = gesture if self.active_button != QtCore.Qt.MiddleButton else None
                if self.active_button == QtCore.Qt.RightButton:
                    self.right_press = (event.position(), self.mouse_setup == TINKERCAD_MOUSE_SETUP, False)
                    self.ignore_mouse_context = True
                if (kind == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.MiddleButton
                        and self._pivot_click_allowed(event)
                        and self.input_rect().contains(self.previous.toPoint())):
                    self.pivot_click = (self.previous, self.input_rect())
                return True
        elif kind == QtCore.QEvent.MouseMove and self.previous is not None:
            if self.active_button is None or not event.buttons() & self.active_button:
                self._lose_navigation(redraw=True)
                return False
            current, previous = event.position(), self.previous
            if self.right_press is not None:
                origin, context_on_click, dragged = self.right_press
                if not dragged and (current - origin).manhattanLength() < QtWidgets.QApplication.startDragDistance():
                    return True
                self.right_press = origin, context_on_click, True
            if self.pivot_click is not None:
                origin, pane = self.pivot_click
                if (self._pivot_click_allowed(event) and pane == self.input_rect()
                        and (current - origin).manhattanLength() < QtWidgets.QApplication.startDragDistance()):
                    return True
                self.pivot_click = None
            self.previous = current
            if self.active_button == QtCore.Qt.MiddleButton:
                mode = self._chord_mode(event, button=self.active_button)
            else:
                mode = self.gesture_mode or self.mode
            if mode == 'zoom':
                self.pivot_marker.hide()
                direction = -1 if self.invert_zoom else 1
                turns = direction * (previous.y() - current.y()) / 30.
                self._navigate(self.zoom, previous, self.zoom_base ** float(np.clip(turns, -8, 8)))
            elif mode == 'orbit':
                options = {'custom': self.mode is None, 'show_pivot': True}
                if self.mouse_setup == POWERMILL_MOUSE_SETUP and self.mode is None:
                    options['respect_constraint'] = False
                self._navigate(self.orbit, current - previous, **options)
            elif mode in ('orbit_x', 'orbit_y', 'orbit_z'):
                self._navigate(self.orbit_screen_axis, mode[-1], previous, current)
            elif mode == 'pan':
                self.pivot_marker.hide()
                self._navigate(self.pan, previous, current)
            else:
                self.pivot_marker.hide()
            return True
        elif kind == QtCore.QEvent.MouseButtonRelease and event.button() == self.active_button:
            click, self.pivot_click = self.pivot_click, None
            right, self.right_press = self.right_press, None
            self.previous = self.active_button = self.gesture_mode = None
            self.pivot_marker.hide()
            self.finish_adaptive_navigation()
            self._flush_frame()
            if click is not None:
                origin, pane = click
                point = event.position()
                if (self._pivot_click_allowed(event) and pane == self.input_rect()
                        and self.input_rect().contains(point.toPoint())
                        and (point - origin).manhattanLength() < QtWidgets.QApplication.startDragDistance()):
                    self._pick_orbit_center(origin)
            if right is not None:
                origin, context_on_click, dragged = right
                point = event.position()
                if (context_on_click and not dragged and self.input_rect().contains(point.toPoint())
                        and (point - origin).manhattanLength() < QtWidgets.QApplication.startDragDistance()
                        and self.viewport.contextMenuPolicy() == QtCore.Qt.CustomContextMenu):
                    # Suppress the platform-generated mouse context event
                    # (press on some platforms, release on others) and
                    # deliver one ordinary menu only for an un-dragged click.
                    self.viewport.customContextMenuRequested.emit(point.toPoint())
            if self.mode == 'orbit_center' and event.button() == QtCore.Qt.LeftButton:
                position = self._body_at(self._pixel(event.position()))
                if position is not None:
                    self.set_orbit_center(position)
                    self.set_mode(None)
                    self.manager.status_callback('Orbit center set.')
                else:
                    self.manager.status_callback('Click a visible body to set the orbit center, or press Escape.')
            return True
        elif kind in (QtCore.QEvent.UngrabMouse, QtCore.QEvent.Hide, QtCore.QEvent.WindowDeactivate):
            self._lose_navigation(redraw=kind != QtCore.QEvent.Hide)
        elif kind == QtCore.QEvent.Wheel:
            if self.touchpad_gestures and not event.pixelDelta().isNull() and not event.modifiers() & QtCore.Qt.ControlModifier:
                pos = event.position()
                if event.modifiers() & QtCore.Qt.ShiftModifier:
                    self._navigate(self.orbit, QtCore.QPointF(event.pixelDelta()))
                else:
                    self._navigate(self.pan, pos, pos + QtCore.QPointF(event.pixelDelta()))
                return True
            turns = event.angleDelta().y() / 120 or event.pixelDelta().y() / 100
            if turns and wheel_zooms(self.mouse_setup, **self._mouse_chord(event.modifiers())):
                direction = -1 if self.invert_zoom else 1
                self._navigate(self.zoom, event.position(), self.zoom_base ** np.clip(turns * direction, -8, 8))
            return True
        elif kind == QtCore.QEvent.NativeGesture and self.touchpad_gestures:
            if event.gestureType() == QtCore.Qt.ZoomNativeGesture:
                self._navigate(self.zoom, event.position(), float(np.clip(1. + event.value(), .5, 2.)))
                return True
            if event.gestureType() == QtCore.Qt.PanNativeGesture:
                if event.modifiers() & QtCore.Qt.ShiftModifier:
                    self._navigate(self.orbit, event.delta())
                else:
                    self._navigate(self.pan, event.position(), event.position() + event.delta())
                return True
        return False

    @staticmethod
    def _mouse_chord(modifiers):
        shift, control, alt = QtCore.Qt.ShiftModifier, QtCore.Qt.ControlModifier, QtCore.Qt.AltModifier
        # Qt reports Command as ControlModifier on macOS, and Option as Alt.
        return {'shift': bool(modifiers & shift), 'control': bool(modifiers & control),
                'alt': bool(modifiers & alt), 'other': bool(modifiers & ~(shift | control | alt))}

    def _function_event(self, event):
        if self.mouse_setup != INVENTOR_MOUSE_SETUP or self.mode is not None:
            return False
        functions = {QtCore.Qt.Key_F2: 2, QtCore.Qt.Key_F3: 3, QtCore.Qt.Key_F4: 4}
        function = functions.get(event.key())
        if function is None:
            return False
        if event.modifiers():
            if event.type() == QtCore.QEvent.KeyRelease and not event.isAutoRepeat():
                self.function_keys.discard(function)
            return False
        if event.type() == QtCore.QEvent.ShortcutOverride:
            event.accept()
        elif not event.isAutoRepeat():
            if event.type() == QtCore.QEvent.KeyPress:
                self.function_keys.add(function)
            else:
                self.function_keys.discard(function)
        return True

    def _chord_mode(self, event, *, button=None):
        button = event.button() if button is None else button
        names = {QtCore.Qt.LeftButton: 'left', QtCore.Qt.MiddleButton: 'middle', QtCore.Qt.RightButton: 'right'}
        function = next(iter(self.function_keys)) if len(self.function_keys) == 1 else None
        return drag_mode(self.mouse_setup, names.get(button), **self._mouse_chord(event.modifiers()),
                         custom_middle_orbits=self.middle_orbits, function=function)

    def reserves_mouse_press(self, event):
        # Scene selection's filter may be installed after navigation and
        # reach the same native press first. Let only the active preset's
        # exact navigation chord bypass picking and sketch handles.
        return self.mode is None and self.input_rect().contains(event.position().toPoint()) and bool(
            self._chord_mode(event))

    def set_mouse_setup(self, setup):
        setup = normalized_mouse_setup(setup)
        if setup != self.mouse_setup:
            self._lose_navigation(redraw=True)
            self.mouse_setup = setup

    def _pivot_click_allowed(self, event):
        return (shift_middle_can_place_pivot(self.mouse_setup)
                and event.modifiers() == QtCore.Qt.ShiftModifier
                and self.mode is None and not self.manager.sketch_editing
                and not getattr(self.manager, 'interaction_locked', False)
                and self.pivot_shortcut_enabled())

    def cancel_pivot_click(self):
        if self.pivot_click is None and not self.transient_box and self.gesture_mode is None:
            return False
        self._lose_navigation(redraw=True)
        return True

    def _pick_orbit_center(self, point):
        position = self._body_at(self._pixel(point))
        if position is not None:
            self.set_orbit_center(position)
            self.manager.status_callback('Orbit center set.')

    def set_mode(self, mode):
        self.finish_adaptive_navigation()
        self._flush_frame()
        changed = mode != self.mode
        self.mode = mode
        self.look_at_origin = None
        self.pivot_click = None
        self.previous = self.active_button = self.gesture_mode = None
        self.right_press = None
        self.function_keys.clear()
        self.clear_zoom_window()
        self.pivot_marker.hide()
        self.manager.viewport_navigation_mode = mode
        if changed:
            self.mode_changed.emit(mode)

    def look_at_event(self, event):
        kind = event.type()
        if kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick):
            if event.button() == QtCore.Qt.LeftButton:
                self.look_at_origin = event.position()
                return True
        elif kind == QtCore.QEvent.MouseMove and self.look_at_origin is not None:
            return True
        elif kind == QtCore.QEvent.MouseButtonRelease and event.button() == QtCore.Qt.LeftButton:
            origin, self.look_at_origin = self.look_at_origin, None
            if (origin is not None and (event.position() - origin).manhattanLength() <=
                    QtWidgets.QApplication.startDragDistance() and self.look_at_click(self._pixel(event.position()))):
                self.set_mode(None)
            return True
        elif kind in (QtCore.QEvent.Hide, QtCore.QEvent.UngrabMouse, QtCore.QEvent.WindowDeactivate):
            self.look_at_origin = None
        return False

    def clear_zoom_window(self):
        self.transient_box = False
        self.window_origin = None
        self.window_band.hide()

    def window_event(self, event, *, button=QtCore.Qt.LeftButton, transient=False):
        kind = event.type()
        if kind == QtCore.QEvent.MouseButtonPress and event.button() == button:
            self.window_origin = event.position().toPoint()
            self.window_band.setGeometry(QtCore.QRect(self.window_origin, QtCore.QSize()))
            self.window_band.show()
            return True
        if kind == QtCore.QEvent.MouseMove and self.window_origin is not None:
            if event.buttons() & button:
                area = QtCore.QRect(self.window_origin, event.position().toPoint()).normalized()
                self.window_band.setGeometry(area.intersected(self.input_rect()))
            else:
                self.clear_zoom_window()
            return True
        if kind == QtCore.QEvent.MouseButtonRelease and event.button() == button:
            if self.window_origin is not None:
                area = QtCore.QRect(self.window_origin, event.position().toPoint()).normalized()
                self.clear_zoom_window()
                if self.zoom_to_window(area):
                    if not transient:
                        self.set_mode(None)
                    self.manager.status_callback('Zoomed to the selected area.')
                elif not transient:
                    self.manager.status_callback('Drag a larger rectangle, or press Escape to cancel.')
            return True
        if kind in (QtCore.QEvent.Hide, QtCore.QEvent.UngrabMouse, QtCore.QEvent.WindowDeactivate):
            self.clear_zoom_window()
        return False

    def zoom_to_window(self, area):
        area = area.normalized().intersected(self.input_rect())
        if area.width() < 8 or area.height() < 8:
            return False
        bounds = self.input_rect()
        width, height = bounds.width(), bounds.height()
        camera = self.viewport.camera
        midpoint = QtCore.QPointF(area.center())
        target = self._unproject(self._pixel(midpoint), self._focal_depth())
        self._translate(target - np.asarray(camera.GetFocalPoint()))
        # Scale around the newly centered focal point rather than picking under
        # the pointer again. Leave a small margin around the rectangle.
        factor = max(1., .94 * min(width / area.width(), height / area.height()))
        if camera.GetParallelProjection():
            camera.SetParallelScale(np.clip(camera.GetParallelScale() / factor, 1e-6, 1e9))
        else:
            distance = camera.GetDistance()
            camera.Dolly(distance / np.clip(distance / factor, 1e-6, 1e9))
        self._refresh()
        return True

    def _pixel(self, point):
        width, height = self.viewport.ren_win.GetSize()
        return (point.x() * width / max(1, self.viewport.width()),
                height - 1 - point.y() * height / max(1, self.viewport.height()))

    def _focal_depth(self):
        renderer = self.viewport.renderer
        renderer.SetWorldPoint(*self.viewport.camera.GetFocalPoint(), 1.)
        renderer.WorldToDisplay()
        return renderer.GetDisplayPoint()[2]

    def _unproject(self, pixel, depth):
        renderer = self.viewport.renderer
        renderer.SetDisplayPoint(*pixel, depth)
        renderer.DisplayToWorld()
        *point, weight = renderer.GetWorldPoint()
        return np.asarray(point) / weight

    def _translate(self, offset):
        camera = self.viewport.camera
        with self._camera_edit():
            camera.SetPosition(*(np.asarray(camera.GetPosition()) + offset))
            camera.SetFocalPoint(*(np.asarray(camera.GetFocalPoint()) + offset))

    def _navigate(self, callback, *args, **kwargs):
        self._input_depth += 1
        try:
            return callback(*args, **kwargs)
        finally:
            self._input_depth -= 1

    def set_adaptive_graphics(self, enabled, *, lighting=None):
        # A preference/preset change must clear the transient overrides before
        # the authoritative options are applied to this renderer.
        self.finish_adaptive_navigation(redraw=False)
        self.adaptive_graphics.enabled = bool(enabled)
        self.adaptive_graphics.lighting = lighting

    def finish_adaptive_navigation(self, *, redraw=True):
        self._adaptive_drag_pending = False
        if self.adaptive_graphics.end() and redraw:
            if self._frame_timer.isActive():
                self._flush_frame()
            else:
                self._draw_frame()

    def _lose_navigation(self, *, redraw):
        self.pivot_click = None
        self.previous = self.active_button = self.gesture_mode = None
        self.right_press = None
        self.function_keys.clear()
        self.clear_zoom_window()
        self.pivot_marker.hide()
        self.finish_adaptive_navigation(redraw=redraw)
        if redraw:
            self._flush_frame()
        else:
            self._frame_timer.stop()

    def _refresh(self):
        if not self._input_depth:
            self.finish_adaptive_navigation(redraw=False)
            self._frame_timer.stop()
            self._draw_frame()
            return
        if (self.adaptive_graphics.enabled and self.active_button is not None and self.previous is not None
                and not self.manager.sketch_editing and not getattr(self.manager, 'interaction_locked', False)):
            self._adaptive_drag_pending = True
        if self._frame_timer.isActive():
            return
        # Apply every camera delta immediately, but submit only the most
        # recent pose in each display interval. No loss of drag distance or
        # cursor-anchored zoom precision on a burst of pointer events.
        screen = self.viewport.screen()
        hz = screen.refreshRate() if screen is not None else 60.
        interval = max(4, round(1000 / max(hz, 30.)))
        elapsed = self._last_frame.elapsed() if self._last_frame.isValid() else interval
        self._frame_timer.start(max(0, interval - elapsed))

    def _flush_frame(self):
        if self._frame_timer.isActive():
            self._frame_timer.stop()
            self._draw_frame()

    def _draw_frame(self):
        self._last_frame.start()
        eligible, self._adaptive_drag_pending = self._adaptive_drag_pending, False
        if self.manager.sketch_editing:
            self.manager.update_grid_lod(render=False)
        if self.manager.sketch_editing or getattr(self.manager, 'interaction_locked', False):
            self.finish_adaptive_navigation(redraw=False)
            eligible = False
        if eligible:
            self.adaptive_graphics.draw(self.viewport.ren_win, self.viewport.renderer, self.viewport.render)
        else:
            self.viewport.render()

    def pan(self, previous, current):
        depth = self._focal_depth()
        offset = self._unproject(self._pixel(previous), depth) - self._unproject(self._pixel(current), depth)
        self._translate(offset)
        self._refresh()

    def _body_actor(self):
        actor = self.viewport.actors.get('main_part')
        return actor if actor is not None and actor.GetVisibility() else None

    def _body_at(self, pixel):
        actor = self._body_actor()
        if actor is not None:
            self.picker.InitializePickList()
            self.picker.AddPickList(actor)
            cache = getattr(self.manager, '_hover_locators', None)
            hit = (cache.pick(self.picker, pixel, self.viewport.renderer, (actor,)) if cache is not None
                   else self.picker.Pick(*pixel, 0, self.viewport.renderer))
            if hit:
                return np.asarray(self.picker.GetPickPosition())
        return None

    def choose_orbit_center(self):
        self.set_mode('orbit_center')
        self.viewport.setFocus()
        self.manager.status_callback('Click a visible body to set the orbit center, or press Escape.')

    def set_orbit_center(self, point=None):
        self.orbit_center = None if point is None else np.asarray(point, dtype=float)

    def _show_pivot(self, point):
        if not self.viewport.isVisible():
            return
        renderer = self.viewport.renderer
        renderer.SetWorldPoint(*point, 1.)
        renderer.WorldToDisplay()
        x, y, depth = renderer.GetDisplayPoint()
        width, height = self.viewport.ren_win.GetSize()
        if not (0 <= x < width and 0 <= y < height and 0 <= depth <= 1):
            self.pivot_marker.hide()
            return
        screen_x = x * self.viewport.width() / width
        screen_y = (height - 1 - y) * self.viewport.height() / height
        self.pivot_marker.move(round(screen_x - 4), round(screen_y - 4))
        self.pivot_marker.raise_()
        self.pivot_marker.show()

    def orbit_screen_axis(self, axis, previous, current):
        camera = self.viewport.camera
        direction = np.asarray(camera.GetDirectionOfProjection())
        up = np.asarray(camera.GetViewUp())
        right = np.cross(direction, up)
        if axis == 'x':
            basis, angle = right, (previous.y() - current.y()) * .35
        elif axis == 'y':
            basis, angle = up, (previous.x() - current.x()) * .35
        else:
            basis = -direction
            center = QtCore.QPointF(self.input_rect().center())
            before, after = previous - center, current - center
            if min(before.manhattanLength(), after.manhattanLength()) < 4.:
                angle = (previous.x() - current.x()) * .35
            else:
                a = atan2(-after.y(), after.x()) - atan2(-before.y(), before.x())
                angle = degrees((a + pi) % (2 * pi) - pi)
        if abs(angle) < 1.e-9 or np.linalg.norm(basis) < 1.e-9:
            return
        pivot = self.orbit_center
        if pivot is None:
            actor = self._body_actor()
            pivot = np.asarray(actor.GetCenter() if actor is not None else camera.GetFocalPoint())
        rotation = vtk.vtkTransform()
        rotation.RotateWXYZ(angle, *basis)
        with self._camera_edit():
            camera.SetPosition(*(pivot + np.asarray(rotation.TransformVector(np.asarray(camera.GetPosition()) - pivot))))
            camera.SetFocalPoint(*(pivot + np.asarray(rotation.TransformVector(np.asarray(camera.GetFocalPoint()) - pivot))))
            camera.SetViewUp(*rotation.TransformVector(up))
            camera.OrthogonalizeViewUp()
        self._refresh()
        self._show_pivot(pivot)

    def orbit(self, delta, *, custom=True, show_pivot=False, respect_constraint=True):
        camera = self.viewport.camera
        actor = self._body_actor()
        pivot = self.orbit_center if custom else None
        if pivot is None:
            pivot = np.asarray(actor.GetCenter() if actor is not None else camera.GetFocalPoint())
        direction = np.asarray(camera.GetDirectionOfProjection())
        view_up = np.asarray(camera.GetViewUp())
        axis = view_up
        pitch = -delta.y() * .35
        constrained = self.constrain_orbit and respect_constraint
        if constrained:
            axis = np.asarray(world_up(getattr(self.manager, 'modeling_orientation', DEFAULT_MODELING_ORIENTATION)))
            # Avoid crossing a pole and flipping the roll on the document up axis.
            inclination = np.degrees(np.arcsin(np.clip(np.dot(direction, axis), -1, 1)))
            pitch = float(np.clip(pitch, -89.5 - inclination, 89.5 - inclination))
        yaw = vtk.vtkTransform()
        yaw.RotateWXYZ(-delta.x() * .35, *axis)
        right = np.cross(yaw.TransformVector(direction), axis)
        if np.linalg.norm(right) < 1e-8:
            right = np.cross(yaw.TransformVector(direction), view_up)
        tilt = vtk.vtkTransform()
        tilt.RotateWXYZ(pitch, *right)

        def rotate(vector):
            return np.asarray(tilt.TransformVector(yaw.TransformVector(vector)))

        position, focal = np.asarray(camera.GetPosition()), np.asarray(camera.GetFocalPoint())
        with self._camera_edit():
            camera.SetPosition(*(pivot + rotate(position - pivot)))
            camera.SetFocalPoint(*(pivot + rotate(focal - pivot)))
            camera.SetViewUp(*(axis if constrained else rotate(view_up)))
            camera.OrthogonalizeViewUp()
        self._refresh()
        if show_pivot:
            self._show_pivot(pivot)

    def zoom(self, point, factor):
        camera = self.viewport.camera
        pixel = self._pixel(point)
        anchor = self._unproject(pixel, self._focal_depth())
        if camera.GetParallelProjection():
            with self._camera_edit():
                camera.SetParallelScale(np.clip(camera.GetParallelScale() / factor, 1e-6, 1e9))
                self._translate(anchor - self._unproject(pixel, self._focal_depth()))
        else:
            picked = self._body_at(pixel)
            if picked is not None:
                anchor = picked
            distance = camera.GetDistance()
            ratio = np.clip(distance / factor, 1e-6, 1e9) / distance
            position = anchor + (np.asarray(camera.GetPosition()) - anchor) * ratio
            focal = anchor + (np.asarray(camera.GetFocalPoint()) - anchor) * ratio
            with self._camera_edit():
                camera.SetPosition(*position)
                camera.SetFocalPoint(*focal)
        self._refresh()
