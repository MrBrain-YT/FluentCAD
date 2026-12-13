"""Non-pickable image placement controls over the drafted raster quad."""
from dataclasses import dataclass
import math

import numpy as np
from PySide6 import QtCore

from UI.main.move_plane_handle import pointer_on_plane
from UI.model.canvas_image import MAX_WIDTH_MM, canvas_corners
from UI.model.sketch_constraint_badges import ConstraintBadges


@dataclass(frozen=True)
class CanvasGripFrame:
    x: float
    y: float
    width: float
    height: float
    angle: float
    lock: bool

    def change(self, key, start, target):
        anchor = np.array((self.x, self.y))
        old, new = start - anchor, target - anchor
        if key == 'move':
            x, y = anchor + target - start
            return float(x), float(y), self.width, self.height, self.angle
        if key == 'rotate':
            if min(np.linalg.norm(old), np.linalg.norm(new)) < 1e-8:
                return None
            delta = math.degrees(math.atan2(float(old[0] * new[1] - old[1] * new[0]), float(old @ new)))
            angle = (self.angle + delta + 180.) % 360. - 180.
            return self.x, self.y, self.width, self.height, angle
        angle = math.radians(self.angle)
        axis_x, axis_y = np.array((math.cos(angle), math.sin(angle))), np.array((-math.sin(angle), math.cos(angle)))
        delta = target - start
        width, height = self.width, self.height
        if key in ('width', 'size'):
            width += float(delta @ axis_x)
        if key in ('height', 'size'):
            height += float(delta @ axis_y)
        if self.lock:
            if key == 'size':
                diagonal = self.width * axis_x + self.height * axis_y
                factor = 1. + float(delta @ diagonal) / float(diagonal @ diagonal)
            elif key == 'width':
                factor = width / self.width
            else:
                factor = height / self.height
            low = .0001 / min(self.width, self.height)
            high = MAX_WIDTH_MM / max(self.width, self.height)
            factor = min(high, max(low, factor))
            width, height = self.width * factor, self.height * factor
        return self.x, self.y, width, height, self.angle


class CanvasPlacementGrips:
    def __init__(self, dialog, plotter):
        self.dialog, self.plotter = dialog, plotter
        self.badges = ConstraintBadges(plotter)
        self.plane = self.drag = self.hover = None

    def refresh(self, draft, plane):
        self.badges.close()
        if plane != self.plane:
            self.drag = self.hover = None
        self.plane = plane
        if plane is None or draft is None or not draft.visible or draft.opacity <= 0.:
            self.drag = self.hover = None
            return
        start, right, corner, top = canvas_corners(draft, plane)
        handles = {'move': (start, 'move_plane'), 'width': ((right + corner) * .5, 'move_axis_x'),
                   'height': ((top + corner) * .5, 'move_axis_y'), 'size': (corner, 'pattern_distance'),
                   'rotate': (start + (top - start) * 1.2 + (corner - top) * .2, 'pattern_sweep')}
        for mode, (point, symbol) in handles.items():
            selected = self.drag is not None and self.drag[0] == mode
            self.badges.add(mode, tuple(point), symbol, 0, selected)
            if self.hover == mode and self.drag is None:
                self.badges.style(mode, hover=True)

    def location(self):
        if self.plane is None:
            return None
        cursor = self.plotter.iren.get_event_position()
        point = pointer_on_plane(self.plotter.renderer, cursor, self.plane.origin, self.plane.normal)
        if point is None:
            return None
        offset = point - np.asarray(self.plane.origin)
        axis_x = np.asarray(self.plane.x_axis)
        return np.array((offset @ axis_x, offset @ np.cross(self.plane.normal, axis_x)))

    def click(self):
        mode = self.badges.hit(self.plotter.iren.get_event_position())
        if mode is None:
            return False
        point = self.location()
        if point is None:
            self.dialog.error.setText('Rotate the view to face the selected plane before dragging a handle.')
            return False
        image = self.dialog.result_image()
        self.drag = (mode, point, CanvasGripFrame(image.x_mm, image.y_mm, image.width_mm,
                                                 image.height_mm, image.rotation_deg,
                                                 self.dialog.aspect.isChecked()))
        self.badges.style(mode, selected=True)
        self.plotter.render()
        return True

    def move(self):
        if self.drag is None:
            hover = self.badges.hit(self.plotter.iren.get_event_position())
            if hover != self.hover:
                self.badges.style(self.hover)
                self.badges.style(hover, hover=True)
                self.hover = hover
                self.plotter.render()
            return
        mode, start, frame = self.drag
        if (point := self.location()) is None or (values := frame.change(mode, start, point)) is None:
            return
        dialog = self.dialog
        fields = dialog.x, dialog.y, dialog.width, dialog.height, dialog.rotation
        blockers = [QtCore.QSignalBlocker(field) for field in fields]
        for field, value in zip(fields, values, strict=True):
            field.setValue(value)
        dialog.sync_aspect()
        del blockers
        dialog.draft_changed.emit()

    def release(self):
        if self.drag is not None:
            self.move()
            mode = self.drag[0] if self.drag is not None else None
            self.drag = None
            self.badges.style(mode)
            self.plotter.render()

    def close(self):
        self.badges.close()
        self.drag = self.hover = self.plane = None
