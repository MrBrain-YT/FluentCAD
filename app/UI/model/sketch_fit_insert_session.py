"""Canvas hover/click for inserting a real point into a selected fit spline."""
import numpy as np

from UI.model.curve_spans import curve_fraction_at_point
from UI.model.sketch_fit_insert import exact_fit_insertion, insert_fit_point, insertion_source


class SketchFitInsertSession:
    command = 'fit_insert'

    def __init__(self, manager, index):
        self.manager = manager
        self.index = index
        self.graph = manager.history_edit_graph
        _, entity, self.curve = insertion_source(self.graph, manager.history_edit_id, index, allow_closed=True)
        self.closed = entity.get('fit_closed', False)
        self.end_tangents = entity.get('fit_end_tangents')
        self.preview = self.target = self.preview_key = None
        manager.status_callback('Insert Spline Fit Point: choose an interior point on the selected spline. Esc cancels.')

    def clear_preview(self):
        self.target = self.preview_key = None
        if self.preview is not None:
            self.manager.plotter.remove_actor(self.preview, render=False)
            self.preview = None
            self.manager.plotter.render()

    close = clear_preview

    def hover(self):
        manager = self.manager
        if manager.history_edit_graph is not self.graph:
            self.clear_preview()
            return
        mapping = manager.history_segment_actors
        eligible = [actor for actor, (index, _, _, _) in mapping.items()
                    if index == self.index and actor.GetVisibility() and actor.GetPickable()]
        picker = manager._pick_actor(eligible, tolerance=.006)
        if picker is None:
            self.clear_preview()
            return
        _, span, edge, _ = mapping[picker.GetActor()]
        try:
            cursor = np.asarray(manager.plotter.iren.get_event_position())
            ratio = getattr(manager.plotter, 'devicePixelRatioF', lambda: 1.)()
            renderer = manager.plotter.renderer
            for end in (0., 1.):
                renderer.SetWorldPoint(*edge.position_at(end), 1.)
                renderer.WorldToDisplay()
                pixel = np.asarray(renderer.GetDisplayPoint()[:2])
                if np.linalg.norm(pixel - cursor) <= 6. * max(1., ratio):
                    raise ValueError('Click away from the existing fit point.')
            fraction = curve_fraction_at_point(edge, manager._screen_to_sketch_plane())
            if not edge.is_forward:
                fraction = 1. - fraction
            _, position = exact_fit_insertion(self.curve, span, fraction, self.end_tangents, closed=self.closed)
        except (ValueError, RuntimeError) as exc:
            self.clear_preview()
            manager.status_callback(str(exc))
            return
        self.target = span, fraction
        if self.target == self.preview_key:
            return
        self.preview_key = self.target
        if self.preview is None:
            self.preview = manager.plotter.add_points(np.zeros((1, 3)), color='#d36821',
                point_size=13, pickable=False, reset_camera=False, render=False)
        self.preview.SetPosition(*manager.get_global_pos_in_sketch(position))
        manager.plotter.render()
        manager.status_callback('Click to add the shown fit point without changing the curve.')

    refresh_preview = hover

    def apply(self):
        self.hover()
        if self.target is None:
            return False
        manager = self.manager
        try:
            graph, name = insert_fit_point(self.graph, manager.history_edit_id, self.index, *self.target)
        except (ValueError, RuntimeError) as exc:
            manager.status_callback(str(exc))
            return False
        manager.stop_sketch_modifier()
        manager.record_sketch_constraint_change(graph)
        manager.history_edit_graph = graph
        manager.history_selection = ('point', name)
        manager.render_history_sketch()
        manager.sketch_activity_callback()
        manager.status_callback('Fit point inserted. Drag the point to edit the spline.')
        return True
