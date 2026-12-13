"""Native screen-space drag targets for draft sketch operations."""
from dataclasses import dataclass
import math
from time import monotonic

import numpy as np
import pyvista as pv

from UI.model.sketch_constraint_badges import ConstraintBadges


@dataclass(frozen=True)
class DraftGrip:
    key: str
    world: tuple
    origin: tuple
    initial: float | tuple
    lower: float
    upper: float
    axis: tuple = ()
    gain: float = 1.
    step: int = 0


def _vector(value):
    return np.asarray(tuple(value), dtype=float)


def draft_grip(key, point, origin, initial, lower, upper, axis=(), gain=1., step=0):
    return DraftGrip(key, tuple(point), tuple(origin), initial, lower, upper, tuple(axis), gain, step)


class GripDrag:
    """Map pointer motion to a draft number; unwrap circular angles incrementally."""

    def __init__(self, grip, screen, world, pixels_per_tick):
        self.grip = grip
        self.screen = _vector(screen)
        self.world = self.start_world = _vector(world)
        self.pixels_per_tick = pixels_per_tick
        self.sweep = grip.initial

    def _angle_delta(self, world):
        normal = _vector(self.grip.axis)
        a, b = self.world - _vector(self.grip.origin), world - _vector(self.grip.origin)
        a -= normal * float(np.dot(normal, a))
        b -= normal * float(np.dot(normal, b))
        if min(np.linalg.norm(a), np.linalg.norm(b)) < 1e-8:
            return 0.
        self.world = world
        return math.degrees(math.atan2(float(np.dot(normal, np.cross(a, b))), float(np.dot(a, b))))

    def update(self, screen, world):
        grip = self.grip
        if grip.step:
            ticks = int(round((float(screen[0]) - self.screen[0]) / self.pixels_per_tick))
            value = int(grip.initial) + ticks * grip.step
        elif grip.key in ('sweep', 'rotation'):
            angle = self.sweep + self._angle_delta(_vector(world)) / grip.gain
            self.sweep = min(grip.upper, max(grip.lower, angle))
            value = self.sweep
        elif grip.key == 'free':
            delta = _vector(world) - self.start_world
            return tuple(min(grip.upper, max(grip.lower, value + float(np.dot(delta, direction))))
                         for direction, value in zip(grip.axis, grip.initial))
        else:
            delta = _vector(world) - self.start_world
            value = grip.initial + float(np.dot(delta, grip.axis)) / grip.gain
        return min(grip.upper, max(grip.lower, value))


class ViewportDraftGrips:
    """Lightweight DPI-aware actors with no VTK pick or camera side effects."""

    def __init__(self, manager, controls):
        self.manager = manager
        self.controls = controls
        self.badges = ConstraintBadges(manager.plotter)
        self.guides = []
        self.grips = {}
        self.drag = None
        self._hovered = None
        self._press = None
        self._changed = False
        self._last_frame = -math.inf

    def clear(self):
        for actor in self.guides:
            self.manager.plotter.remove_actor(actor, render=False)
        self.guides.clear()
        self.badges.close()
        self.grips.clear()
        self._hovered = None

    def _pixels_per_tick(self):
        return 14. * self.badges.scale()

    def screen_size(self, point, plane, pixels=24.):
        renderer = self.manager.plotter.renderer
        renderer.SetWorldPoint(*point, 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        picker = self.manager._screen_to_drawing_plane
        try:
            a = picker(point, tuple(plane.z_dir), cursor=(x, y))
            b = picker(point, tuple(plane.z_dir), cursor=(x + pixels * self.badges.scale(), y))
            c = picker(point, tuple(plane.z_dir), cursor=(x, y + pixels * self.badges.scale()))
            # Avoid an unbounded guide when the sketch is nearly edge-on.
            estimate = min(np.linalg.norm(b - a), np.linalg.norm(c - a))
            return min(100_000., max(1e-5, float(estimate)))
        except ValueError:
            return 1.

    def draw(self, grips, slots, symbols, *, colors=None):
        if self.controls is None:
            return
        colors = colors or {}
        for grip in grips:
            if not self.controls.can_drag(grip.key):
                continue
            self.grips[grip.key] = grip
            slot_key = tuple(np.round(grip.world, 7))
            slot = slots.get(slot_key, 0)
            slots[slot_key] = slot + 1
            self.badges.add(grip.key, grip.world, symbols[grip.key], slot,
                            self.drag is not None and grip.key == self.drag.grip.key)
            color = colors.get(grip.key, '#428ab7')
            if color is not None and not grip.step and np.linalg.norm(_vector(grip.world) - _vector(grip.origin)) > 1e-8:
                self.line(pv.Line(grip.origin, grip.world), color)

    def line(self, geometry, color):
        self.guides.append(self.manager.plotter.add_mesh(geometry, color=color, line_width=2,
                                                         pickable=False, reset_camera=False, render=False))

    def hit(self, cursor=None):
        if not self.badges.labels:
            return None
        return self.badges.hit(self.manager.plotter.iren.get_event_position() if cursor is None else cursor)

    def begin(self, key):
        grip = self.grips[key]
        try:
            screen = self.manager.plotter.iren.get_event_position()
            world = self.manager._screen_to_sketch_plane() if not grip.step else grip.world
            self.drag = GripDrag(grip, screen, world, self._pixels_per_tick())
        except ValueError:
            return False
        self._press = _vector(screen)
        self._changed = False
        self._last_frame = -math.inf
        self.badges.style(key, selected=True)
        self.manager.plotter.render()
        return True

    def hover(self):
        if self.drag is not None:
            self.update()
            return True
        key = self.hit()
        if key == self._hovered:
            return key is not None
        if self._hovered is not None:
            self.badges.style(self._hovered)
        self._hovered = key
        if key is not None:
            self.badges.style(key, hover=True)
            self.manager.status_callback(self.controls.drag_hint(key))
        self.manager.plotter.render()
        return key is not None

    def update(self, *, final=False):
        if self.drag is None or not self.controls.can_drag(self.drag.grip.key):
            return False
        screen = self.manager.plotter.iren.get_event_position()
        if not self._changed and np.linalg.norm(_vector(screen) - self._press) < 3. * self.badges.scale():
            return False
        # Coalesce high-rate mouse reports, but never drop the release.
        now = monotonic()
        if not final and now - self._last_frame < .024:
            return self._changed
        self._last_frame = now
        try:
            world = self.manager._screen_to_sketch_plane() if not self.drag.grip.step else self.drag.grip.world
            value = self.drag.update(screen, world)
            self._changed = self.controls.set_drag_value(self.drag.grip.key, value) or self._changed
        except ValueError:
            return False
        return self._changed

    def release(self):
        if self.drag is None:
            return False
        self.update(final=True)
        changed = self._changed
        key = self.drag.grip.key
        self.drag = None
        self._press = None
        self._changed = False
        self.badges.style(key, hover=self.hit() == key)
        self.manager.plotter.render()
        return changed
