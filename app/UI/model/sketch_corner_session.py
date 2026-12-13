"""Two-segment selection and live corner preview in the sketch viewport."""
from collections import Counter
from uuid import uuid4

import build123d as cad

from UI.model.curve_spans import curve_interval
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_corners import build_corner, common_corner, corner_source_name
from UI.model.sketch_corner_intersection import build_intersection_corner, support_cut_ends
from UI.model.sketch_parallel_fillet import build_parallel_fillet, parallel_fillet_picks
from UI.model.sketch_modify import TOLERANCE


class SketchCornerSession:
    def __init__(self, manager, command, size, *, mode=None, secondary=None, intersection=None, parallel=None):
        self.manager = manager
        self.command = command
        self.size = size
        self.mode = mode or (lambda: 'equal')
        self.secondary = secondary or (lambda: None)
        self.intersection = intersection or (lambda: False)
        self.parallel = parallel or (lambda: False)
        self.ray_points = []
        self.prompt = f'{command.title()}: click a corner or select its two segments.'
        self.selected = []
        self.preview = []
        self.preview_key = None
        self._load_sources()

    def _load_sources(self):
        manager = self.manager
        sketch = manager.history_edit_graph.results[manager.history_edit_id]
        sources = [(actor, corner_source_name(sketch.entities[index], segment, edge), edge)
                   for actor, (index, segment, edge, _) in manager.history_segment_actors.items()
                   if index >= 0]
        counts = Counter(name for _, name, _ in sources)
        self.actors = {actor: name for actor, name, _ in sources if name is not None and counts[name] == 1}
        self.edges = {name: edge for actor, name, edge in sources if actor in self.actors}
        self.plane = sketch.plane

    def clear_preview(self):
        for actor in self.preview:
            self.manager.plotter.remove_actor(actor, render=False)
        if self.preview:
            self.preview.clear()
            self.manager.plotter.render()
        self.preview_key = None

    def close(self):
        self.clear_preview()

    def _picked(self):
        picker = self.manager._pick_actor(self.actors, tolerance=.006)
        return self.actors.get(picker.GetActor()) if picker is not None else None

    def _picked_corner(self):
        manager = self.manager
        name = manager._history_handle_at_cursor(named_only=True)
        if name is None:
            return None
        state = manager.history_edit_graph.results[manager.history_edit_id].constraint_status
        point = cad.Vector(*manager.get_global_pos_in_sketch(state.points[name]))
        names = [ref for ref, edge in self.edges.items()
                 if any((edge.position_at(end) - point).length <= TOLERANCE for end in (0, 1))]
        if len(names) != 2 or (self.selected and self.selected[0] not in names):
            return None
        try:
            common_corner(*(self.edges[ref] for ref in names))
        except ValueError:
            return None
        return names

    def preselect(self, actors):
        if self._support_mode():
            self.reset_intersection()
            return
        names = list(dict.fromkeys(self.actors[actor] for actor in actors if actor in self.actors))
        if len(names) > 2:
            self._show([], 'Select two segments for a single corner.')
            return
        if len(names) == 2:
            try:
                common_corner(*(self.edges[name] for name in names))
            except ValueError as exc:
                self.selected = names[:1]
                self._show(self.selected, str(exc))
                return
        self.selected = names
        self.refresh_preview()

    def reset_intersection(self):
        self.selected = []
        self.ray_points = []
        self.refresh_preview()

    def _intersection_pointer(self):
        point = self.manager._screen_to_sketch_plane()
        if point is None:
            raise ValueError('Click the part of each line you want to keep.')
        return cad.Vector(point)

    def _support_mode(self):
        return 'parallel' if self.parallel() else 'intersection' if self.intersection() else None

    def _support_selection(self, edges, points):
        if self.parallel():
            return parallel_fillet_picks(self.plane, edges, points, TOLERANCE)
        if self.intersection():
            return support_cut_ends(self.plane, edges, points, TOLERANCE), None
        return common_corner(*edges), None

    def _authored(self):
        mode = self.mode()
        return mode, self.size(), self.secondary() if mode != 'equal' else None

    def _resolved(self, authored):
        mode, size, second = authored
        manager = self.manager
        variables = manager.history_edit_graph.values_for(manager.history_edit_id)
        if isinstance(size, str):
            size = evaluate_expression(size, variables)
        if isinstance(second, str):
            second = evaluate_expression(second, variables)
        return mode, size, second

    def swap_sides(self):
        if len(self.selected) != 2 or self.mode() == 'equal':
            self.manager.status_callback('Select both chamfer sides to swap the first and second setback.')
            return False
        self.selected.reverse()
        self.ray_points.reverse()
        self.refresh_preview()
        return True

    def _show(self, names, message=None, *, rays=None):
        authored = self._authored()
        manager = self.manager
        edges = [self.edges[name] for name in names]
        ends = station = None
        invalid = False
        support_mode = self._support_mode()
        if message is None:
            if support_mode == 'parallel':
                message = 'Click the first fillet station, then the part of the second line to keep.'
            elif support_mode == 'intersection':
                message = 'Click the part of each straight line you want to keep.'
            else:
                message = 'Select the second segment sharing an endpoint.' if self.selected else self.prompt
        if len(edges) == 2:
            try:
                ends, station = self._support_selection(edges, self.ray_points if rays is None else rays)
            except ValueError as exc:
                message, invalid = str(exc), True
        key = tuple(names), authored, support_mode, ends, station, message
        if key == self.preview_key:
            return
        self.clear_preview()
        self.preview_key = key
        for index, edge in enumerate(edges):
            color = '#3d84ca' if index == 1 and (authored[0] != 'equal' or support_mode) else '#c58524'
            self.preview.append(manager.draw_sketch_edge(edge, color, 4, pickable=False))
        if len(edges) == 2 and not invalid:
            try:
                mode, size, second = self._resolved(authored)
                if support_mode == 'parallel':
                    connector, cuts = build_parallel_fillet(self.plane, edges, ends, station, TOLERANCE)
                elif support_mode == 'intersection':
                    connector, cuts = build_intersection_corner(self.plane, edges, ends, self.command,
                                                                 size, mode, second, TOLERANCE)
                else:
                    connector, cuts = build_corner(self.plane, edges, ends, self.command, size,
                                                   mode=mode, secondary=second)
                for edge, interval in zip(edges, cuts):
                    part = curve_interval(edge, *interval)
                    self.preview.append(manager.draw_sketch_edge(part, '#199987', 5, pickable=False))
                self.preview.append(manager.draw_sketch_edge(connector, '#199987', 5, pickable=False))
            except (ValueError, RuntimeError) as exc:
                message = str(exc)
            else:
                message = 'Press Enter or click Apply Corner.' if len(self.selected) == 2 else 'Click to select this corner.'
                if support_mode == 'parallel':
                    message = f'Radius: {connector.radius:.8g} mm. {message}'
        manager.status_callback(message)
        manager.plotter.render()

    def hover(self):
        if self._support_mode():
            if len(self.selected) == 1 and (name := self._picked()) is not None and name != self.selected[0]:
                try:
                    self._show([self.selected[0], name], rays=[*self.ray_points, self._intersection_pointer()])
                except ValueError as exc:
                    self._show(self.selected, str(exc))
            else:
                self.refresh_preview()
            return
        names = self.selected.copy()
        if len(names) < 2:
            if corner := self._picked_corner():
                names = corner
            else:
                name = self._picked()
                if name is not None and name not in names:
                    names.append(name)
        self._show(names)

    def refresh_preview(self):
        self._show(self.selected)

    def apply(self):
        if self._support_mode():
            return self._pick_intersection_ray()
        if len(self.selected) < 2 and (corner := self._picked_corner()):
            self.selected = corner
            self.refresh_preview()
            return True
        name = self._picked()
        if name is None:
            return False
        if not self.selected or name == self.selected[0]:
            self.selected = [name] if not self.selected else []
        else:
            try:
                common_corner(self.edges[self.selected[0]], self.edges[name])
            except ValueError as exc:
                self.manager.status_callback(str(exc))
                return False
            self.selected = [self.selected[0], name]
        self.preview_key = None
        self.refresh_preview()
        return True

    def _pick_intersection_ray(self):
        name = self._picked()
        if name is None:
            return False
        try:
            if self.edges[name].geom_type != cad.GeomType.LINE:
                raise ValueError('Intersection mode needs two straight segments.')
            if self.selected and name == self.selected[0]:
                self.reset_intersection()
                return True
            point = self._intersection_pointer()
            if self.selected:
                proposed = [self.selected[0], name]
                rays = [self.ray_points[0], point]
                self._support_selection([self.edges[ref] for ref in proposed], rays)
            else:
                proposed, rays = [name], [point]
            self.selected, self.ray_points = proposed, rays
        except ValueError as exc:
            self._show(self.selected, str(exc))
            return False
        self.refresh_preview()
        return True

    def confirm(self):
        manager = self.manager
        if len(self.selected) != 2:
            manager.status_callback('Select both segments of the corner first.')
            return False
        graph = manager.history_edit_graph
        features = graph.features
        feature = next(item for item in features if item.id == manager.history_edit_id)
        try:
            ends, station = self._support_selection([self.edges[name] for name in self.selected], self.ray_points)
            mode, size, second = self._authored()
            entry = {'id': uuid4().hex, 'kind': self.command, 'size': size,
                     'sources': self.selected.copy(), 'ends': list(ends)}
            if mode != 'equal':
                entry.update(mode=mode, secondary=second)
            if self.parallel():
                entry.pop('size')
                entry['parallel_station'] = station
            elif self.intersection():
                entry['support_intersection'] = True
            feature.parameters.setdefault('corners', []).append(entry)
            candidate = FeatureGraph(features, graph.parameters, previous=graph)
            if (candidate.blocked.keys() - graph.blocked.keys()
                    or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                           for key, issues in candidate.link_issues.items())):
                raise ValueError('The corner would break a dependent sketch or model feature.')
        except (ValueError, RuntimeError) as exc:
            manager.status_callback(str(exc))
            return False
        self.clear_preview()
        self.selected.clear()
        self.ray_points.clear()
        manager.record_sketch_constraint_change(candidate)
        manager.history_selection = None
        manager.history_edit_graph = candidate
        manager.render_history_sketch()
        self._load_sources()
        manager.status_callback(f'{self.command.title()} applied. {self.prompt}')
        return True
