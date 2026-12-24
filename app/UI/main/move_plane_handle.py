"""Screen picking and exact world motion for a Move/Copy plane handle."""
from dataclasses import dataclass

import numpy as np
import pyvista as pv
from pyvista import Color


MOVE_PLANES = {'XY': '#447dd0', 'YZ': '#d9534c', 'XZ': '#43ad67'}
PLANE_HIGHLIGHTS = {key: Color(shade).float_rgb for key, shade in MOVE_PLANES.items()}
PLANE_COLOR = Color('#e3edf2').float_rgb


def plane_axes(key):
    return tuple('XYZ'.index(axis) for axis in key)


def plane_quad(center, length, key):
    first, second = np.eye(3)[list(plane_axes(key))]
    return np.asarray([center + length * (x * first + y * second)
                       for x, y in ((.22, .22), (.45, .22), (.45, .45), (.22, .45))])


def quad_hit_distance(cursor, points, ratio=1.):
    points = np.asarray(points, dtype=float)
    if points.shape != (4, 2) or not np.isfinite(points).all():
        return None
    x, y = points.T
    doubled_area = abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))
    # An almost edge-on plane should not steal clicks from an axis arrow.
    if doubled_area < 48. * ratio ** 2:
        return None
    vector = np.roll(points, -1, axis=0) - points
    delta = np.asarray(cursor) - points
    cross = vector[:, 0] * delta[:, 1] - vector[:, 1] * delta[:, 0]
    if np.any(cross < -1e-8) and np.any(cross > 1e-8):
        return None
    return float(np.linalg.norm(np.mean(points, axis=0) - np.asarray(cursor)))


def pointer_on_plane(renderer, cursor, origin, normal):
    def unproject(z):
        renderer.SetDisplayPoint(float(cursor[0]), float(cursor[1]), z)
        renderer.DisplayToWorld()
        point = np.asarray(renderer.GetWorldPoint(), dtype=float)
        if not np.isfinite(point).all() or abs(point[3]) < 1e-12:
            return None
        return point[:3] / point[3]

    start, end = unproject(0.), unproject(1.)
    if start is None or end is None:
        return None
    ray = end - start
    length = np.linalg.norm(ray)
    denominator = np.dot(ray, normal)
    if length <= 1e-9 or abs(denominator) < .035 * length:
        return None
    return start + np.dot(np.asarray(origin) - start, normal) / denominator * ray


def viewport_projection_stamp(renderer):
    camera = renderer.GetActiveCamera()
    # Ignore clipping range: a moved preview body can change its near/far
    # planes without changing the ray through the cursor.
    return (renderer.GetOrigin(), renderer.GetSize(), camera.GetPosition(), camera.GetFocalPoint(),
            camera.GetViewUp(), camera.GetParallelProjection(), camera.GetParallelScale(),
            camera.GetViewAngle(), camera.GetWindowCenter())


@dataclass(frozen=True)
class ScreenPlaneDrag:
    origin: np.ndarray
    normal: np.ndarray
    right: np.ndarray
    up: np.ndarray
    start: np.ndarray
    view: tuple

    @classmethod
    def begin(cls, renderer, cursor, origin):
        camera = renderer.GetActiveCamera()
        normal = np.asarray(camera.GetDirectionOfProjection(), dtype=float)
        right = np.cross(normal, camera.GetViewUp())
        length = np.linalg.norm(right)
        if not np.isfinite(length) or length < 1e-8:
            return None
        right /= length
        up = np.cross(right, normal)
        origin = np.asarray(origin, dtype=float).copy()
        start = pointer_on_plane(renderer, cursor, origin, normal)
        if start is None or not np.isfinite(start).all():
            return None
        return cls(origin, normal, right, up, start, viewport_projection_stamp(renderer))

    def displacement(self, renderer, cursor, increments):
        from UI.model.incremental_move import incremented_value

        if viewport_projection_stamp(renderer) != self.view:
            return None  # Don't let an external camera/viewport change jump the object.
        position = pointer_on_plane(renderer, cursor, self.origin, self.normal)
        if position is None or not np.isfinite(position).all():
            return None
        change = position - self.start
        # Snap the two screen-plane coordinates, never the independent world
        # XYZ values. World-axis snapping could move the grip in depth.
        x = incremented_value(0., float(np.dot(change, self.right)), increments)
        y = incremented_value(0., float(np.dot(change, self.up)), increments)
        return x * self.right + y * self.up


class MovePlaneQuads:
    def __init__(self, plotter):
        self.plotter, self.entries = plotter, {}

    def update(self, key, points, *, visible=True, active=False):
        if key in self.entries:
            mesh, actor, _ = self.entries[key]
            if not np.array_equal(mesh.points, points):
                mesh.points = points
        else:
            mesh = pv.PolyData(points, faces=[4, 0, 1, 2, 3])
            name = 'move_plane_' + key
            actor = self.plotter.add_mesh(mesh, name=name, color='#e3edf2',
                                          show_edges=True, edge_color='#24313b', line_width=1.5,
                                          lighting=False, pickable=False, reset_camera=False, render=False)
            overlay = getattr(self.plotter, '_fluent_overlay_renderer', None)
            if overlay is not None:
                self.plotter.renderer.RemoveActor(actor)
                overlay.AddActor(actor)
            self.entries[key] = (mesh, actor, overlay)
        actor.SetVisibility(bool(visible))
        actor.GetProperty().SetColor(*(PLANE_HIGHLIGHTS[key] if active else PLANE_COLOR))
        actor.GetProperty().SetOpacity(.92)

    def close(self):
        for key, (_, actor, overlay) in self.entries.items():
            if overlay is not None:
                overlay.RemoveActor(actor)
            self.plotter.remove_actor('move_plane_' + key, render=False)
        self.entries.clear()
