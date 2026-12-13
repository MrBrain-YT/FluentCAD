"""Viewport endpoint picking and exact G1/G2 Blend preview and commit."""
import build123d as cad
import numpy as np

from UI.model.sketch_blend import add_line_blend, blend_controls
from UI.model.sketch_curve_blend import (add_curve_blend, blendable_curve, blend_support_name,
                                        geometry_for_curve_blend, make_blend_support, projected_blend_support)


class SketchBlendSession:
    command = 'blend'

    def __init__(self, manager):
        self.manager = manager
        self.graph = manager.history_edit_graph
        self.sketch_id = manager.history_edit_id
        self.continuity = 'G1'
        self.first = self.target = self.preview_key = None
        self.preview = []

    def set_continuity(self, mode):
        if mode not in ('G1', 'G2'):
            raise ValueError('Blend continuity must be G1 or G2.')
        if mode != self.continuity:
            self.continuity = mode
            self.hover()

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
        def supported(index, segment):
            if index < 0:
                return segment in sketch.live_blend_projections
            return blendable_curve(sketch.entities[index]) and not getattr(sketch.tools[index], 'corner_limits', {})

        eligible = (actor for actor, (index, segment, _, _) in manager.history_segment_actors.items()
                    if supported(index, segment) and actor.GetPickable() and actor.GetVisibility())
        picker = manager._pick_actor(eligible, tolerance=.008)
        if picker is None:
            return None
        index, segment, _, _ = manager.history_segment_actors[picker.GetActor()]
        if index < 0:
            refs = [projected_blend_support(segment, end) for end in (0, 1)]
        else:
            entity = sketch.entities[index]
            refs = [make_blend_support(entity, end) for end in (0, 1)]
        renderer = manager.plotter.renderer
        cursor = np.asarray(manager.plotter.iren.get_event_position())
        distances = []
        for ref in refs:
            pos = self._endpoint(sketch, ref)
            renderer.SetWorldPoint(*pos, 1.)
            renderer.WorldToDisplay()
            distances.append(float(np.linalg.norm(np.asarray(renderer.GetDisplayPoint()[:2]) - cursor)))
        ratio = getattr(manager.plotter, 'devicePixelRatioF', lambda: 1.)()
        if abs(distances[0] - distances[1]) <= max(1., ratio):
            return None
        end = 0 if distances[0] < distances[1] else 1
        if index < 0:
            return segment, refs[end]
        # The existing G1 two-line path retains its v15 representation.
        if entity['type'] == 'line':
            names = entity['points']
            return index, [names[end], names[1 - end]]
        return index, refs[end]

    @staticmethod
    def _support(sketch, pick):
        index, reference = pick
        if isinstance(reference, dict):
            return reference
        return make_blend_support(sketch.entities[index], sketch.entities[index]['points'].index(reference[0]))

    @staticmethod
    def _point(sketch, name):
        return tuple(sketch.plane.from_local_coords((*sketch.constraint_status.points[name], 0)))

    @staticmethod
    def _endpoint(sketch, support):
        if support['kind'] == 'projected':
            return sketch.blend_projected_edges[support['edge']][1][support['end']]
        return SketchBlendSession._point(sketch, blend_support_name(support))

    def _controls(self, sketch, target):
        selections = [self.first, target]
        if self.continuity == 'G1' and all(isinstance(pick[1], list) for pick in selections):
            return blend_controls([pick[1] for pick in selections], lambda name: self._point(sketch, name))
        supports = [self._support(sketch, pick) for pick in selections]
        _, controls = geometry_for_curve_blend(sketch.entities, sketch.tools, supports, self.continuity,
                                               lambda name: self._point(sketch, name), tuple(sketch.plane.z_dir),
                                               projected=sketch.blend_projected_edges)
        return controls

    def hover(self):
        manager = self.manager
        graph = manager.history_edit_graph
        if graph is not self.graph or manager.history_edit_id != self.sketch_id:
            self.close()
            return
        sketch = graph.results[self.sketch_id]
        target = self._pick_end(sketch)
        key = self.first, target, self.continuity
        if key == self.preview_key:
            return
        was_visible = bool(self.preview)
        self.clear_preview(render=False)
        self.preview_key, self.target = key, target
        for pick, color in ((self.first, '#18a49c'), (target, '#d36821')):
            if pick is not None and (pick is self.first or self.first is None or pick[0] != self.first[0]):
                position = self._endpoint(sketch, self._support(sketch, pick))
                actor = manager.plotter.add_points(np.array([position]), color=color,
                           point_size=13, pickable=False, reset_camera=False, render=False)
                self.preview.append(actor)
        if self.first is None:
            manager.status_callback('Blend Curve: click near the end of the first curve.')
        elif target is None:
            manager.status_callback('Blend Curve: choose the end of a second curve.')
        elif target[0] == self.first[0]:
            manager.status_callback('Click the first curve again to clear its selection.')
        else:
            try:
                edge = cad.Edge.make_bezier(*(tuple(position) for position in self._controls(sketch, target)))
                self.preview.append(manager.draw_sketch_edge(edge, '#d36821', 3, pickable=False))
                manager.status_callback('Click to keep the previewed Blend and both source curves.')
            except (ValueError, RuntimeError) as error:
                self.target = None
                manager.status_callback(str(error))
        if was_visible or self.preview:
            manager.plotter.render()

    refresh_preview = hover

    def apply(self):
        self.hover()
        if self.target is None:
            return False
        if self.first is None or self.first[0] == self.target[0]:
            self.first = self.target if self.first is None else None
            self.hover()
            return False
        manager = self.manager
        selections = [self.first, self.target]
        try:
            if self.continuity == 'G1' and all(isinstance(pick[1], list) for pick in selections):
                candidate = add_line_blend(self.graph, self.sketch_id, [pick[1] for pick in selections])
            else:
                sketch = self.graph.results[self.sketch_id]
                supports = [self._support(sketch, pick) for pick in selections]
                candidate = add_curve_blend(self.graph, self.sketch_id, supports, self.continuity)
        except (ValueError, RuntimeError) as error:
            manager.status_callback(str(error))
            return False
        self.close()
        manager.record_sketch_constraint_change(candidate)
        self.graph = manager.history_edit_graph = candidate
        manager.render_history_sketch()
        manager.status_callback('Blend added. Choose another pair or press Done.')
        return True
