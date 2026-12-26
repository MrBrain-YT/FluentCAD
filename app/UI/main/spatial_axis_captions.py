"""Noninteractive, viewport-local captions for the 3D sketch axis tips."""
import math

import numpy as np
from vtkmodules.vtkRenderingCore import vtkTextActor


def place_axis_captions(handles, bounds, ratio):
    if not math.isfinite(ratio) or ratio <= 0.:
        return {}
    left, bottom, right, top = bounds
    gutter = 3. * ratio
    positions, placed = {}, []
    tips = np.asarray([tip for _, _, tip, _, _ in handles], dtype=float)
    for axis, start, tip, extent, priority in sorted(handles, key=lambda row: (-row[4], row[0])):
        start, tip, extent = (np.asarray(point, dtype=float) for point in (start, tip, extent))
        direction = tip - start
        length = float(np.linalg.norm(direction))
        if not math.isfinite(length) or length <= 1.e-7 or not np.isfinite(extent).all() or np.any(extent <= 0.):
            continue
        along = direction / length
        perpendicular = np.array([-along[1], along[0]])
        # First use the outside of the tip, then either side of the shaft.
        # Neither the label nor its visual margin should cover another disc.
        offset = 12. * ratio + float(np.linalg.norm(extent))
        choices = (offset * along, offset * perpendicular, -offset * perpendicular,
                   (offset + 7. * ratio) * perpendicular, -(offset + 7. * ratio) * perpendicular)
        for candidate in choices:
            center = np.rint(tip + candidate)
            lo, hi = center - extent, center + extent
            if lo[0] < left or lo[1] < bottom or hi[0] >= right or hi[1] >= top:
                continue
            nearest = np.clip(tips, lo, hi)
            if np.any(np.linalg.norm(nearest - tips, axis=1) < 10. * ratio):
                continue
            if any(np.all(lo - gutter < b) and np.all(a - gutter < hi) for a, b in placed):
                continue
            placed.append((lo, hi))
            positions[axis] = tuple(map(int, center))
            break
    return positions


def _make_caption(renderer, text):
    actor = vtkTextActor()
    actor.SetInput(text)
    actor.SetTextScaleModeToNone()
    prop = actor.GetTextProperty()
    prop.SetJustificationToCentered()
    prop.SetVerticalJustificationToCentered()
    prop.SetShadow(True)
    actor.PickableOff()
    actor.UseBoundsOff()
    actor.VisibilityOff()
    renderer.AddViewProp(actor)
    return actor


def _caption_measurement(renderer, actor, size, ratio):
    actor.GetTextProperty().SetFontSize(size)
    pixels = [0., 0.]
    actor.GetSize(renderer, pixels)
    if not all(math.isfinite(value) and value > 0. for value in pixels):
        return None
    return np.asarray(pixels, dtype=float) * .5 + ratio


class SpatialAxisCaptions:
    def __init__(self, renderer):
        self.renderer = renderer
        self.actors = {}
        self.states = {}
        self.measurements = {}

    def _actor(self, axis):
        if axis not in self.actors:
            self.actors[axis] = _make_caption(self.renderer, 'XYZ'[axis])
        return self.actors[axis]

    def _measure(self, axis, size, ratio):
        actor = self._actor(axis)
        window = self.renderer.GetRenderWindow()
        key = size, window.GetDPI() if window is not None else None
        cached = self.measurements.get(axis)
        if cached is not None and cached[0] == key:
            return cached[1]
        extent = _caption_measurement(self.renderer, actor, size, ratio)
        if extent is None:
            # Text may not yet be rendered. Keep a conservative box.
            return np.asarray([8., 10.]) * ratio
        extent += ratio
        self.measurements[axis] = (key, extent)
        return extent

    def sync(self, eligible, bounds, colors, ratio):
        size = max(1, round(13 * ratio))
        handles = [(axis, start, tip, self._measure(axis, size, ratio), priority)
                   for axis, start, tip, priority in eligible]
        positions = place_axis_captions(handles, bounds, ratio)
        for axis, actor in self.actors.items():
            if axis not in positions:
                if self.states.pop(axis, None) is not None:
                    actor.VisibilityOff()
                continue
            x, y = positions[axis]
            state = (x, y, size, colors[axis])
            if state == self.states.get(axis):
                continue
            actor.SetDisplayPosition(x, y)
            actor.GetTextProperty().SetFontSize(size)
            actor.GetTextProperty().SetColor(*colors[axis])
            actor.VisibilityOn()
            self.states[axis] = state

    def occupied_bounds(self, ratio):
        occupied = []
        for axis, (x, y, size, _) in self.states.items():
            center = np.asarray([x, y], dtype=float)
            extent = self._measure(axis, size, ratio) + 2. * ratio
            occupied.append((center - extent, center + extent))
        return occupied

    def close(self):
        for actor in self.actors.values():
            self.renderer.RemoveViewProp(actor)
        self.actors.clear()
        self.states.clear()
        self.measurements.clear()


def plane_caption_position(polygon, extent, blockers=()):
    polygon = np.asarray(polygon, dtype=float)
    extent = np.asarray(extent, dtype=float)
    if (polygon.ndim != 2 or polygon.shape[1] != 2 or len(polygon) < 3 or not np.isfinite(polygon).all()
            or extent.shape != (2,) or not np.isfinite(extent).all() or np.any(extent <= 0.)):
        return None
    directions = np.roll(polygon, -1, axis=0) - polygon
    area_twice = float(np.sum(polygon[:, 0] * directions[:, 1] - polygon[:, 1] * directions[:, 0]))
    if abs(area_twice) <= 1.e-7:
        return None
    sign = np.sign(area_twice)
    center = polygon.mean(axis=0)
    # Try a few convex interior stations to avoid an adjacent axis caption.
    candidates = [center, *(center * .72 + .28 * vertex for vertex in polygon)]
    offsets = np.asarray([(-1., -1.), (-1., 1.), (1., 1.), (1., -1.)]) * extent
    for target in candidates:
        target = np.rint(target)
        lo, hi = target - extent, target + extent
        if any(np.all(lo < b) and np.all(a < hi) for a, b in blockers):
            continue
        rel = target[None, None, :] + offsets[:, None, :] - polygon[None, :, :]
        cross = directions[None, :, 0] * rel[:, :, 1] - directions[None, :, 1] * rel[:, :, 0]
        if np.all(sign * cross >= -1.e-7):
            return tuple(map(int, target))
    return None


class SpatialPlaneCaption:
    def __init__(self, renderer):
        self.renderer = renderer
        self.actor = None
        self.state = None
        self.metrics = {}

    def sync(self, name, polygon, blockers, ratio, color):
        if name is None or polygon is None:
            self.hide()
            return
        if self.actor is None:
            self.actor = _make_caption(self.renderer, name)
        actor = self.actor
        size = max(1, round(9 * ratio))
        window = self.renderer.GetRenderWindow()
        key = name, size, window.GetDPI() if window is not None else None
        if actor.GetInput() != name:
            actor.SetInput(name)
        extent = self.metrics.get(key)
        if extent is None:
            extent = _caption_measurement(self.renderer, actor, size, ratio)
            if extent is None:
                self.hide()
                return
            self.metrics[key] = extent
        center = plane_caption_position(polygon, extent, blockers)
        if center is None:
            self.hide()
            return
        state = name, center, size, color
        if state != self.state:
            actor.SetDisplayPosition(*center)
            prop = actor.GetTextProperty()
            prop.SetFontSize(size)
            prop.SetColor(*color)
            actor.VisibilityOn()
            self.state = state

    def hide(self):
        if self.actor is not None and self.state is not None:
            self.actor.VisibilityOff()
        self.state = None

    def close(self):
        if self.actor is not None:
            self.renderer.RemoveViewProp(self.actor)
            self.actor = None
        self.state = None
        self.metrics.clear()
