"""One exact Rho grip on the actual shoulder of a saved conic."""
import numpy as np

from UI.model.sketch_conic import conic_rho_at, conic_rho_source, conic_samples, conic_shoulder, conic_type, set_conic_rho
from UI.model.sketch_preview import SketchPreview


class SketchConicRhoSession:
    command = 'conic_rho'

    def __init__(self, manager, index):
        self.manager, self.index = manager, index
        self.graph, self.sketch_id = manager.history_edit_graph, manager.history_edit_id
        _, entity, self.points, self.rho, _ = conic_rho_source(self.graph, self.sketch_id, index)
        if isinstance(entity['weights'][1], str):
            raise ValueError('This Rho uses a parameter expression. Edit the expression to change it.')
        self.legs = SketchPreview(manager.plotter, 'conic_control_legs', color='#4ec9bd', line_width=1)
        self.guide = SketchPreview(manager.plotter, 'conic_rho_guide', color='#4ec9bd', line_width=1)
        self.grip = SketchPreview(manager.plotter, 'conic_rho_grip', color='#d36821', point=True)
        self.curve = SketchPreview(manager.plotter, 'conic_rho_curve_preview', color='#d36821')
        self.original = []
        self.anchor = self.pixel = self.key = None
        self.legs.update(self.points, render=False)
        self.guide.update([(self.points[0] + self.points[2]) / 2., self.points[1]], render=False)
        self._draw(self.rho)
        manager.status_callback('Drag the orange shoulder to change Rho. Esc cancels.')

    def _draw(self, rho, changing=False):
        if (rho, changing) == self.key:
            return
        shoulder = conic_shoulder(*self.points, rho)
        self.grip.update([shoulder], render=False)
        if changing:
            if not self.original:
                self.original = [actor for actor, (index, _, _, _) in self.manager.history_segment_actors.items()
                                 if index == self.index and actor.GetVisibility()]
                for actor in self.original:
                    actor.VisibilityOff()
            self.curve.update(conic_samples(*self.points, rho), render=False)
            self.manager.status_callback(f'Rho {rho:.6g} · {conic_type(rho)}')
        else:
            self._restore()
        self.key = rho, changing
        self.manager.plotter.render()

    def apply(self):
        manager = self.manager
        if manager.history_edit_graph is not self.graph or manager.history_edit_id != self.sketch_id:
            return False
        plotter = manager.plotter
        renderer = plotter.renderer
        renderer.SetWorldPoint(*self.grip.mesh.points[0], 1.)
        renderer.WorldToDisplay()
        pixel = np.asarray(plotter.iren.get_event_position())
        ratio = getattr(plotter, 'devicePixelRatioF', lambda: 1.)()
        if np.linalg.norm(np.asarray(renderer.GetDisplayPoint()[:2]) - pixel) > 8. * max(1., ratio):
            return False
        try:
            self.anchor = manager._screen_to_sketch_plane()
        except ValueError:
            return False
        self.pixel = pixel
        return True

    def _pointer_value(self):
        movement = self.manager._screen_to_sketch_plane() - self.anchor
        return conic_rho_at(*self.points, conic_shoulder(*self.points, self.rho) + movement)

    def hover(self):
        if self.anchor is None or self.manager.history_edit_graph is not self.graph:
            return
        try:
            self._draw(self._pointer_value(), changing=True)
        except (ValueError, RuntimeError) as error:
            self.clear_preview()
            self.manager.status_callback(str(error))

    refresh_preview = hover

    def release(self):
        manager = self.manager
        if self.anchor is None:
            return False
        if (manager.history_edit_graph is not self.graph or manager.history_edit_id != self.sketch_id
                or np.linalg.norm(np.asarray(manager.plotter.iren.get_event_position()) - self.pixel) < 3.):
            self.clear_preview()
            return False
        try:
            value = self._pointer_value()
            candidate = set_conic_rho(self.graph, self.sketch_id, self.index, f'{value:.15g}')
        except (ValueError, RuntimeError) as error:
            self.clear_preview()
            manager.status_callback(str(error))
            return False
        manager.stop_sketch_modifier()
        if candidate is self.graph:
            return False
        manager.record_sketch_constraint_change(candidate)
        manager.history_edit_graph = candidate
        manager.render_history_sketch()
        manager.sketch_activity_callback()
        manager.status_callback('Conic Rho updated.')
        return True

    def _restore(self):
        self.curve.update(None, render=False)
        for actor in self.original:
            actor.VisibilityOn()
        self.original.clear()

    def clear_preview(self):
        self.anchor = self.pixel = None
        self._draw(self.rho)

    def close(self):
        self.anchor = self.pixel = None
        self._restore()
        for overlay in (self.legs, self.guide, self.grip, self.curve):
            overlay.close(render=False)
        self.manager.plotter.render()
