"""Native press-drag-release tangent handle for a selected fit point."""
import numpy as np
import pyvista as pv

from UI.model.constraints import fit_spline
from UI.model.sketch_fit_tangent import tangent_graph, tangent_source
from UI.model.sketch_fit_interior import INTERIOR_TANGENTS, fitted_tangent_slots, interior_source, interior_tangent_graph
from UI.model.sketch_fit_curvature import FIT_CURVATURES, fitted_curvature_slots
from UI.model.spline_tangent_basis import curve_with_interior_derivatives
from UI.model.sketch_fit_periodic_basis import curve_with_periodic_derivatives
from UI.model.sketch_fit_periodic_curvature import PERIODIC_FIT_CURVATURES, periodic_curvature_slots
from UI.model.sketch_fit_periodic_tangent import periodic_tangent_graph, periodic_tangent_source
from UI.model.sketch_fit_handle_preview import FitHandleProfilePreview


HANDLE_SCALE = 1. / 3.


class SketchFitTangentSession:
    command = 'fit_tangent'

    def __init__(self, manager, index, end, *, interior=False, periodic=False):
        if interior and periodic:
            raise ValueError('Choose one fit tangent handle mode.')
        self.manager, self.index, self.end = manager, index, end
        self.interior, self.periodic = interior, periodic
        self.graph, self.sketch_id = manager.history_edit_graph, manager.history_edit_id
        if periodic:
            _, entity, base, targets = periodic_tangent_source(self.graph, self.sketch_id, index, end)
            t = base.x[end]
        elif interior:
            _, entity, base, targets = interior_source(self.graph, self.sketch_id, index, end)
            t = base.x[end]
        else:
            _, entity, base = tangent_source(self.graph, self.sketch_id, index, end)
            targets = (fitted_tangent_slots(entity[INTERIOR_TANGENTS], len(base.x), 2)
                       if INTERIOR_TANGENTS in entity else ())
            t = base.x[0 if end == 0 else -1]
        self.targets = dict(targets)
        self.curvatures = fitted_curvature_slots(entity[FIT_CURVATURES], len(base.x)) if FIT_CURVATURES in entity else ()
        if periodic and PERIODIC_FIT_CURVATURES in entity:
            self.curvatures = periodic_curvature_slots(entity[PERIODIC_FIT_CURVATURES], len(base.x)-1)
        current = (curve_with_periodic_derivatives(base, targets, self.curvatures) if periodic
                   else curve_with_interior_derivatives(base, targets, self.curvatures))
        self.fit_curve = base
        self.fit_points = base(base.x)
        self.profile_preview = FitHandleProfilePreview.prepare(self.graph.results[self.sketch_id], index,
                                                               base.x, periodic=periodic)
        # Native compact-basis corrections can introduce quarter-interval
        # knots. Use a constant sampling partition that includes all of them,
        # even when an edited handle is initially shape-neutral.
        self.samples = np.concatenate([np.linspace(start, stop, 48, endpoint=False)
                                       for start, stop in zip(base.x, base.x[1:])] + [base.x[-1:]])
        self.sign = 1. if interior or periodic or end == 0 else -1.
        self.base = current(t)
        self.initial = current(t, 1)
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
            if self.periodic:
                targets = self.targets | {self.end: derivative}
                curve = curve_with_periodic_derivatives(self.fit_curve, targets.items(), self.curvatures)
            elif self.interior:
                targets = self.targets | {self.end: derivative}
                curve = curve_with_interior_derivatives(self.fit_curve, targets.items(), self.curvatures)
            else:
                boundary = self.boundary.copy()
                boundary[self.end] = derivative
                base = fit_spline(self.fit_points, self.fit_curve.x, boundary)
                curve = curve_with_interior_derivatives(base, self.targets.items(), self.curvatures)
            if self.profile_preview is not None:
                self.profile_preview.check(curve)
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
        if not self.dragging or self.manager.history_edit_graph is not self.graph or self.manager.history_edit_id != self.sketch_id:
            return
        try:
            self._draw(self._pointer_derivative(), changed=True)
        except (ValueError, RuntimeError) as exc:
            self._draw(self.initial, changed=False)
            self.manager.status_callback(str(exc))

    refresh_preview = hover

    def release(self):
        if not self.dragging:
            return False
        self.dragging = False
        manager = self.manager
        if (manager.history_edit_graph is not self.graph or manager.history_edit_id != self.sketch_id
                or np.linalg.norm(manager.plotter.iren.get_event_position() - self.start_pixel) < 3):
            self._draw(self.initial, changed=False)
            return False
        try:
            edit = periodic_tangent_graph if self.periodic else interior_tangent_graph if self.interior else tangent_graph
            candidate = edit(self.graph, self.sketch_id, self.index, self.end, self._pointer_derivative())
        except (ValueError, RuntimeError) as exc:
            self._draw(self.initial, changed=False)
            manager.status_callback(str(exc))
            return False
        manager.stop_sketch_modifier()
        commit_tangent(manager, self.graph, candidate, interior=self.interior, periodic=self.periodic)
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


def commit_tangent(manager, graph, candidate, *, interior=False, periodic=False):
    if candidate is graph:
        return
    manager.record_sketch_constraint_change(candidate)
    manager.history_edit_graph = candidate
    manager.render_history_sketch()
    manager.sketch_activity_callback()
    manager.status_callback('Periodic spline tangent updated.' if periodic else
                            'Interior spline tangent updated.' if interior else 'Spline endpoint tangent updated.')
