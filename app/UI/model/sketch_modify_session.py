"""Select, preview and commit segment edits in the active sketch viewport."""
from collections import defaultdict
from math import dist

import numpy as np
import pyvista as pv

import build123d as cad
from UI.model.curve_spans import curve_fraction_at_point
from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_modify import (
    NATIVE_CURVES, extend_curve_span, extend_edge, modified_sketch_parameters, offset_edge,
    source_curve_span, trim_at, trim_sections,
)
from UI.model.sketch_projection_curves import sketch_curve_name


PICK_PROMPTS = {
    'extend': 'Choose an open line, arc or spline.',
    'trim': 'Choose a line, conic or spline.',
    'offset': 'Offset copy requires a line, circular arc or circle. Use Offset for splines and ellipses.',
}


class SketchModifySession:
    def __init__(self, manager, command, distance):
        self.manager = manager
        self.command = command
        self.distance = distance
        self.actor = None
        self.source = None
        self.sections = None
        self.preview_key = None
        self.parameters = None
        self.targets = []
        self.stroke_base = None
        self.stroke_segment = None
        self.stroke_changes = 0
        self.stroke_failed = set()
        self.stroke_blocked = False
        self.stroke_targets = ()

    def preselect(self, actors):
        self.targets = [actor for actor in actors if self._can_edit(self.manager.history_segment_actors[actor])]
        if self.targets:
            target = 'the part to trim' if self.command == 'trim' else 'the end to extend'
            message = f'{self.command.title()}: move the cursor toward {target}, then click to apply.'
        elif actors:
            message = PICK_PROMPTS[self.command]
        else:
            message = f'{self.command.title()}: hover over a segment to preview.'
        if self.command == 'trim':
            message += ' Hold the left button and sweep across several regions to trim them together.'
        self.manager.status_callback(message)

    def _can_edit(self, item):
        _, _, edge, editable = item
        return (editable and not (self.command == 'extend' and edge.is_closed)
                and not (self.command == 'offset' and edge.geom_type in NATIVE_CURVES))

    def clear_preview(self):
        if self.actor is not None:
            self.manager.plotter.remove_actor(self.actor, render=False)
            self.actor = None
            self.manager.plotter.render()
        self.preview_key = self.parameters = None

    def close(self):
        self.cancel_stroke()
        self.clear_preview()

    def begin_stroke(self):
        if self.command != 'trim' or self.stroke_base is not None:
            return False
        manager = self.manager
        self.stroke_base = manager.history_edit_graph
        self.stroke_changes = 0
        self.stroke_failed.clear()
        self.stroke_blocked = False
        original = self.stroke_base.results[manager.history_edit_id]
        self.stroke_targets = tuple(self._curve_name(original, actor) for actor in self.targets
                                    if actor in manager.history_segment_actors)
        getattr(manager, 'begin_sketch_undo_group', lambda: None)()
        return True

    def sweep_stroke(self, start, end):
        from UI.model.sketch_trim_sweep import sweep_trim

        if self.stroke_base is not None:
            return sweep_trim(self, start, end)

    def near_trim_endpoint(self, cursor, radius):
        if self.stroke_segment is None or self.stroke_segment.is_closed:
            return False
        renderer = self.manager.plotter.renderer
        for end in (0., 1.):
            renderer.SetWorldPoint(*self.stroke_segment.position_at(end), 1.)
            renderer.WorldToDisplay()
            if dist(renderer.GetDisplayPoint()[:2], cursor) <= radius:
                return True
        return False

    def finish_stroke(self):
        return self._end_stroke(cancel=False)

    def cancel_stroke(self):
        return self._end_stroke(cancel=True)

    def _end_stroke(self, *, cancel):
        if self.stroke_base is None:
            return False
        manager = self.manager
        before, self.stroke_base = self.stroke_base, None
        self.stroke_segment = None
        targets, self.stroke_targets = self.stroke_targets, ()
        self.stroke_failed.clear()
        try:
            self.clear_preview()
            self.source = self.sections = None
            if cancel:
                if manager.history_edit_graph is not before and manager.history_edit_id in before.results:
                    manager.history_edit_graph = before
                    manager.history_selection = None
                    manager.render_history_sketch()
                    self.targets = []
                    if targets:
                        self._restore_targets(before.results[manager.history_edit_id], targets)
                manager.status_callback('Trim stroke cancelled.')
            elif self.stroke_changes:
                manager.record_sketch_constraint_change(manager.history_edit_graph, before_graph=before)
                regions = 'region' if self.stroke_changes == 1 else 'regions'
                skipped = ' Blocked regions were left unchanged.' if self.stroke_blocked else ''
                manager.status_callback(f'Trimmed {self.stroke_changes} {regions} in one stroke.{skipped}')
        finally:
            getattr(manager, 'end_sketch_undo_group', lambda: None)()
        return True

    def refresh_preview(self):
        self.hover()

    def _target_at_cursor(self):
        manager = self.manager
        if not self.targets or self.stroke_base is not None:
            actors = self.targets if self.targets else manager.history_segment_actors
            picker = manager._pick_actor(actors, tolerance=.006)
            return (picker.GetActor(), picker.GetPickPosition()) if picker is not None else (None, None)

        cursor = cad.Vertex(*manager._screen_to_sketch_plane())
        best_actor, best_point, best_distance = None, None, float('inf')
        for actor in self.targets:
            edge = manager.history_segment_actors[actor][2]
            distance, _, point = cursor.distance_to_with_closest_points(edge)
            if distance < best_distance:
                best_actor, best_point, best_distance = actor, point, distance
        return best_actor, best_point

    def hover(self, *, trim_hit=None):
        manager = self.manager
        try:
            actor, point = self._target_at_cursor() if trim_hit is None else trim_hit
            selected = manager.history_segment_actors.get(actor)
            if selected is None:
                self.clear_preview()
                return
            if not self._can_edit(selected):
                self.clear_preview()
                manager.status_callback(PICK_PROMPTS[self.command])
                return
            index, segment, edge, _ = selected
            native = edge.geom_type in NATIVE_CURVES
            graph, feature_id = manager.history_edit_graph, manager.history_edit_id
            sketch = graph.results[feature_id]
            if actor != self.source:
                self.source, self.sections = actor, None
            boundaries = [item[2] for other, item in manager.history_segment_actors.items() if other != actor]
            if self.command == 'offset':
                distance = self.distance()
                key = actor, distance
                if key == self.preview_key:
                    return
                edit = offset_edge(edge, distance, tuple(manager.active_normal))
            else:
                if not self.targets or self.stroke_base is not None:
                    _, _, point = cad.Vertex(*point).distance_to_with_closest_points(edge)
                position = curve_fraction_at_point(edge, point) if native else edge.param_at_point(point)
                if self.command == 'trim':
                    if self.sections is None:
                        self.sections = trim_sections(edge, boundaries, plane=sketch.plane)
                    edit = trim_at(self.sections, position)
                    if self.stroke_base is not None:
                        self.stroke_segment = edit.preview
                    key = actor, edit.ranges
                else:
                    key = actor, position < .5
                    if key == self.preview_key:
                        return
                    if native:
                        _, base, start, end = source_curve_span(sketch, index, segment)
                        edit = extend_curve_span(base, start, end, boundaries, position < .5, plane=sketch.plane)
                    else:
                        edit = extend_edge(edge, boundaries, position < .5, tuple(manager.active_normal), plane=sketch.plane)
            if key == self.preview_key:
                return
            feature = next(item for item in graph.features if item.id == feature_id)
            params = modified_sketch_parameters(feature.parameters, sketch, index, segment,
                                                edge, edit, copy_only=self.command == 'offset')
            if self.stroke_base is not None:
                # Do not build and render a highlight actor that would be
                # immediately removed again for each actual stroke sample.
                self.preview_key, self.parameters = key, params
                return
            points = np.array([tuple(edit.preview.position_at(t)) for t in np.linspace(0, 1, 65)])
            if self.actor is not None:
                manager.plotter.remove_actor(self.actor, render=False)
            self.actor = manager.plotter.add_mesh(
                pv.lines_from_points(points), color='#e25848' if self.command == 'trim' else '#1ca989',
                line_width=5, pickable=False, reset_camera=False, render=False,
            )
            self.preview_key, self.parameters = key, params
            manager.status_callback(f'{self.command.title()} preview. Click to apply or press Enter to finish.')
            manager.plotter.render()
        except (ValueError, RuntimeError) as exc:
            self.stroke_blocked |= self.stroke_base is not None
            self.clear_preview()
            manager.status_callback(str(exc))

    def apply(self, *, trim_hit=None):
        self.hover(trim_hit=trim_hit)
        if self.parameters is None or self.preview_key in self.stroke_failed:
            return False
        manager = self.manager
        original = manager.history_edit_graph.results[manager.history_edit_id]
        remaining = [self._curve_name(original, actor) for actor in self.targets if actor != self.source]
        try:
            graph = manager.history_edit_graph
            candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
            candidate.edit(manager.history_edit_id, parameters=self.parameters)
        except (ValueError, RuntimeError) as exc:
            if self.stroke_base is not None:
                self.stroke_failed.add(self.preview_key)
                self.stroke_blocked = True
            manager.status_callback(str(exc))
            return False
        if self.command == 'trim':
            if self.stroke_base is None:
                manager.record_sketch_constraint_change(candidate)
            else:
                self.stroke_changes += 1
                self.stroke_failed.clear()
        self.clear_preview()
        self.source = self.sections = self.preview_key = self.parameters = None
        manager.history_edit_graph = candidate
        manager.history_selection = None
        manager.render_history_sketch()
        self.targets = []
        if remaining:
            self._restore_targets(candidate.results[manager.history_edit_id], remaining)
        manager.status_callback(f'{self.command.title()} applied. Continue selecting segments or press Enter to finish.')
        return True

    def _curve_name(self, sketch, actor):
        index, segment, _, _ = self.manager.history_segment_actors[actor]
        return sketch_curve_name(sketch.entities[index], segment)

    def _restore_targets(self, sketch, remaining):
        # A trim can split a polyline or shift entity indices. Resolve the
        # untouched sources by their curve identities after rebuilding actors.
        manager = self.manager
        sources = defaultdict(list)
        for actor, item in manager.history_segment_actors.items():
            if self._can_edit(item):
                sources[self._curve_name(sketch, actor)].append(actor)
        self.targets = [sources[name][0] for name in dict.fromkeys(remaining) if len(sources[name]) == 1]
        if self.targets:
            segments = [manager.history_segment_actors[actor][:2] for actor in self.targets]
            manager.set_history_selection(dict.fromkeys(('entity', index) for index, _ in segments), segments=segments)
