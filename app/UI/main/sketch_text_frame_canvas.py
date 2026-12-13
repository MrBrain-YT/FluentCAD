"""Draw and resize the text frame in the live sketch's local coordinate frame."""
from dataclasses import dataclass
import math
from time import monotonic

import numpy as np
from PySide6 import QtCore

from UI.model.sketch_constraint_badges import ConstraintBadges


@dataclass(frozen=True)
class FrameDraft:
    x: float
    y: float
    width: float
    height: float

    @classmethod
    def corners(cls, first, second):
        a, b = tuple(first), tuple(second)
        if len(a) != 2 or len(b) != 2 or not all(math.isfinite(value) for value in (*a, *b)):
            raise ValueError('Pick two finite corners on the sketch plane.')
        width, height = abs(b[0] - a[0]), abs(b[1] - a[1])
        values = min(a[0], b[0]), min(a[1], b[1]), width, height
        if min(width, height) < .001 or max(map(abs, values)) > 1e6:
            raise ValueError('The text frame needs a positive width and height in the supported range.')
        return cls(*values)

    def resized(self, key, delta):
        dx, dy = delta
        limit = lambda value: max(-1e6, min(1e6, value))
        extent = lambda value: max(.001, min(1e6, value))
        x = limit(self.x + dx) if key == 'move' else self.x
        y = limit(self.y + dy) if key == 'move' else self.y
        width = extent(self.width + dx) if key in ('width', 'size') else self.width
        height = extent(self.height + dy) if key in ('height', 'size') else self.height
        return FrameDraft(x, y, width, height)

    def values(self):
        return self.x, self.y, self.width, self.height


class TextFrameCanvas:
    def __init__(self, dialog):
        self.dialog = dialog
        self.manager = dialog.manager
        self.plotter = self.manager.plotter
        self.badges = ConstraintBadges(self.plotter)
        self.preview = []
        self.first = None
        self.picking = False
        self.drag = None
        self._legacy_lock = False
        self.active = False
        self.hover = None
        self.last_frame = -math.inf

    def begin(self):
        manager = self.manager
        if (manager.interaction_locked or manager.operation_scene_click is not None
                or manager.operation_scene_hover is not None or manager.operation_scene_release is not None):
            return False
        self._legacy_lock = manager.interaction_locked
        manager.interaction_locked = True
        manager.operation_scene_click = self.click
        manager.operation_scene_hover = self.move
        manager.operation_scene_release = self.release
        self.active = True
        self.dialog.update_preview()
        return True

    def _current(self):
        return (self.active and self.manager.plotter is self.plotter
                and self.manager.history_edit_graph is self.dialog.graph
                and self.manager.history_edit_id == self.dialog.feature_id)

    def _enabled(self):
        frame = self.dialog.frame_toggle
        return self._current() and frame is not None and frame.isChecked()

    def _fields(self):
        return self.dialog.x, self.dialog.y, self.dialog.frame_width, self.dialog.frame_height

    def _keys(self, key):
        return {'move': (0, 1), 'width': (2,), 'height': (3,), 'size': (2, 3)}[key]

    def _available(self, key):
        fields = self._fields()
        return all(not isinstance(self.dialog._authored(fields[i]), str) for i in self._keys(key))

    def _plane(self):
        return self.dialog.graph.results[self.dialog.feature_id].plane

    def _location(self, *, snap=False):
        plane = self._plane()
        if snap:
            solved = self.dialog.graph.results[self.dialog.feature_id].constraint_status
            if solved is not None:
                # The viewport displays an uncommitted candidate, which can
                # contain a newly authored text anchor. Snap only to points
                # from the real draft captured when this editor opened.
                hidden_draft_names = self.manager.history_point_actors.keys() - solved.points.keys()
                name = self.manager._history_handle_at_cursor(named_only=True, excluded=hidden_draft_names)
                if name is not None:
                    return np.asarray(solved.points[name], dtype=float)
        point = self.manager._screen_to_drawing_plane(tuple(plane.origin), tuple(plane.z_dir))
        return np.asarray(tuple(plane.to_local_coords(tuple(point)))[:2])

    def _frame(self):
        return FrameDraft(*(field.value() for field in self._fields()))

    def _write(self, frame, indices, *, finish=False):
        fields = self._fields()
        desired = frame.values()
        if all(fields[i].value() == round(desired[i], fields[i].decimals()) for i in indices) and not finish:
            return False
        blockers = [QtCore.QSignalBlocker(fields[i]) for i in indices]
        for i in indices:
            fields[i].setValue(desired[i])
        del blockers
        if finish:
            self.dialog.update_preview()
        else:
            self.dialog.timer.start()
        return True

    def clear(self):
        self.badges.close()
        self.hover = None
        self._clear_wire()

    def _clear_wire(self):
        while self.preview:
            self.plotter.remove_actor(self.preview.pop(), render=False)

    def show(self, frame, plane):
        self.badges.close()
        if not self._enabled() or self.picking:
            return
        x, y, w, h = frame.values()
        kinds = {'move': ((x, y), 'move_plane'), 'width': ((x + w, y + h / 2.), 'move_axis_x'),
                 'height': ((x + w / 2., y + h), 'move_axis_y'), 'size': ((x + w, y + h), 'pattern_distance')}
        for key, ((u, v), symbol) in kinds.items():
            if self._available(key):
                self.badges.add(key, tuple(plane.from_local_coords((u, v, 0.))), symbol, 0,
                                self.drag is not None and self.drag[0] == key)

    def start_picking(self):
        if not self._enabled():
            return False
        if not all(self._available(option) for option in ('move', 'size')):
            self.dialog.frame_note.setText('Replace the position and size expressions explicitly before drawing the frame.')
            return False
        self.first = None
        self.picking = True
        self.clear()
        self.dialog.frame_note.setText('Click one corner of the text frame, then its opposite corner.')
        self.plotter.render()
        return True

    def click(self):
        if not self._enabled():
            return False
        if self.picking:
            if not all(self._available(option) for option in ('move', 'size')):
                self.dialog.frame_note.setText('Replace the position and size expressions explicitly before drawing the frame.')
                return False
            try:
                point = self._location(snap=True)
                if self.first is None:
                    self.first = point
                    self.dialog.frame_note.setText('Click the opposite corner of the text frame.')
                    return True
                frame = FrameDraft.corners(self.first, point)
            except ValueError as exc:
                self.dialog.frame_note.setText(str(exc))
                return False
            self.first = None
            self.picking = False
            self._clear_wire()
            self._write(frame, range(4), finish=True)
            return True
        if (key := self.badges.hit(self.plotter.iren.get_event_position())) is not None and self._available(key):
            try:
                self.drag = key, self._location(), self._frame()
            except ValueError as exc:
                self.dialog.frame_note.setText(str(exc))
                return False
            self.last_frame = -math.inf
            self.badges.style(key, selected=True)
            self.plotter.render()
            return True
        return False

    def _draw_pick(self):
        self._clear_wire()
        try:
            frame = FrameDraft.corners(self.first, self._location(snap=True))
        except ValueError:
            self.plotter.render()
            return
        from build123d import Edge

        plane = self._plane()
        x, y, w, h = frame.values()
        corners = [plane.from_local_coords((u, v, 0.)) for u, v in
                   ((x, y), (x + w, y), (x + w, y + h), (x, y + h))]
        for start, finish in zip(corners, (*corners[1:], corners[0])):
            self.preview.append(self.manager.draw_sketch_edge(Edge.make_line(start, finish), '#48cdbb', 2, pickable=False))
        self.plotter.render()

    def move(self):
        if not self._enabled():
            return
        if self.drag is not None:
            now = monotonic()
            if now - self.last_frame >= .024:
                self.last_frame = now
                self._drag_frame()
        elif self.picking and self.first is not None:
            self._draw_pick()
        elif not self.picking:
            key = self.badges.hit(self.plotter.iren.get_event_position())
            if key != self.hover:
                self.badges.style(self.hover)
                self.badges.style(key, hover=True)
                self.hover = key
                self.plotter.render()

    def _drag_frame(self, *, finish=False):
        key, start, frame = self.drag
        if not self._available(key):
            return False
        try:
            delta = self._location() - start
        except ValueError:
            return False
        return self._write(frame.resized(key, delta), self._keys(key), finish=finish)

    def release(self):
        if self.drag is None:
            return
        key = self.drag[0]
        if self._enabled():
            self._drag_frame(finish=True)
        self.drag = None
        self.badges.style(key)
        self.plotter.render()

    def close(self):
        self.clear()
        manager = self.manager
        if manager.operation_scene_click == self.click:
            manager.operation_scene_click = None
            manager.operation_scene_hover = None
            manager.operation_scene_release = None
            manager.interaction_locked = self._legacy_lock
        self.active = False
