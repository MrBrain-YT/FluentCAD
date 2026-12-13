"""Native viewport drag of a finite pipe station, without live B-rep rebuilds."""
import math

import build123d as cad
import pyvista as pv
from PySide6 import QtCore

from UI.model.pipe_station import PipeStations


class PipeDistanceHandle(QtCore.QObject):
    def __init__(self, plotter, field, begin, changed, finished):
        self.events = plotter if isinstance(plotter, QtCore.QObject) else None
        super().__init__(self.events)
        self.plotter, self.field = plotter, field
        self.begin, self.changed, self.finished = begin, changed, finished
        self.stations = self.plane = self.actor = self.tip = None
        self.before = None
        self.offset = .0
        self.moved = False
        if self.events is not None:
            self.events.installEventFilter(self)

    @property
    def dragging(self):
        return self.before is not None

    def show(self, edges, plane):
        self.stations, self.plane = PipeStations(edges), plane
        if self.actor is None:
            marker = pv.PolyData([(0., 0., 0.)])
            self.actor = self.plotter.add_mesh(marker, color='#f7b752', point_size=17,
                                               render_points_as_spheres=True, pickable=False,
                                               reset_camera=False, render=False)
        self._position(self.field.value())
        self.actor.SetVisibility(True)

    def hide(self):
        if self.actor is not None:
            self.actor.SetVisibility(False)
        self.tip = None

    def _position(self, percent):
        self.tip = self.stations.point(percent)
        self.actor.SetPosition(*self.tip)
        self.actor.SetVisibility(True)

    def _pointer(self, event):
        x, y = event.position().x(), event.position().y()
        width, height = self.plotter.ren_win.GetSize()
        return x * width / max(1, self.plotter.width()), height - 1 - y * height / max(1, self.plotter.height())

    def _hits_tip(self, x, y):
        renderer = self.plotter.renderer
        renderer.SetWorldPoint(*self.tip, 1.)
        renderer.WorldToDisplay()
        u, v, z = renderer.GetDisplayPoint()
        return 0 <= z <= 1 and math.hypot(u - x, v - y) <= 11 * self.plotter.devicePixelRatioF()

    def station_under(self, x, y):
        renderer = self.plotter.renderer
        points = []
        for depth in (0., 1.):
            renderer.SetDisplayPoint(x, y, depth)
            renderer.DisplayToWorld()
            a, b, c, w = renderer.GetWorldPoint()
            if abs(w) < 1.e-12 or not all(math.isfinite(v) for v in (a, b, c, w)):
                return None
            points.append(cad.Vector(a / w, b / w, c / w))
        ray = points[1] - points[0]
        if ray.length <= 1.e-10:
            return None
        ray = ray.normalized()
        normal = self.plane.z_dir
        divisor = ray.dot(normal)
        if abs(divisor) <= 1.e-5:  # Edge-on sketch: use the exact numeric field.
            return None
        point = points[0] + ray * ((self.plane.origin - points[0]).dot(normal) / divisor)
        try:
            return self.stations.closest_percent(point, self.field.value())
        except (ValueError, RuntimeError):
            return None

    def _move(self, x, y):
        percent = self.station_under(x, y)
        if percent is None:
            return
        percent = min(100., max(self.field.minimum(), percent + self.offset))
        if abs(percent - self.field.value()) < 2.e-5:
            return
        if not self.moved:
            self.moved = True
            self.begin()
        with QtCore.QSignalBlocker(self.field):
            self.field.load_parameter(percent, self.field.variables)
        self._position(self.field.value())
        self.changed()

    def eventFilter(self, watched, event):
        kind = event.type()
        mouse = QtCore.Qt.MouseButton.LeftButton
        if kind == QtCore.QEvent.Type.MouseButtonPress and event.button() == mouse and self.tip is not None:
            x, y = self._pointer(event)
            if self._hits_tip(x, y) and (percent := self.station_under(x, y)) is not None:
                self.before = self.field.stored_expression() or self.field.value()
                self.offset = self.field.value() - percent
                self.moved = False
                return True
        if not self.dragging:
            return False
        if kind == QtCore.QEvent.Type.MouseMove:
            self._move(*self._pointer(event))
            return True
        if kind == QtCore.QEvent.Type.MouseButtonRelease and event.button() == mouse:
            self._move(*self._pointer(event))
            self.before = None
            if self.moved:
                self.finished()
            self.moved = False
            return True
        return False

    def cancel(self):
        if not self.dragging:
            return False
        with QtCore.QSignalBlocker(self.field):
            self.field.load_parameter(self.before, self.field.variables)
        self.before = None
        self.moved = False
        self.finished()
        return True

    def dispose(self):
        if self.events is not None:
            self.events.removeEventFilter(self)
            self.events = None
        if self.actor is not None:
            self.plotter.remove_actor(self.actor, render=False)
        self.actor = self.tip = self.stations = self.plane = self.before = None
        self.setParent(None)
        self.deleteLater()
