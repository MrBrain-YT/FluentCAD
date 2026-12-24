"""One witnessed outward-normal handle for an exact, pinned axial end cap."""
from dataclasses import dataclass

import build123d as cad
import numpy as np
from PySide6 import QtCore

from UI.main.arrow_hit_filter import ArrowHitFilter
from UI.main.extrude_handle import (add_outline_arrow, cursor_position, move_gizmo_unit,
                                   observe_arrow_camera, remove_outline_arrow)
from UI.main.move_plane_handle import pointer_on_plane, viewport_projection_stamp
from UI.model.incremental_move import incremented_value
from UI.model.move_axial_caps import normal_cap_motion, review_axial_cap_motions


ARROW = 'face_edit_axial_cap_arrow'


def reviewed_cap_arrow(dialog, index):
    face = dialog.topology.faces[index]
    if face.geom_type != cad.GeomType.PLANE:
        return None
    references = dialog._target_references([index], pinned=True)
    reference, = references
    # Certify a genuine native end support independently of the entered
    # distance. In particular, zero is a valid starting position for a drag
    # even though it is not itself a model edit.
    span = dialog.source.bounding_box().diagonal
    trial = min(1., max(1e-4, span * .002))
    for distance in (trial, -trial):
        try:
            motion = normal_cap_motion(dialog.source, index, distance)
            review_axial_cap_motions(dialog.source, [motion])
        except (ValueError, RuntimeError):
            continue
        return reference, np.asarray(tuple(face.center())), np.asarray(tuple(face.normal_at().normalized()))
    return None


@dataclass
class AxialPointerDrag:
    origin: np.ndarray
    axis: np.ndarray
    plane: np.ndarray
    start: np.ndarray
    view: tuple
    initial: float
    pending: float

    @classmethod
    def begin(cls, renderer, cursor, origin, axis, distance):
        view = np.asarray(renderer.GetActiveCamera().GetDirectionOfProjection(), dtype=float)
        normal = view - axis * np.dot(view, axis)
        length = np.linalg.norm(normal)
        if length < .26:
            return None  # The arrow has no trustworthy screen direction.
        normal /= length
        point = pointer_on_plane(renderer, cursor, origin, normal)
        if point is None or not np.isfinite(point).all():
            return None
        return cls(origin, axis, normal, point, viewport_projection_stamp(renderer), distance, distance)

    def update(self, renderer, cursor, increments, lower, upper):
        if self.view != viewport_projection_stamp(renderer):
            return False
        point = pointer_on_plane(renderer, cursor, self.origin, self.plane)
        if point is None or not np.isfinite(point).all():
            return False
        delta = float(np.dot(point - self.start, self.axis))
        distance = incremented_value(self.initial, delta, increments)
        if not lower <= distance <= upper or abs(distance - self.pending) < 1e-8:
            return False
        self.pending = distance
        return True


class AxialCapHandle:
    def __init__(self, dialog, target, witness):
        self.dialog = dialog
        self.index, self.group = target
        self.plotter = dialog.manager.plotter
        self.reference, self.origin, self.normal = witness
        self.gesture = None
        self.hovered = False
        self.hit_filter = ArrowHitFilter(self, hover=self.hover)
        self.dialog.manager._viewport_overlay_renderer()
        observe_arrow_camera(self)
        self.sync(render=False)

    def sync(self, render=True):
        self.hit_filter.segments.clear()
        renderer = self.plotter.renderer
        direction = np.asarray(renderer.GetActiveCamera().GetDirectionOfProjection())
        if abs(np.dot(direction, self.normal)) >= .965:
            remove_outline_arrow(self.plotter, ARROW)
        else:
            distance = self.gesture.pending if self.gesture else self.dialog.cap_distance.value()
            point = self.origin + distance * self.normal
            length = max(move_gizmo_unit(self.plotter, point) * 55., 1e-6)
            tip = point + self.normal * length
            add_outline_arrow(self.plotter, ARROW, point, tip, self.normal, length * .35, compact=True)
            self.hit_filter.segments['normal'] = (tip - self.normal * length * .35, tip)
            self._style_arrow()
        if render:
            self.plotter.render()

    def _style_arrow(self):
        actors = getattr(self.plotter, '_fluent_arrow_actors', {}).get(ARROW)
        if actors:
            color = (.61, .84, 1.) if self.hovered or self.gesture is not None else (.89, .93, .95)
            actors[-1].GetProperty().SetColor(*color)

    def hover(self, key):
        selected = key == 'normal'
        if selected != self.hovered:
            self.hovered = selected
            self._style_arrow()
            self.plotter.render()

    def matches_target(self, target):
        return target is not None and self.index == target[0] and self.group is target[1]

    def start_drag(self, _key):
        if not self.dialog.current() or not self.matches_target(self.dialog.cap_handle_target()):
            return False
        field = self.dialog.cap_distance
        if field.lineEdit().isModified() or not field.hasAcceptableInput() or field.stored_expression() is not None:
            return False
        distance = field.value()
        renderer = self.plotter.renderer
        self.gesture = AxialPointerDrag.begin(renderer, cursor_position(self),
                                             self.origin + self.normal * distance, self.normal, distance)
        if self.gesture is not None:
            self.dialog.ok.setEnabled(False)
            self.dialog.message.setText(self.dialog.translate('Release to review the exact cap movement.'))
        return self.gesture is not None

    def drag(self, _key):
        if self.gesture is None:
            return
        field = self.dialog.cap_distance
        if self.gesture.update(self.plotter.renderer, cursor_position(self), self.dialog.manager.move_increments,
                               field.minimum(), field.maximum()):
            self.sync()

    def end_drag(self):
        gesture, self.gesture = self.gesture, None
        if gesture is None:
            return
        field = self.dialog.cap_distance
        if (self.dialog.current() and self.matches_target(self.dialog.cap_handle_target())
                and gesture.view == viewport_projection_stamp(self.plotter.renderer)
                and field.value() == gesture.initial and field.stored_expression() is None
                and not field.lineEdit().isModified() and field.hasAcceptableInput()):
            with QtCore.QSignalBlocker(field):
                field.load_parameter(gesture.pending, field.variables)
        self.dialog.refresh()

    def reset_during_refresh(self):
        self.gesture = None
        self.hit_filter.active = None
        self._pointer_position = None
        self.hovered = False
        self.sync(render=False)

    def close(self):
        self.gesture = None
        self._camera_timer.stop()
        self.plotter.camera.RemoveObserver(self._camera_observer)
        self.hit_filter.dispose()
        remove_outline_arrow(self.plotter, ARROW)
