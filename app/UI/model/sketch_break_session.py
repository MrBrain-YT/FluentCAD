"""Viewport intersection snapping, preview and undoable sketch Break."""
import numpy as np

from UI.model.sketch_break_circle import circle_break_parameter, supports_circle_break
from UI.model.sketch_break_ellipse import (
    closed_ellipse_break_parameter, ellipse_break_parameter, supports_closed_ellipse_break, supports_ellipse_break,
)
from UI.model.sketch_break_spline import spline_break_parameter, supports_spline_break
from UI.model.sketch_break_periodic_control import periodic_control_break_parameter, supports_periodic_control_break
from UI.model.sketch_break_periodic_fit import periodic_fit_break_parameter, supports_periodic_fit_break
from UI.model.sketch_break import (
    BREAK_INTERSECTION_TOLERANCE, BREAK_INTERSECTION_TYPES,
    break_intersections, break_sketch_at_points, break_sketch_segment, primitive_break_parameter, split_point,
)


_CYCLIC_STATIONS = (circle_break_parameter, closed_ellipse_break_parameter,
                    periodic_fit_break_parameter, periodic_control_break_parameter)
_MULTISPAN_STATIONS = (spline_break_parameter, periodic_fit_break_parameter)


def _station_gap(a, b, cyclic):
    distance = abs(a - b)
    return min(distance, 1. - distance) if cyclic else distance


def _station_parameter(sketch, index, segment):
    entity = sketch.entities[index]
    kind = entity['type']
    if kind in ('line', 'arc') and type(segment) is int and 0 <= segment < (
            len(entity['points']) - 1 if kind == 'line' else 1):
        return primitive_break_parameter
    if supports_circle_break(sketch, index, segment):
        return circle_break_parameter
    if supports_closed_ellipse_break(sketch, index, segment):
        return closed_ellipse_break_parameter
    if supports_ellipse_break(sketch, index, segment):
        return ellipse_break_parameter
    if supports_periodic_control_break(sketch, index, segment):
        return periodic_control_break_parameter
    if supports_periodic_fit_break(sketch, index, segment):
        return periodic_fit_break_parameter
    if supports_spline_break(sketch, index, segment):
        return spline_break_parameter
    return None


class SketchBreakSession:
    command = 'break'

    def __init__(self, manager):
        self.manager = manager
        self.preview = self.preview_second = None
        self.target = self.cuts = None
        self.key = None
        self.locked_source = self._locked_key = None
        self._actors = None
        self._visibility = None
        self._eligible = []
        self._bounds = {}
        self._intersections = {}

    def preselect(self, actors):
        mapping = self.manager.history_segment_actors
        sketch = self.manager.history_edit_graph.results[self.manager.history_edit_id]
        selected = {}
        for actor in actors:
            item = mapping.get(actor)
            if self._supported(item):
                index, segment = item[:2]
                key = (index, None) if supports_periodic_fit_break(sketch, index, segment) else (index, segment)
                selected[key] = actor
        if len(selected) == 1:
            (self._locked_key, self.locked_source), = selected.items()
            message = 'Break: click the selected segment.'
        else:
            message = 'Break: pick a segment, arc, open spline, or a closed curve with two crossings.'
        if len(selected) == 1:
            index, segment = mapping[self.locked_source][:2]
            if _station_parameter(sketch, index, segment) in _CYCLIC_STATIONS:
                message = 'Break: hover the closed curve between two exact crossings.'
        if self.manager.snap_to_points:
            message += ' Nearby intersections snap exactly.'
        self.manager.status_callback(message)

    def _supported(self, item):
        if item is None:
            return False
        index, segment, _, editable = item
        sketch = self.manager.history_edit_graph.results[self.manager.history_edit_id]
        return editable and 0 <= index < len(sketch.entities) and _station_parameter(sketch, index, segment) is not None

    def clear_preview(self):
        actors = [actor for actor in (self.preview, self.preview_second) if actor is not None]
        for actor in actors:
            self.manager.plotter.remove_actor(actor, render=False)
        if actors:
            self.manager.plotter.render()
        self.preview = self.preview_second = None
        self.target = self.cuts = self.key = None

    def close(self):
        self.clear_preview()
        self.locked_source = self._locked_key = None
        self._actors = None
        self._visibility = None
        self._eligible.clear()
        self._bounds.clear()
        self._intersections.clear()

    def _sync_sources(self, mapping):
        if mapping is not self._actors:
            self._actors = mapping
            self._eligible = [actor for actor, item in mapping.items() if self._supported(item)]
            if self._locked_key is not None:
                self.locked_source = next(iter(self._locked_actors()), None)
            self._bounds.clear()
            self._intersections.clear()
        visible = frozenset(actor for actor in mapping if actor.GetVisibility())
        if visible != self._visibility:
            self._visibility = visible
            self._intersections.clear()

    def _locked_actors(self):
        if self._locked_key is None:
            return self._eligible
        index, segment = self._locked_key
        return [actor for actor in self._eligible if self._actors[actor][0] == index
                and (segment is None or self._actors[actor][1] == segment)]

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
            for candidate, (other_index, _, boundary, _) in mapping.items():
                if (candidate is actor or not candidate.GetVisibility() or boundary.geom_type not in BREAK_INTERSECTION_TYPES
                        or other_index == index and _station_parameter(sketch, index, segment) in _MULTISPAN_STATIONS):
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

    def _bounding_intersections(self, sketch, index, segment, edge, cursor_on_curve):
        parameter = _station_parameter(sketch, index, segment)
        station, _ = parameter(sketch, index, segment, cursor_on_curve, edge=edge)
        cyclic = parameter in _CYCLIC_STATIONS
        candidates = []
        for actor, item in self._actors.items():
            source, token, native, _ = item
            if source != index or not actor.GetVisibility() or _station_parameter(sketch, source, token) is not parameter:
                continue
            if parameter is primitive_break_parameter and token != segment:
                continue
            for hit in self._candidate_intersections(actor, item, sketch):
                t, _ = parameter(sketch, index, token, hit, edge=native)
                if not any(_station_gap(t, item[0], cyclic) < 1e-8 for item in candidates):
                    candidates.append((t, token, hit))
        if cyclic:
            if len(candidates) < 2 or any(_station_gap(t, station, True) < 1e-8 for t, _, _ in candidates):
                return None
            left = min(candidates, key=lambda hit: (station - hit[0]) % 1.)
            right = min(candidates, key=lambda hit: (hit[0] - station) % 1.)
            return left[1:], right[1:]
        left = max((hit for hit in candidates if hit[0] < station - 1e-8), default=None, key=lambda hit: hit[0])
        right = min((hit for hit in candidates if hit[0] > station + 1e-8), default=None, key=lambda hit: hit[0])
        return (left[1:], right[1:]) if left is not None and right is not None else None

    def hover(self):
        manager = self.manager
        try:
            mapping = manager.history_segment_actors
            self._sync_sources(mapping)
            actors = [actor for actor in self._locked_actors() if actor.GetVisibility()]
            if not actors:
                self.clear_preview()
                return
            picker = manager._pick_actor(actors, tolerance=.006)
            actor = picker.GetActor() if picker is not None else None
            item = mapping.get(actor)
            if not self._supported(item):
                self.clear_preview()
                return
            index, segment, edge, _ = item
            sketch = manager.history_edit_graph.results[manager.history_edit_id]
            cyclic = _station_parameter(sketch, index, segment) in _CYCLIC_STATIONS
            intersection = self._nearby_intersection(actor, item, sketch) if manager.snap_to_points and not cyclic else None
            if intersection is None:
                point = manager.get_local_pos_in_sketch(manager._screen_to_sketch_plane())
                projected = split_point(sketch, index, segment, point, edge=edge)
            else:
                projected = intersection
            self.target = index, segment, projected
            self.cuts = (self._bounding_intersections(sketch, index, segment, edge, projected)
                         if intersection is None and manager.snap_to_points
                         else None)
            if cyclic and self.cuts is None:
                self.clear_preview()
                manager.status_callback('Break a closed curve at two bounding intersections.')
                return
            key = (index, tuple((token, tuple(point)) for token, point in self.cuts)) if self.cuts else (
                index, segment, tuple(projected), intersection is not None)
            if key == self.key:
                return
            self.key = key
            if self.preview is None:
                self.preview = manager.plotter.add_points(np.zeros((1, 3)), color='#d36821',
                    point_size=13, pickable=False, reset_camera=False, render=False)
            if self.cuts is not None:
                if self.preview_second is None:
                    self.preview_second = manager.plotter.add_points(np.zeros((1, 3)), color='#d36821',
                        point_size=13, pickable=False, reset_camera=False, render=False)
                left, right = self.cuts
                self.preview.SetPosition(*manager.get_global_pos_in_sketch(left[1]))
                self.preview_second.SetPosition(*manager.get_global_pos_in_sketch(right[1]))
                manager.status_callback('Break: click to split at the two nearest bounding intersections.')
            else:
                if self.preview_second is not None:
                    manager.plotter.remove_actor(self.preview_second, render=False)
                    self.preview_second = None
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
            if self.cuts is None:
                candidate, middle = break_sketch_segment(manager.history_edit_graph, manager.history_edit_id, *self.target)
                selection = [('point', middle)]
            else:
                candidate, middles = break_sketch_at_points(manager.history_edit_graph, manager.history_edit_id,
                                                           self.target[0], self.cuts)
                selection = [('point', name) for name in middles]
        except (ValueError, RuntimeError) as exc:
            manager.status_callback(str(exc))
            return False
        self.close()
        manager.record_sketch_constraint_change(candidate)
        manager.history_edit_graph = candidate
        manager.history_selection_items = selection
        manager.history_selected_segments = []
        manager.render_history_sketch()
        manager.status_callback('Segment split. Continue selecting segments or press Enter to finish.')
        return True
