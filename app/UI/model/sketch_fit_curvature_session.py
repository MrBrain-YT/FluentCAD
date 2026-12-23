"""Planar osculating-arc grip for an interior fit-point curvature target."""
import numpy as np

from UI.model.sketch_fit_curvature import FIT_CURVATURES, fit_curvature_graph, fitted_curvature_slots
from UI.model.sketch_fit_interior import interior_source
from UI.model.sketch_fit_periodic_basis import curve_with_periodic_derivatives
from UI.model.sketch_fit_periodic_curvature import periodic_curvature_graph, periodic_curvature_source
from UI.model.sketch_preview import SketchPreview
from UI.model.sketch_fit_handle_preview import FitHandleProfilePreview
from UI.model.spline_tangent_basis import curve_with_interior_derivatives, signed_curvature


def _arc_sag(curvature, distances):
    """Stable near-flat form of the sagitta for a signed circle curvature."""
    return curvature * distances**2 / (1. + np.sqrt(1. - (curvature * distances)**2))


class SketchFitCurvatureSession:
    command = 'fit_curvature'

    def __init__(self, manager, index, station, *, periodic=False):
        self.manager, self.index, self.station = manager, index, station
        self.periodic = periodic
        self.graph, self.sketch_id = manager.history_edit_graph, manager.history_edit_id
        if periodic:
            _, _, self.base, self.tangents, targets = periodic_curvature_source(self.graph, self.sketch_id, index, station)
            self.targets = dict(targets)
        else:
            _, entity, self.base, self.tangents = interior_source(self.graph, self.sketch_id, index, station)
            self.targets = dict(fitted_curvature_slots(entity[FIT_CURVATURES], len(self.base.x))) if FIT_CURVATURES in entity else {}
        curve = self._fitted_curve(self.targets)
        self.profile_preview = FitHandleProfilePreview.prepare(self.graph.results[self.sketch_id], index,
                                                               self.base.x, periodic=periodic)
        parameter = self.base.x[station]
        self.point = curve(parameter)
        self.initial, self.normal, speed = signed_curvature(curve(parameter, 1), curve(parameter, 2))
        self.tangent = curve(parameter, 1) / speed
        previous = len(self.base.x)-2 if periodic and station == 0 else station-1
        neighbors = curve(self.base.x[[previous, station+1]])
        self.width = min(.4 * min(np.linalg.norm(neighbors - self.point, axis=1)),
                         .7 / max(abs(self.initial), 1e-8))
        if self.width <= 1e-8:
            raise ValueError('The selected fit point has no room for a curvature grip.')
        self.arc = SketchPreview(manager.plotter, 'fit_curvature_arc', color='#d36821', line_width=2)
        self.tips = SketchPreview(manager.plotter, 'fit_curvature_grips', color='#d36821', point=True)
        self.curve = SketchPreview(manager.plotter, 'fit_curvature_curve_preview', color='#d36821', line_width=2)
        self.hidden = []
        self.drag_origin = self.start_pixel = None
        self.key = None
        self._draw(self.initial)
        manager.status_callback('Curvature Handle: drag either orange grip. Esc cancels.')

    def _fitted_curve(self, targets):
        evaluate = curve_with_periodic_derivatives if self.periodic else curve_with_interior_derivatives
        return evaluate(self.base, self.tangents, targets.items())

    def _world(self, coords):
        manager = self.manager
        return manager.active_center + coords[..., :1] * manager.u_axis + coords[..., 1:] * manager.v_axis

    def _draw(self, value, *, changed=False):
        if self.key == (value, changed):
            return
        if changed:
            targets = self.targets | {self.station: value}
            adjusted = self._fitted_curve(targets)
            if self.profile_preview is not None:
                self.profile_preview.check(adjusted)
            samples = np.r_[np.concatenate([np.linspace(a, b, 13, endpoint=False)
                                            for a, b in zip(adjusted.x, adjusted.x[1:])]), adjusted.x[-1]]
            if not self.hidden:
                self.hidden = [actor for actor, (index, _, _, _) in self.manager.history_segment_actors.items()
                               if index == self.index and actor.GetVisibility()]
                for actor in self.hidden:
                    actor.VisibilityOff()
            self.curve.update(self._world(adjusted(samples)), render=False)
        else:
            self._restore_curve()
        offsets = np.linspace(-self.width, self.width, 41)
        path = self._world(self.point + offsets[:, None] * self.tangent
                           + _arc_sag(value, offsets)[:, None] * self.normal)
        self.arc.update(path, render=False)
        self.tips.update(path[[0, -1]], render=False)
        self.key = value, changed
        self.manager.plotter.render()

    def _pointer(self):
        manager = self.manager
        return manager.get_local_pos_in_sketch(manager._screen_to_sketch_plane())

    def _pointer_value(self):
        shift = float(np.dot(self._pointer() - self.drag_origin, self.normal))
        base = _arc_sag(self.initial, self.width)
        sag = np.clip(base + shift, -.8 * self.width, .8 * self.width)
        return float(np.clip(2 * sag / (self.width**2 + sag**2), -1e4, 1e4))

    def apply(self):
        if self.manager.history_edit_graph is not self.graph or self.tips.mesh is None:
            return False
        plotter = self.manager.plotter
        renderer = plotter.renderer
        pixel = np.asarray(plotter.iren.get_event_position())
        ratio = getattr(plotter, 'devicePixelRatioF', lambda: 1.)()
        for tip in self.tips.mesh.points:
            renderer.SetWorldPoint(*tip, 1.)
            renderer.WorldToDisplay()
            if np.linalg.norm(np.asarray(renderer.GetDisplayPoint()[:2]) - pixel) <= 8. * max(1., ratio):
                try:
                    self.drag_origin = self._pointer()
                except ValueError:
                    return False
                self.start_pixel = pixel
                return True
        return False

    def hover(self):
        if (self.drag_origin is None or self.manager.history_edit_graph is not self.graph
                or self.manager.history_edit_id != self.sketch_id):
            return
        try:
            self._draw(self._pointer_value(), changed=True)
        except (ValueError, RuntimeError) as error:
            self._draw(self.initial)
            self.manager.status_callback(str(error))

    refresh_preview = hover

    def release(self):
        if self.drag_origin is None:
            return False
        manager = self.manager
        try:
            if (manager.history_edit_graph is not self.graph or manager.history_edit_id != self.sketch_id
                    or np.linalg.norm(manager.plotter.iren.get_event_position() - self.start_pixel) < 3.):
                self.clear_preview()
                return False
            value = self._pointer_value()
            if abs(value - self.initial) < 1e-9:
                self.clear_preview()
                return False
            update = periodic_curvature_graph if self.periodic else fit_curvature_graph
            candidate = update(self.graph, self.sketch_id, self.index, self.station, value)
        except (ValueError, RuntimeError) as error:
            self.clear_preview()
            manager.status_callback(str(error))
            return False
        manager.stop_sketch_modifier()
        manager.record_sketch_constraint_change(candidate)
        manager.history_edit_graph = candidate
        manager.render_history_sketch()
        manager.sketch_activity_callback()
        manager.status_callback('Spline curvature updated.')
        return True

    def _restore_curve(self):
        self.curve.update(None, render=False)
        for actor in self.hidden:
            actor.VisibilityOn()
        self.hidden.clear()

    def clear_preview(self):
        self.drag_origin = self.start_pixel = None
        self._draw(self.initial)

    def close(self):
        self.drag_origin = self.start_pixel = None
        self._restore_curve()
        for layer in (self.arc, self.tips, self.curve):
            layer.close(render=False)
        self.manager.plotter.render()
