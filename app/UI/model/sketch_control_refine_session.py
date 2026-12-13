"""Canvas placement of an exact control-knot insertion with a live control frame."""
import numpy as np

from UI.model.curve_spans import curve_fraction_at_point
from UI.model.sketch_control_refine import control_refinement_source, insert_control_knot, refine_control_graph
from UI.model.sketch_preview import SketchPreview


class SketchControlRefineSession:
    command = 'control_refine'

    def __init__(self, manager, index):
        self.manager, self.index = manager, index
        self.graph = manager.history_edit_graph
        self.sketch_id = manager.history_edit_id
        _, _, self.data = control_refinement_source(self.graph, self.sketch_id, index)
        self.target = None
        self._frame = SketchPreview(manager.plotter, 'refined_control_frame', color='#38b6ab', line_width=2)
        self._mark = SketchPreview(manager.plotter, 'control_knot_location', color='#d36821', point=True)
        manager.status_callback('Click a point on the spline to refine its control frame. Esc cancels.')

    def clear_preview(self):
        self.target = None
        changed = self._frame.update(None, render=False)
        changed = self._mark.update(None, render=False) or changed
        if changed:
            self.manager.plotter.render()

    def close(self):
        self.target = None
        self._frame.close()
        self._mark.close()

    def hover(self):
        manager = self.manager
        if manager.history_edit_id != self.sketch_id or manager.history_edit_graph is not self.graph:
            self.clear_preview()
            return
        mapping = manager.history_segment_actors
        eligible = [actor for actor, (index, _, _, _) in mapping.items()
                    if index == self.index and actor.GetVisibility() and actor.GetPickable()]
        picker = manager._pick_actor(eligible, tolerance=.006)
        if picker is None:
            self.clear_preview()
            return
        _, _, edge, _ = mapping[picker.GetActor()]
        try:
            fraction = curve_fraction_at_point(edge, manager._screen_to_sketch_plane())
            knots = self.data[2]
            parameter = knots[0] + (knots[-1] - knots[0]) * (fraction if edge.is_forward else 1. - fraction)
            if self.target is not None and abs(parameter - self.target) < 1e-10:
                return
            poles, *_ = insert_control_knot(*self.data, parameter)
            adaptor = edge.geom_adaptor()
            point = adaptor.Value(float(parameter)).Coord()
        except (ValueError, RuntimeError) as error:
            self.clear_preview()
            manager.status_callback(str(error))
            return
        self.target = float(parameter)
        world = [manager.get_global_pos_in_sketch(pole) for pole in poles]
        changed = self._frame.update(world, render=False)
        changed = self._mark.update(np.asarray([point]), render=False) or changed
        if changed:
            manager.plotter.render()

    refresh_preview = hover

    def apply(self):
        self.hover()
        if self.target is None:
            return False
        manager = self.manager
        try:
            candidate = refine_control_graph(self.graph, self.sketch_id, self.index, parameter=self.target)
        except (ValueError, RuntimeError) as error:
            manager.status_callback(str(error))
            return False
        manager.stop_sketch_modifier()
        manager.record_sketch_constraint_change(candidate)
        manager.history_edit_graph = candidate
        manager.set_history_selection([('entity', self.index)], render=False)
        manager.render_history_sketch()
        manager.sketch_activity_callback()
        manager.status_callback('Control point inserted without changing the spline shape.')
        return True
