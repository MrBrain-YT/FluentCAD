"""Pick a chain in the sketch viewport and preview its associative offset."""
from collections import Counter
from uuid import uuid4

import build123d as cad
import numpy as np
import pyvista as pv

from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_offset import (build_offset_sides, offset_chain_closed, offset_profile_loops,
                                    offset_source_name, order_offset_chain)
from UI.model.sketch_offset_ellipse import exact_ellipse_candidate
from UI.model.sketch_offset_regular import regular_spline_candidate
from UI.model.sketch_offset_spans import ProfileSpanBinder
from UI.model.sketch_modify import TOLERANCE


class SketchOffsetSession:
    command = 'offset_chain'

    def __init__(self, manager, distance, chain_selection, corner_mode=None, *, both_sides=None, expression=None, match_topology=None):
        self.manager = manager
        self.distance = distance
        self.chain_selection = chain_selection
        self.corner_mode = corner_mode or (lambda: 'auto')
        self.both_sides = both_sides or (lambda: False)
        self.match_topology = match_topology or (lambda: False)
        self.expression = expression or (lambda: None)
        self.prompt = 'Offset: click a chain, a profile, or its segments. Press Enter to apply.'
        self.selected = []
        self.selected_holes = []
        self._selected_spans = []
        self._selected_parts = {}
        self.preselected_names = []
        self.seed = None
        self.preview_key = None
        self.preview = []
        self._load_sources()
        if not self.edges:
            raise ValueError('Offset needs a line, conic or spline with named sketch points.')

    def _load_sources(self):
        manager = self.manager
        sketch = manager.history_edit_graph.results[manager.history_edit_id]
        corner_names = {name for name, _ in sketch.corner_edges}
        sources = [(actor, offset_source_name(sketch.entities[index], segment) if index >= 0 else segment, edge)
                   for actor, (index, segment, edge, _) in manager.history_segment_actors.items()
                   if index >= 0 or segment in corner_names]
        counts = Counter(name for _, name, _ in sources)
        self.actors = {actor: name for actor, name, _ in sources if name is not None and counts[name] == 1}
        self.edges = {name: edge for actor, name, edge in sources if actor in self.actors}
        self.chains = {}
        self._profile_references = {}
        self._profiles = [(face, face.bounding_box()) for face in sketch.profiles] if len(sketch.profiles) <= 256 else []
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

    def _picked_profile(self):
        manager = self.manager
        if not self.chain_selection() or not manager.sketch_display['profiles'] or not self._profiles:
            return None
        world = manager._screen_to_sketch_plane()
        if world is None:
            return None
        point = cad.Vector(world)
        xyz = np.asarray(tuple(point))
        nearby = []
        for index, (face, bounds) in enumerate(self._profiles):
            if (np.all(xyz >= np.asarray(tuple(bounds.min)) - 1e-6)
                    and np.all(xyz <= np.asarray(tuple(bounds.max)) + 1e-6)
                    and face.is_inside(point, tolerance=1e-6)):
                nearby.append(index)
        if len(nearby) > 1:
            raise ValueError('Several sketch regions overlap here. Choose a boundary chain.')
        if not nearby:
            return None
        index = nearby[0]
        if index not in self._profile_references:
            visible = {name: edge for actor, name in self.actors.items() if actor.GetVisibility()
                       for edge in (self.edges[name],)}
            try:
                binder = ProfileSpanBinder(self.plane, visible, TOLERANCE)
                outer, holes = offset_profile_loops(self._profiles[index][0], visible, binder=binder)
                self._profile_references[index] = outer, holes, list(binder.spans.values()), binder.parts
            except (ValueError, RuntimeError) as exc:
                self._profile_references[index] = str(exc)
        result = self._profile_references[index]
        if isinstance(result, str):
            raise ValueError(result)
        return result

    def preselect(self, actors):
        self.preselected_names = list(dict.fromkeys(self.actors[actor] for actor in actors if actor in self.actors))
        self._use_preselection()

    def _clear_profile_selection(self):
        self.selected_holes = []
        self._selected_spans = []
        self._selected_parts = {}

    def _use_preselection(self):
        names = self.preselected_names
        self.selected = []
        self._clear_profile_selection()
        self.seed = names[0] if names else None
        try:
            if len(names) == 1 and self.chain_selection():
                self.selected = self._references(self.seed)
            elif names:
                self.selected = order_offset_chain({name: self.edges[name] for name in names}, self.seed)
        except ValueError as exc:
            self.seed = None
            self._show([], str(exc))
            return
        self.refresh_preview()

    def _references(self, name):
        if self.chain_selection():
            if name not in self.chains:
                try:
                    self.chains[name] = order_offset_chain(self.edges, name, automatic=True)
                except ValueError as exc:
                    self.chains[name] = str(exc)
            chain = self.chains[name]
            if isinstance(chain, str):
                raise ValueError(chain)
            return chain
        current = [ref for ref, _ in self.selected]
        if name in current:
            current.remove(name)
        else:
            current.append(name)
        if not current:
            return []
        seed = self.seed if self.seed in current else current[0]
        return order_offset_chain({ref: self.edges[ref] for ref in current}, seed)

    def _draw(self, edges, color, width):
        points, cells = [], []
        for edge in edges:
            count = 2 if edge.geom_type == cad.GeomType.LINE else 97
            cells.extend([count, *range(len(points), len(points) + count)])
            points.extend(tuple(edge.position_at(t)) for t in np.linspace(0, 1, count))
        if points:
            mesh = pv.PolyData(np.asarray(points))
            mesh.lines = np.asarray(cells, dtype=np.int64)
            self.preview.append(self.manager.plotter.add_mesh(mesh, color=color, line_width=width,
                                pickable=False, reset_camera=False, render=False))

    def _show(self, references, message, holes=(), parts=None):
        distance, join, both = self.distance(), self.corner_mode(), self.both_sides()
        expression = self.expression()
        if expression is not None:
            manager = self.manager
            try:
                distance = evaluate_expression(expression, manager.history_edit_graph.values_for(manager.history_edit_id))
            except ValueError as exc:
                self.clear_preview()
                manager.status_callback(str(exc))
                return
        match = self.match_topology()
        key = tuple(map(tuple, references)), tuple(tuple(map(tuple, chain)) for chain in holes), distance, join, both, match, message
        if key == self.preview_key:
            return
        self.clear_preview()
        self.preview_key = key
        if references:
            edges = {**self.edges, **parts} if parts else self.edges
            self._draw((edges[name] for chain in (references, *holes) for name, _ in chain), '#c58524', 4)
            try:
                sides = build_offset_sides(self.plane, edges, references, distance, join=join,
                                           both_sides=both, match_topology=match,
                                           exact_ellipse=not holes and exact_ellipse_candidate(edges, references, match),
                                           holes=holes, regular_spline=both and not holes and
                                           regular_spline_candidate(edges, references))
                for side, groups in sides:
                    self._draw((edge for group in groups for edge in group), '#3d84ca' if side == 'minus' else '#199987', 4)
            except (RuntimeError, ValueError) as exc:
                message = str(exc)
        self.manager.status_callback(message)
        self.manager.plotter.render()

    def hover(self):
        name = self._picked()
        try:
            if name is not None and (not self.selected or (
                not self.chain_selection() and name not in {ref for ref, _ in self.selected}
            )):
                self._show(self._references(name), self.prompt)
                return
            if name is None and not self.selected and (profile := self._picked_profile()) is not None:
                outer, holes, _, parts = profile
                self._show(outer, 'Click to select this profile boundary.', holes, parts)
                return
        except ValueError as exc:
            self._show(self.selected, str(exc), self.selected_holes, self._selected_parts)
            return
        self.refresh_preview()

    def refresh_preview(self):
        self._show(self.selected, self.prompt, self.selected_holes, self._selected_parts)

    def reset_selection(self):
        if self.preselected_names:
            self._use_preselection()
            return
        self.selected = []
        self._clear_profile_selection()
        self.seed = None
        self.hover()

    def apply(self):
        name = self._picked()
        try:
            if name is None:
                profile = self._picked_profile()
                if profile is None:
                    return False
                self.selected, self.selected_holes, self._selected_spans, self._selected_parts = profile
            else:
                self.selected = self._references(name)
                self._clear_profile_selection()
        except ValueError as exc:
            self._show(self.selected, str(exc), self.selected_holes, self._selected_parts)
            return False
        self.preselected_names.clear()
        if self.seed not in {ref for ref, _ in self.selected}:
            self.seed = self.selected[0][0] if self.selected else None
        self.refresh_preview()
        return True

    def confirm(self):
        if not self.selected:
            self.manager.status_callback('Offset: select the source chain first.')
            return False
        manager = self.manager
        graph, feature_id = manager.history_edit_graph, manager.history_edit_id
        features = graph.features
        feature = next(item for item in features if item.id == feature_id)
        both, match = self.both_sides(), self.match_topology()
        edges = {**self.edges, **self._selected_parts} if self._selected_parts else self.edges
        entry = {'id': uuid4().hex, 'sources': self.selected, 'distance': self.expression() or self.distance(),
                 'closed': offset_chain_closed(edges, self.selected), 'join': self.corner_mode()}
        if both:
            entry['both_sides'] = True
        if match:
            entry['match_topology'] = True
        if self.selected_holes:
            entry['holes'] = self.selected_holes
        elif exact_ellipse_candidate(edges, self.selected, match):
            entry['exact_ellipse'] = True
        if self._selected_spans:
            entry['spans'] = self._selected_spans
        if both and not self.selected_holes and regular_spline_candidate(edges, self.selected):
            entry['regular_spline_pair'] = True
        feature.parameters.setdefault('offsets', []).append(entry)
        try:
            candidate = FeatureGraph(features, graph.parameters, previous=graph)
            if (both or match or self.selected_holes or self._selected_spans) and (candidate.blocked.keys() - graph.blocked.keys()
                         or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                                for key, issues in candidate.link_issues.items())):
                raise ValueError('Offset would break a dependent sketch or model feature.')
        except (ValueError, RuntimeError) as exc:
            manager.status_callback(str(exc))
            return False
        self.clear_preview()
        self.selected = []
        self._clear_profile_selection()
        self.preselected_names.clear()
        self.seed = None
        manager.record_sketch_constraint_change(candidate)
        manager.history_edit_graph = candidate
        manager.history_selection = None
        manager.render_history_sketch()
        self._load_sources()
        manager.status_callback(f'{"Two-sided" if both else "Associative"} offset applied. {self.prompt}')
        return True
