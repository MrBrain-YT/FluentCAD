"""Native press-drag-release tangent handle for one selected spline endpoint."""
import numpy as np
import pyvista as pv

from UI.model.constraints import fit_spline
from UI.model.sketch_fit_tangent import tangent_graph, tangent_source


HANDLE_SCALE = 1. / 3.


class SketchFitTangentSession:
    command = 'fit_tangent'

    def __init__(self, manager, index, end):
        self.manager, self.index, self.end = manager, index, end
        self.graph = manager.history_edit_graph
        _, entity, curve = tangent_source(self.graph, manager.history_edit_id, index, end)
        self.fit_curve = curve
        self.fit_points = curve(curve.x)
        self.samples = np.concatenate([np.linspace(start, end, 24, endpoint=False)
                                       for start, end in zip(curve.x, curve.x[1:])] + [curve.x[-1:]])
        self.sign = 1. if end == 0 else -1.
        t = curve.x[0 if end == 0 else -1]
        self.base = curve(t)
        self.initial = curve(t, 1)
        self.boundary = entity.get('fit_end_tangents', [None, None])
        self.tip = None
        self.line = None
        self.curve_actor = None
        self.hidden = []
        self.dragging = False
        self.preview_key = None
        self._draw(self.initial, changed=False)
        self.manager.status_callback('Tangent Handle: drag the orange grip to change direction and length. Esc cancels.')

    def _world(self, local):
        return self.manager.get_global_pos_in_sketch(local)

    def _at(self, derivative):
        return self._world(self.base + self.sign * HANDLE_SCALE * derivative)

    def _tip_hit(self):
        if self.tip is None:
            return False
        plotter = self.manager.plotter
        renderer = plotter.renderer
        renderer.SetWorldPoint(*self.tip.GetPosition(), 1.)
        renderer.WorldToDisplay()
        pixels = np.asarray(renderer.GetDisplayPoint()[:2])
        ratio = getattr(plotter, 'devicePixelRatioF', lambda: 1.)()
        return np.linalg.norm(pixels - plotter.iren.get_event_position()) <= 9. * max(1., ratio)

    def _clear_curve(self):
        if self.curve_actor is not None:
            self.manager.plotter.remove_actor(self.curve_actor, render=False)
            self.curve_actor = None
        for actor in self.hidden:
            actor.SetVisibility(True)
        self.hidden.clear()

    def _draw(self, derivative, *, changed):
        manager, plotter = self.manager, self.manager.plotter
        key = tuple(derivative), changed
        if key == self.preview_key:
            return
        endpoint, tip = self._world(self.base), self._at(derivative)
        if changed:
            boundary = self.boundary.copy()
            boundary[self.end] = derivative
            curve = fit_spline(self.fit_points, self.fit_curve.x, boundary)
            local = curve(self.samples)
            world = (manager.active_center + local[:, :1] * manager.u_axis + local[:, 1:] * manager.v_axis)
            if self.curve_actor is None:
                self.hidden = [actor for actor, (index, _, _, _) in manager.history_segment_actors.items()
                               if index == self.index and actor.GetVisibility()]
                for actor in self.hidden:
                    actor.SetVisibility(False)
                mesh = pv.lines_from_points(world)
                self.curve_actor = plotter.add_mesh(mesh, color='#d36821', line_width=2, pickable=False,
                                                    reset_camera=False, render=False)
            else:
                self.curve_actor.mapper.dataset.points = world
        else:
            self._clear_curve()
        if self.line is None:
            self.line = plotter.add_mesh(pv.Line(endpoint, tip), color='#d36821', line_width=2, pickable=False,
                                         reset_camera=False, render=False)
            self.tip = plotter.add_points(np.zeros((1, 3)), color='#d36821', point_size=14,
                                           pickable=False, reset_camera=False, render=False)
        else:
            self.line.mapper.dataset.points = np.array([endpoint, tip])
        self.tip.SetPosition(*tip)
        self.preview_key = key
        plotter.render()

    def _pointer_derivative(self):
        manager = self.manager
        local = manager.get_local_pos_in_sketch(manager._screen_to_sketch_plane())
        derivative = self.sign * (local - self.base) / HANDLE_SCALE
        if not 1e-8 < np.linalg.norm(derivative) < 1e7:
            raise ValueError('Move the handle away from its fit point.')
        return derivative

    def apply(self):
        if not self._tip_hit():
            return False
        self.dragging = True
        self.start_pixel = np.asarray(self.manager.plotter.iren.get_event_position())
        return True

    def clear_preview(self):
        if self.dragging:
            self.dragging = False
            self._draw(self.initial, changed=False)

    def hover(self):
        if not self.dragging or self.manager.history_edit_graph is not self.graph:
            return
        try:
            self._draw(self._pointer_derivative(), changed=True)
        except (ValueError, RuntimeError) as exc:
            self.manager.status_callback(str(exc))

    refresh_preview = hover

    def release(self):
        if not self.dragging:
            return False
        self.dragging = False
        manager = self.manager
        if (manager.history_edit_graph is not self.graph
                or np.linalg.norm(manager.plotter.iren.get_event_position() - self.start_pixel) < 3):
            self._draw(self.initial, changed=False)
            return False
        try:
            candidate = tangent_graph(self.graph, manager.history_edit_id, self.index, self.end,
                                      self._pointer_derivative())
        except (ValueError, RuntimeError) as exc:
            self._draw(self.initial, changed=False)
            manager.status_callback(str(exc))
            return False
        manager.stop_sketch_modifier()
        commit_tangent(manager, self.graph, candidate)
        return True

    def close(self):
        self._clear_curve()
        plotter = self.manager.plotter
        for actor in (self.line, self.tip):
            if actor is not None:
                plotter.remove_actor(actor, render=False)
        self.line = self.tip = None
        self.dragging = False
        plotter.render()


def commit_tangent(manager, graph, candidate):
    if candidate is graph:
        return
    manager.record_sketch_constraint_change(candidate)
    manager.history_edit_graph = candidate
    manager.render_history_sketch()
    manager.sketch_activity_callback()
    manager.status_callback('Spline endpoint tangent updated.')
