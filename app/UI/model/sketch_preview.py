"""Reusable viewport geometry for sketch tools."""
import numpy as np
import pyvista as pv


OVAL_PARAMETERS = np.linspace(0., 1., 97)[:, None]


def oval_points(center, first_axis, second_axis, start=0., sweep=2 * np.pi):
    angles = start + sweep * OVAL_PARAMETERS
    return center + np.cos(angles) * first_axis + np.sin(angles) * second_axis


def arc_sweep(start, end, through, center, normal):
    first = start - center
    # Both axes have the radius as their length.
    second = np.cross(normal, first)

    def angle(point):
        delta = point - center
        return np.arctan2(np.dot(delta, second), np.dot(delta, first)) % (2 * np.pi)

    sweep = angle(end)
    if angle(through) > sweep:
        sweep -= 2 * np.pi
    return sweep


def arc_points(start, end, through, center, normal):
    first = start - center
    return oval_points(center, first, np.cross(normal, first),
                       sweep=arc_sweep(start, end, through, center, normal))


class SketchPreview:
    def __init__(self, plotter, name, *, point=False, color='#f3b842', line_width=2):
        self.plotter, self.name, self.point = plotter, name, point
        self.color, self.line_width = color, line_width
        self.mesh = self.actor = None
        self.visible = False

    def update(self, points, *, render=True):
        if points is None:
            if self.visible:
                self.actor.SetVisibility(False)
                self.visible = False
                if render:
                    self.plotter.render()
                return True
            return False
        points = np.asarray(points, dtype=float)
        if self.mesh is None:
            self.mesh = pv.PolyData(points) if self.point else pv.lines_from_points(points)
            self.actor = self.plotter.add_mesh(self.mesh, name=self.name, color=self.color,
                                               line_width=self.line_width, point_size=10, pickable=False,
                                               reset_camera=False, render=render)
            self.visible = True
            return True
        changed = not np.array_equal(points, self.mesh.points)
        if changed:
            if len(points) == self.mesh.n_points:
                self.mesh.points[:] = points
                self.mesh.GetPoints().Modified()
                self.mesh.Modified()
            else:
                self.mesh.copy_from(pv.PolyData(points) if self.point else pv.lines_from_points(points))
        if not self.visible:
            self.actor.SetVisibility(True)
            changed = True
        if changed and render:
            self.plotter.render()
        self.visible = True
        return changed

    def close(self, *, render=True):
        if self.actor is not None:
            self.plotter.remove_actor(self.actor, render=render)
        self.mesh = self.actor = None
        self.visible = False
