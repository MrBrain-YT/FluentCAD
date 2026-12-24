"""Handle clicks on the projected arrow shaft as well as its head."""
import numpy as np
from PySide6 import QtCore

from UI.main.move_plane_handle import quad_hit_distance


def segment_distance(point, start, end):
    point, start, end = (np.asarray(value, dtype=float)[:2] for value in (point, start, end))
    axis = end - start
    length2 = float(np.dot(axis, axis))
    t = max(0., min(1., float(np.dot(point - start, axis) / length2))) if length2 > 1e-12 else 0.
    return float(np.linalg.norm(point - (start + t * axis)))


class ArrowHitFilter(QtCore.QObject):
    def __init__(self, handle, *, hover=None):
        super().__init__(handle.plotter)
        self.handle, self.plotter = handle, handle.plotter
        self.segments, self.quads, self.grips = {}, {}, {}
        self.active = None
        self.hover = hover
        self.plotter.installEventFilter(self)

    def cursor(self, event):
        ratio = self.plotter.devicePixelRatioF()
        pos = event.position()
        return (pos.x() * ratio, (self.plotter.height() - pos.y()) * ratio)

    def project(self, point):
        renderer = self.plotter.renderer
        renderer.SetWorldPoint(*map(float, point), 1.)
        renderer.WorldToDisplay()
        return renderer.GetDisplayPoint()[:2]

    def _segment_at(self, pos, ratio):
        candidates = ((segment_distance(pos, self.project(start), self.project(end)), key)
                      for key, (start, end) in self.segments.items())
        distance, key = min(candidates, default=(float('inf'), None))
        return key if distance <= 9 * ratio else None

    def _grip_at(self, pos, ratio):
        hits = []
        renderer = self.plotter.renderer
        for key, (point, radius) in self.grips.items():
            renderer.SetWorldPoint(*map(float, point), 1.)
            renderer.WorldToDisplay()
            x, y, depth = renderer.GetDisplayPoint()
            distance = np.hypot(pos[0] - x, pos[1] - y)
            if 0. <= depth <= 1. and distance <= radius * ratio:
                hits.append((distance, key))
        return min(hits)[1] if hits else None

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.LeftButton:
            pos = self.cursor(event)
            ratio = self.plotter.devicePixelRatioF()
            if (key := self._grip_at(pos, ratio)) is not None:
                self.handle._pointer_position = pos
                if self.handle.start_drag(key):
                    self.active = key
                    return True
                self.handle._pointer_position = None
            planes = [(distance, key) for key, corners in self.quads.items()
                      if (distance := quad_hit_distance(pos, [self.project(p) for p in corners], ratio)) is not None]
            if planes:
                _, key = min(planes)
                self.handle._pointer_position = pos
                if self.handle.start_drag(key):
                    self.active = key
                    return True
                self.handle._pointer_position = None
            key = self._segment_at(pos, ratio)
            if self.hover is not None:
                self.hover(key)
            if key is not None:
                self.handle._pointer_position = pos
                # Most legacy shaft handlers implicitly accept; new controls
                # can explicitly refuse a stale or unsafe gesture.
                if self.handle.start_drag(key) is not False:
                    self.active = key
                    return True
                self.handle._pointer_position = None
        if self.active is not None and kind == QtCore.QEvent.MouseMove:
            self.handle._pointer_position = self.cursor(event)
            self.handle.drag(self.active)
            return True
        if self.active is not None and kind == QtCore.QEvent.MouseButtonRelease and event.button() == QtCore.Qt.LeftButton:
            handle = self.handle
            handle._pointer_position = self.cursor(event)
            handle.drag(self.active)
            self.active = None
            handle.end_drag()
            handle._pointer_position = None
            if self.hover is not None:
                self.hover(self._segment_at(self.cursor(event), self.plotter.devicePixelRatioF()))
            return True
        if self.hover is not None:
            # Do not consume passive movements: the viewer still gets its own
            # model hover/selection events. Ignore drags owned by other tools.
            if kind == QtCore.QEvent.MouseMove and event.buttons() == QtCore.Qt.NoButton:
                self.hover(self._segment_at(self.cursor(event), self.plotter.devicePixelRatioF()))
            elif kind == QtCore.QEvent.Leave:
                self.hover(None)
        return False

    def dispose(self):
        self.plotter.removeEventFilter(self)
        self.setParent(None)
        self.hover = None
        self.active = None
        self.handle = None
        self.plotter = None
        self.deleteLater()
