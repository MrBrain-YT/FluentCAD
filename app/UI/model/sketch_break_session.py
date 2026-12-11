"""Viewport intersection snapping, preview and undoable sketch Break."""
import numpy as np

from UI.model.sketch_break import (
    BREAK_INTERSECTION_TOLERANCE, BREAK_INTERSECTION_TYPES,
    break_intersections, break_sketch_segment, split_point,
)


class SketchBreakSession:
    command = 'break'

    def __init__(self, manager):
        self.manager = manager
        self.preview = None
        self.target = None
        self.key = None
        self.locked_source = self._locked_key = None
        self._actors = None
        self._eligible = []
        self._bounds = {}
        self._intersections = {}

    def preselect(self, actors):
        mapping = self.manager.history_segment_actors
        supported = [actor for actor in actors if self._supported(mapping.get(actor))]
        if len(supported) == 1:
            self.locked_source = supported[0]
            self._locked_key = mapping[self.locked_source][:2]
            message = 'Break: click the selected segment.'
        else:
            message = 'Break: pick a straight segment or arc.'
        if self.manager.snap_to_points:
            message += ' Nearby intersections snap exactly.'
        self.manager.status_callback(message)

    def _supported(self, item):
        if item is None:
            return False
        index, _, _, editable = item
        sketch = self.manager.history_edit_graph.results[self.manager.history_edit_id]
        return editable and index >= 0 and sketch.entities[index]['type'] in ('line', 'arc')

    def clear_preview(self):
        if self.preview is not None:
            self.manager.plotter.remove_actor(self.preview, render=False)
            self.preview = None
            self.manager.plotter.render()
        self.target = self.key = None

    def close(self):
        self.clear_preview()
        self.locked_source = self._locked_key = None
        self._actors = None
        self._eligible.clear()
        self._bounds.clear()
        self._intersections.clear()

    def _sync_sources(self, mapping):
        if mapping is not self._actors:
            self._actors = mapping
            self._eligible = [actor for actor, item in mapping.items() if self._supported(item)]
            if self._locked_key is not None:
                self.locked_source = next((actor for actor in self._eligible if mapping[actor][:2] == self._locked_key), None)
            self._bounds.clear()
            self._intersections.clear()

    def _candidate_intersections(self, actor, item, sketch):
        mapping = self._actors
        if actor not in self._intersections:
            def bounds(candidate, edge):
                if candidate not in self._bounds:
                    box = edge.bounding_box()
                    self._bounds[candidate] = np.asarray(tuple(box.min)), np.asarray(tuple(box.max))
                return self._bounds[candidate]

            index, segment, edge, _ = item
            low, high = bounds(actor, edge)
            tolerance = BREAK_INTERSECTION_TOLERANCE
            boundaries = []
            for candidate, (_, _, boundary, _) in mapping.items():
                if candidate is actor or not candidate.GetVisibility() or boundary.geom_type not in BREAK_INTERSECTION_TYPES:
                    continue
                lower, upper = bounds(candidate, boundary)
                if np.all(lower <= high + tolerance) and np.all(upper >= low - tolerance):
                    boundaries.append(boundary)
            self._intersections[actor] = break_intersections(sketch, index, segment, edge, boundaries)
        return self._intersections[actor]

    def _nearby_intersection(self, actor, item, sketch):
        plotter = self.manager.plotter
        cursor = np.asarray(plotter.iren.get_event_position())
        ratio = getattr(plotter, 'devicePixelRatioF', lambda: 1.)()
        radius = 10. * max(float(ratio), 1.)
        candidates = []
        for point in self._candidate_intersections(actor, item, sketch):
            renderer = plotter.renderer
            renderer.SetWorldPoint(*sketch.plane.from_local_coords((*point, 0.)), 1.)
            renderer.WorldToDisplay()
            px, py, _ = renderer.GetDisplayPoint()
            distance = np.linalg.norm(np.asarray((px, py)) - cursor)
            if distance <= radius:
                candidates.append((distance, point))
        candidates.sort(key=lambda hit: hit[0])
        if not candidates or len(candidates) > 1 and candidates[1][0] - candidates[0][0] < 0.5:
            return None
        return candidates[0][1]

    def hover(self):
        manager = self.manager
        try:
            mapping = manager.history_segment_actors
            self._sync_sources(mapping)
            if self._locked_key is not None and (self.locked_source is None or not self.locked_source.GetVisibility()):
                self.clear_preview()
                return
            actors = [self.locked_source] if self._locked_key is not None else self._eligible
            picker = manager._pick_actor(actors, tolerance=.006)
            actor = picker.GetActor() if picker is not None else None
            item = mapping.get(actor)
            if not self._supported(item):
                self.clear_preview()
                return
            index, segment, edge, _ = item
            sketch = manager.history_edit_graph.results[manager.history_edit_id]
            intersection = self._nearby_intersection(actor, item, sketch) if manager.snap_to_points else None
            if intersection is None:
                point = manager.get_local_pos_in_sketch(manager._screen_to_sketch_plane())
                projected = split_point(sketch, index, segment, point, edge=edge)
            else:
                projected = intersection
            self.target = index, segment, projected
            key = index, segment, tuple(projected), intersection is not None
            if key == self.key:
                return
            self.key = key
            if self.preview is None:
                self.preview = manager.plotter.add_points(np.zeros((1, 3)), color='#d36821',
                    point_size=13, pickable=False, reset_camera=False, render=False)
            self.preview.SetPosition(*manager.get_global_pos_in_sketch(projected))
            manager.status_callback('Break: snapped to the exact intersection. Click to split.' if intersection is not None
                                    else 'Break: click to split into two connected segments.')
            manager.plotter.render()
        except (ValueError, RuntimeError) as exc:
            self.clear_preview()
            manager.status_callback(str(exc))

    refresh_preview = hover

    def apply(self):
        self.hover()
        if self.target is None:
            return False
        manager = self.manager
        try:
            candidate, middle = break_sketch_segment(
                manager.history_edit_graph, manager.history_edit_id, *self.target)
        except (ValueError, RuntimeError) as exc:
            manager.status_callback(str(exc))
            return False
        self.close()
        manager.record_sketch_constraint_change(candidate)
        manager.history_edit_graph = candidate
        manager.history_selection = ('point', middle)
        manager.render_history_sketch()
        manager.status_callback('Segment split. Continue selecting segments or press Enter to finish.')
        return True
