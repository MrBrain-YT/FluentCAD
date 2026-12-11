"""Actual viewport endpoint picking, preview and commit for the straight-line G1 Blend."""
import build123d as cad
import numpy as np

from UI.model.sketch_blend import add_line_blend, blend_controls, native_blend_support


class SketchBlendSession:
    command = 'blend'

    def __init__(self, manager):
        self.manager = manager
        self.first = None
        self.target = None
        self.preview_key = None
        self.preview = []

    def clear_preview(self, *, render=True):
        for actor in self.preview:
            self.manager.plotter.remove_actor(actor, render=False)
        if render and self.preview:
            self.manager.plotter.render()
        self.preview.clear()
        self.preview_key = None

    def close(self):
        self.clear_preview()
        self.first = self.target = None

    def _pick_end(self, sketch):
        manager = self.manager
        eligible = (actor for actor, (index, segment, _, _) in manager.history_segment_actors.items()
                    if index >= 0 and segment == 0 and native_blend_support(sketch.entities[index])
                    and not getattr(sketch.tools[index], 'corner_limits', {})
                    and actor.GetPickable() and actor.GetVisibility())
        picker = manager._pick_actor(eligible, tolerance=.008)
        if picker is None:
            return None
        index = manager.history_segment_actors[picker.GetActor()][0]
        names = sketch.entities[index]['points']
        renderer = manager.plotter.renderer
        cursor = np.asarray(manager.plotter.iren.get_event_position())
        distances = []
        for name in names:
            pos = sketch.plane.from_local_coords((*sketch.constraint_status.points[name], 0))
            renderer.SetWorldPoint(*pos, 1.)
            renderer.WorldToDisplay()
            distances.append(float(np.linalg.norm(np.asarray(renderer.GetDisplayPoint()[:2]) - cursor)))
        if abs(distances[0] - distances[1]) <= 1:
            return None
        return index, list(names if distances[0] < distances[1] else reversed(names))

    def hover(self):
        manager = self.manager
        graph = manager.history_edit_graph
        sketch = graph.results[manager.history_edit_id]
        target = self._pick_end(sketch)
        key = id(graph), self.first, target
        if key == self.preview_key:
            return
        was_visible = bool(self.preview)
        self.clear_preview(render=False)
        self.preview_key, self.target = key, target

        def point(name):
            return sketch.plane.from_local_coords((*sketch.constraint_status.points[name], 0))

        for pick, color in ((self.first, '#18a49c'), (target, '#d36821')):
            if pick is not None and (pick is self.first or self.first is None or pick[0] != self.first[0]):
                actor = manager.plotter.add_points(np.array([tuple(point(pick[1][0]))]), color=color,
                           point_size=13, pickable=False, reset_camera=False, render=False)
                self.preview.append(actor)
        if self.first is None:
            manager.status_callback('Blend Curve (G1): click closer to an end of the first straight line.')
        elif target is None or target[0] == self.first[0]:
            self.target = None
            manager.status_callback('Blend Curve (G1): choose an end on a different straight line.')
        else:
            try:
                controls = blend_controls([self.first[1], target[1]], lambda name: tuple(point(name)))
                edge = cad.Edge.make_bezier(*(tuple(position) for position in controls))
                self.preview.append(manager.draw_sketch_edge(edge, '#d36821', 3, pickable=False))
                manager.status_callback('Click to keep the shown tangential connector and both source lines.')
            except (ValueError, RuntimeError) as exc:
                self.target = None
                manager.status_callback(str(exc))
        if was_visible or self.preview:
            manager.plotter.render()

    refresh_preview = hover

    def apply(self):
        self.hover()
        if self.target is None:
            return False
        if self.first is None:
            self.first = self.target
            self.hover()
            return False
        manager = self.manager
        try:
            candidate = add_line_blend(manager.history_edit_graph, manager.history_edit_id, [self.first[1], self.target[1]])
        except (ValueError, RuntimeError) as exc:
            manager.status_callback(str(exc))
            return False
        self.close()
        manager.record_sketch_constraint_change(candidate)
        manager.history_edit_graph = candidate
        manager.render_history_sketch()
        manager.status_callback('Tangential Blend added. Choose another pair or press Done.')
        return True
