"""Viewport conversion for an explicitly selected one-axis Form edit."""

import numpy as np


def camera_pose(view):
    cam = view.camera
    return (tuple(cam.GetPosition()), tuple(cam.GetFocalPoint()), tuple(cam.GetViewUp()),
            cam.GetParallelProjection(), cam.GetParallelScale(), cam.GetViewAngle(),
            tuple(cam.GetWindowCenter()), tuple(view.ren_win.GetSize()), view.width(), view.height())


def project(view, point):
    renderer = view.renderer
    renderer.SetWorldPoint(*map(float, point), 1.)
    renderer.WorldToDisplay()
    x, y, z = renderer.GetDisplayPoint()
    width, height = view.ren_win.GetSize()
    if width <= 1 or height <= 1 or view.width() <= 0 or view.height() <= 0:
        return None
    if not np.isfinite((x, y, z)).all() or not 0. <= z <= 1.:
        return None
    return np.array((x * view.width() / width, (height - 1 - y) * view.height() / height, z))


def viewport_ray(view, xy):
    renderer = view.renderer
    w, h = view.ren_win.GetSize()
    x, y = xy
    x, y = x * w / view.width(), h - 1 - y * h / view.height()
    ends = []
    for z in (0., 1.):
        renderer.SetDisplayPoint(float(x), float(y), z)
        renderer.DisplayToWorld()
        a, b, c, divisor = renderer.GetWorldPoint()
        if abs(divisor) < 1.e-14 or not np.isfinite((a, b, c, divisor)).all():
            return None
        ends.append(np.array((a, b, c)) / divisor)
    ray = ends[1] - ends[0]
    length = np.linalg.norm(ray)
    return None if not np.isfinite(length) or length < 1.e-10 else (ends[0], ray / length)


class BezierPlaneDrag:
    """Intersect each pointer ray with the fixed plane through an authored pole."""

    def __init__(self, view, cursor, world, axes):
        self.view = view
        self.world = np.asarray(world, dtype=float)
        self.axes = np.asarray(axes, dtype=float)
        if (self.world.shape != (3,) or self.axes.shape != (2, 3) or not np.isfinite(self.world).all()
                or not np.isfinite(self.axes).all()
                or not np.allclose(self.axes @ self.axes.T, np.eye(2), rtol=0., atol=1.e-8)):
            raise ValueError('The V pole needs a valid support frame.')
        self.normal = np.cross(*self.axes)
        self.pose = camera_pose(view)
        self.start = self._hit(cursor)
        if self.start is None:
            raise ValueError('Turn the view toward the support plane before dragging the V pole.')

    def _hit(self, cursor):
        if self.view.width() < 2 or self.view.height() < 2 or not self.view.rect().contains(cursor.toPoint()):
            return None
        ray = viewport_ray(self.view, (cursor.x(), cursor.y()))
        if ray is None:
            return None
        origin, direction = ray
        projection = float(direction @ self.normal)
        if abs(projection) < .087:
            return None
        station = float((self.world - origin) @ self.normal) / projection
        if not np.isfinite(station) or station <= 0.:
            return None
        return origin + station * direction

    def delta(self, cursor):
        if camera_pose(self.view) != self.pose:
            return None
        target = self._hit(cursor)
        if target is None:
            return None
        xy = self.axes @ (target - self.start)
        return tuple(map(float, xy)) if np.isfinite(xy).all() else None


class BezierZDrag:
    """Measure signed motion along a local axis under either camera projection."""

    def __init__(self, view, cursor, world, reference_length, normal=(0., 0., 1.), *, minimum_view_dot=.087):
        self.view = view
        self.world = np.asarray(world, dtype=float)
        self.normal = np.asarray(normal, dtype=float)
        norm = np.linalg.norm(self.normal)
        if (self.world.shape != (3,) or self.normal.shape != (3,) or not np.isfinite(self.world).all()
                or not np.isfinite(norm) or norm <= 1.e-12
                or not np.isfinite(reference_length) or reference_length <= 0.):
            raise ValueError('Invalid control point or drag direction.')
        self.normal = self.normal / norm
        self.pose = camera_pose(view)
        direction = abs(float(np.dot(view.camera.GetDirectionOfProjection(), self.normal)))
        start = project(view, self.world)
        # Prefer an in-frustum signed witness; the positive endpoint can be clipped.
        tip = project(view, self.world + reference_length * self.normal)
        sign = 1.
        if tip is None:
            tip = project(view, self.world - reference_length * self.normal)
            sign = -1.
        if not minimum_view_dot <= direction <= .985 or start is None or tip is None:
            raise ValueError('Orbit away from the top or edge-on view to drag along Z.')
        delta = sign * (tip[:2] - start[:2])
        pixels = np.linalg.norm(delta)
        if pixels < 3.:
            raise ValueError('Zoom in or orbit to make the drag direction visible.')
        self.start = start[:2]
        self.screen_axis = delta / pixels
        self.press = np.array((cursor.x(), cursor.y()))
        if self._along_axis(self.start) is None:
            raise ValueError('Orbit to make the drag direction visible.')

    def _along_axis(self, xy):
        result = viewport_ray(self.view, xy)
        if result is None:
            return None
        origin, ray = result
        cos = float(np.dot(self.normal, ray))
        denom = 1. - cos * cos
        if denom <= 1.e-4:
            return None
        offset = origin - self.world
        t = (float(np.dot(offset, self.normal)) - cos * float(np.dot(offset, ray))) / denom
        s = cos * t - float(np.dot(offset, ray))
        return t if np.isfinite(t) and np.isfinite(s) and s >= 0. else None

    def delta(self, position):
        if camera_pose(self.view) != self.pose:
            return None
        motion = np.array((position.x(), position.y())) - self.press
        if not np.isfinite(motion).all():
            return None
        baseline = self._along_axis(self.start)
        target = self._along_axis(self.start + np.dot(motion, self.screen_axis) * self.screen_axis)
        return None if baseline is None or target is None else target - baseline
