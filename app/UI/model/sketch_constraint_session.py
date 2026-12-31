"""Select sketch geometry, preview a solve and apply it on click."""
from collections import Counter
import math

import build123d as cad
import numpy as np
import pyvista as pv

from UI.model.profiles import indexed_sketch_edges
from UI.model.scene_constraint_rules import ConstraintTarget, SCENE_CONSTRAINTS, SELECTIONS, constraint_from_targets
from UI.model.sketch_constraint_feedback import constraint_title, selection_prompt
from UI.model.sketch_constraints import segment_reference
from UI.model.sketch_drag import add_sketch_constraint, remove_sketch_constraints


INPUT_COLOR = '#c58524'
HOVER_COLOR = '#2383cb'
SOLUTION_COLOR = '#199987'


def _same_relation(item, entry):
    kind, refs = entry['kind'], entry['entities']
    if item['kind'] != kind:
        return False
    other = item['entities']
    if kind in ('horizontal', 'vertical'):
        return set(other[0]) == set(refs[0])
    if kind in ('parallel', 'perpendicular', 'collinear', 'equal_length'):
        return set(map(frozenset, other)) == set(map(frozenset, refs))
    if kind in ('coincident', 'equal_radius', 'equal_radius_arc_arc', 'concentric',
                'concentric_arc_arc', 'concentric_centers', 'tangent_circles_external',
                'tangent_circles_internal'):
        return other == refs or other == refs[::-1]
    return other == refs and item.get('value') == entry.get('value')


class SketchConstraintSession:
    command = 'constraint'

    def __init__(self, manager, mode):
        self.manager = manager
        self.mode = mode
        self.title = SCENE_CONSTRAINTS[mode]
        self.russian = False
        self.patterns = SELECTIONS[mode]
        self.sketch_id = manager.history_edit_id
        self._use_graph(manager.history_edit_graph)
        self.selected = []
        self.preview = []
        self.preview_key = None
        self.candidate = None
        self.message = ''
        self.action_label = ''
        self.contact_actors = {}

    def _use_graph(self, graph):
        self.source_graph = graph
        params = graph.feature_step(self.sketch_id).parameters
        self.entities = params.get('entities', [])
        self.constraints = params.get('constraints', [])

    def _matching_patterns(self, targets):
        kinds = Counter(target.kind for target in targets)
        return [pattern for pattern in self.patterns if not kinds - Counter(pattern)]

    def _ordered_targets(self, targets):
        pattern = next((pattern for pattern in self._matching_patterns(targets) if len(pattern) == len(targets)), None)
        if pattern is None:
            return None
        order = tuple(dict.fromkeys(pattern))
        return sorted(targets, key=lambda target: order.index(target.kind))

    def _selectable(self, reference, index):
        if self.mode == 'coincident' and reference[0] in ('spline', 'ellipse'):
            from UI.model.sketch_point_curve import supports_sliding_spline
            manager = self.manager
            sketch = manager.history_edit_graph.results[manager.history_edit_id]
            entity = self.entities[index]
            eligible = (not entity.get('curve_spans') if reference[0] == 'ellipse' else supports_sliding_spline(entity))
            return eligible and not getattr(sketch.tools[index], 'corner_limits', {})
        return True

    def preselect(self, points, actors):
        manager = self.manager
        state = manager.history_edit_graph.results[manager.history_edit_id].constraint_status
        if state is None or not (points or actors):
            self.message = self.prompt()
            manager.status_callback(self.message)
            return
        kinds = {kind for pattern in self.patterns for kind in pattern}
        curves = {}
        for actor in actors:
            index, segment, edge, _ = manager.history_segment_actors[actor]
            reference = segment_reference(self.entities, index, segment, splines='spline' in kinds, ellipses='ellipse' in kinds)
            if reference is not None and reference[0] in kinds and self._selectable(reference, index):
                curves.setdefault(reference, (actor, index, edge))
        handles = {name for _, refs in curves for name in refs}
        selected = [(ConstraintTarget('point', (name,)), None) for name in points
                    if 'point' in kinds and name in state.points and name not in handles]
        for (kind, refs), (actor, index, edge) in curves.items():
            endpoint = None
            if self.mode in ('tangent', 'curvature'):
                if kind in ('arc', 'spline', 'circle', 'line'):
                    self.contact_actors[actor] = kind, refs, index
                if kind in ('arc', 'spline', 'line'):
                    ends = self._endpoints(kind, index, refs)
                    hints = [name for name in ends if name in points]
                    if len(hints) == 1:
                        endpoint = hints[0]
                    else:
                        others = [other for other_actor, _, other in curves.values() if other_actor != actor]
                        endpoint = min(ends, key=lambda name: self._endpoint_distance(state, name, others))
            selected.append((ConstraintTarget(kind, refs, endpoint, curve_index=index), edge))
        if (not selected or not self._matching_patterns([target for target, _ in selected])
                or len(curves) != len(actors) or any(name not in state.points for name in points)
                or ('point' not in kinds and any(name not in handles for name in points))):
            self._reject_preselection('Выделение не подходит.' if self.russian else 'Incompatible selection.')
            return
        self.selected = selected
        self._preview(None, state)
        if self.has_complete_selection() and self.candidate is None and not self.contact_actors:
            # A conflicting or duplicate preselection must not trap the tool
            # in an uncommittable preview. Keep the error until the next pick.
            self._reject_preselection(self.message)

    def _reject_preselection(self, reason):
        self.selected.clear()
        self.contact_actors.clear()
        self.clear_preview(render=False)
        self.manager.set_history_selection([])
        self.preview_key = (), None
        self.message = f'{reason} {self.prompt()}'
        self.manager.status_callback(self.message)

    def apply_preselection(self):
        """A ribbon command on a complete selection is a single operation."""
        if self.mode in ('tangent', 'curvature', 'polygon') or not self.has_complete_selection():
            return False
        return self._commit(finish=True)

    def _endpoint_distance(self, state, name, edges):
        vertex = cad.Vertex(*self.manager.get_global_pos_in_sketch(state.points[name]))
        return min((vertex.distance_to(edge) for edge in edges), default=0.)

    def _endpoints(self, kind, index, refs):
        if kind == 'line':
            return refs
        names = self.entities[index]['points']
        return names[0], names[1] if kind == 'arc' else names[-1]

    @staticmethod
    def _circle_angle(state, refs, position):
        dx, dy = position - state.points[refs[0]]
        return round(math.degrees(math.atan2(dy, dx)))

    def _allowed(self):
        targets = [target for target, _ in self.selected]
        kinds = Counter(target.kind for target in targets)
        return tuple(dict.fromkeys(kind for pattern in self._matching_patterns(targets)
                                   for kind in Counter(pattern) - kinds))

    def has_complete_selection(self):
        return self._ordered_targets([target for target, _ in self.selected]) is not None

    def prompt(self):
        return selection_prompt(self.mode, len(self.selected), self._allowed(), self.russian)

    def clear_preview(self, *, render=True):
        for actor in self.preview:
            self.manager.plotter.remove_actor(actor, render=False)
        if self.preview:
            self.preview.clear()
            if render:
                self.manager.plotter.render()
        self.preview_key = None
        self.candidate = None

    def cursor_hint(self, visible):
        callback = getattr(self.manager, 'sketch_snap_hint_callback', None)
        if callback is None:
            return
        if visible:
            try:
                world = self.manager._screen_to_sketch_plane()
            except ValueError:
                pass
            else:
                callback(world, 'constraint_' + self.mode)
                return
        callback(None, None)

    def close(self):
        self.cursor_hint(False)
        self.clear_preview()

    def _pick(self, state):
        manager = self.manager
        allowed = self._allowed()
        excluded = {(target.kind, target.refs) for target, _ in self.selected}
        if 'point' in allowed:
            point = manager._history_handle_at_cursor(
                named_only=True, excluded={refs[0] for kind, refs in excluded if kind == 'point'})
            if point is not None:
                return ConstraintTarget('point', (point,)), None
        if 'origin' in allowed and self._at_sketch_origin():
            return ConstraintTarget('origin', ()), None
        if not any(kind not in ('point', 'origin') for kind in allowed):
            return None
        targets = {}
        for actor, (index, segment, edge, _) in manager.history_segment_actors.items():
            reference = segment_reference(self.entities, index, segment, splines='spline' in allowed, ellipses='ellipse' in allowed)
            if reference is not None and reference[0] in allowed and reference not in excluded and self._selectable(reference, index):
                targets[actor] = reference, index, edge
        picker = manager._pick_actor(targets, tolerance=.006)
        if picker is None:
            return None
        (kind, refs), index, edge = targets[picker.GetActor()]
        endpoint, angle = None, None
        if self.mode in ('tangent', 'curvature'):
            position = manager.get_local_pos_in_sketch(picker.GetPickPosition())
            if kind in ('arc', 'spline', 'line'):
                endpoint = min(self._endpoints(kind, index, refs), key=lambda name: np.linalg.norm(state.points[name] - position))
            elif kind == 'circle' and (not self.selected or self.selected[0][0].kind == 'spline'):
                try:
                    position = manager.get_local_pos_in_sketch(manager._screen_to_sketch_plane())
                except ValueError:
                    pass
                angle = self._circle_angle(state, refs, position)
        return ConstraintTarget(kind, refs, endpoint, angle, index), edge

    def _at_sketch_origin(self):
        plotter = self.manager.plotter
        renderer = plotter.renderer
        renderer.SetWorldPoint(*self.manager.get_global_pos_in_sketch((0., 0.)), 1.)
        renderer.WorldToDisplay()
        x, y, depth = renderer.GetDisplayPoint()
        px, py = plotter.iren.get_event_position()
        return 0 <= depth <= 1 and (px - x)**2 + (py - y)**2 <= (7 * max(1., plotter.ren_win.GetDPI() / 72.))**2

    def _refine_contact(self, state):
        if not self.contact_actors:
            return
        picker = self.manager._pick_actor(self.contact_actors, tolerance=.006)
        if picker is None:
            return
        kind, refs, index = self.contact_actors[picker.GetActor()]
        position = self.manager.get_local_pos_in_sketch(picker.GetPickPosition())
        for slot, (target, edge) in enumerate(self.selected):
            if (target.kind, target.refs) != (kind, refs):
                continue
            if kind in ('arc', 'spline', 'line'):
                endpoint = min(self._endpoints(kind, index, refs), key=lambda name: np.linalg.norm(state.points[name] - position))
                self.selected[slot] = ConstraintTarget(kind, refs, endpoint), edge
            elif kind == 'circle' and (not self.has_complete_selection()
                                       or any(item.kind == 'spline' for item, _ in self.selected)):
                self.selected[slot] = ConstraintTarget(kind, refs, angle=self._circle_angle(state, refs, position)), edge
            break

    def _highlight(self, target, edge, state, color):
        manager = self.manager
        if edge is not None:
            self.preview.append(manager.draw_sketch_edge(edge, color, 4, pickable=False))
        name = target.refs[0] if target.kind == 'point' else target.endpoint
        if name is not None or target.kind == 'origin':
            point = (0., 0.) if target.kind == 'origin' else state.points[name]
            world = manager.get_global_pos_in_sketch(point)
            self.preview.append(manager.plotter.add_points(world, color=color, point_size=15,
                                pickable=False, reset_camera=False, render=False))

    def _draw_solution(self, sketch, initial):
        manager = self.manager
        changed_points = {name: manager.get_global_pos_in_sketch(point)
                          for name, point in sketch.constraint_status.points.items()
                          if np.linalg.norm(point - initial.points[name]) > 1e-6}
        changed = set(changed_points)
        changed.update(name for name, radius in sketch.constraint_status.radii.items()
                       if abs(radius - initial.radii[name]) > 1e-6)
        if not changed:
            return
        vertices, cells = [], []
        for index, tool in enumerate(sketch.tools):
            if getattr(tool, 'is_construction', False) and not manager.sketch_display['construction']:
                continue
            for segment, edge in indexed_sketch_edges(tool, manager.active_normal):
                # Don't paint unrelated lines and circular geometry as part of the solution.
                reference = segment_reference(self.entities, index, segment)
                if reference is not None and changed.isdisjoint(reference[1]):
                    continue
                steps = 2 if edge.geom_type.name == 'LINE' else 65
                cells.extend([steps, *range(len(vertices), len(vertices) + steps)])
                vertices.extend(tuple(edge.position_at(t)) for t in np.linspace(0, 1, steps))
        if vertices:
            mesh = pv.PolyData(np.asarray(vertices))
            mesh.lines = np.asarray(cells, dtype=np.int64)
            self.preview.append(manager.plotter.add_mesh(mesh, color=SOLUTION_COLOR, line_width=3,
                                pickable=False, reset_camera=False, render=False))
        if changed_points:
            self.preview.append(manager.plotter.add_points(np.asarray(list(changed_points.values())), color=SOLUTION_COLOR,
                                point_size=10, pickable=False, reset_camera=False, render=False))

    def _preview(self, picked, state):
        key = tuple(target for target, _ in self.selected), picked[0] if picked is not None else None
        if key == self.preview_key:
            return
        self.clear_preview(render=False)
        self.preview_key = key
        manager = self.manager
        self.message = self.prompt()
        for target, edge in self.selected:
            self._highlight(target, edge, state, INPUT_COLOR)
        if picked is not None:
            self._highlight(*picked, state, HOVER_COLOR)
        targets = self._ordered_targets([target for target, _ in self.selected] + ([picked[0]] if picked is not None else []))
        if targets is not None:
            try:
                if self.mode in ('tangent', 'curvature') and [target.kind for target in targets] == ['spline', 'circle']:
                    spline, circle = targets
                    if circle.angle is None:
                        angle = self._circle_angle(state, circle.refs, state.points[spline.endpoint])
                        targets[1] = ConstraintTarget('circle', circle.refs, angle=angle)
                entry = constraint_from_targets(self.mode, targets, state.points, state.radii)
                if entry is not None:
                    self._solve(entry, state)
            except (ValueError, RuntimeError) as exc:
                self.message = str(exc)
        manager.status_callback(self.message)
        manager.plotter.render()

    def _solve(self, entry, state):
        manager = self.manager
        graph, feature_id = manager.history_edit_graph, manager.history_edit_id
        existing = self.constraints
        kind, refs = entry['kind'], entry['entities']
        label = constraint_title(kind if self.mode == 'horizontal_vertical' else self.mode, self.russian)
        current = None
        if self.mode == 'fixed':
            current = next((i for i, item in enumerate(existing) if item['kind'] == kind and
                            (item['entities'] == refs or
                             kind == 'fixed_curve' and set(item['entities'][0]) == set(refs[0]))), None)
            if self.russian:
                label = ('Освободить' if current is not None else 'Закрепить') + (' точку' if kind == 'fixed' else ' кривую')
            else:
                label = ('Unfix' if current is not None else 'Fix') + (' point' if kind == 'fixed' else ' curve')
        if current is not None:
            candidate = remove_sketch_constraints(graph, feature_id, [current], keep_solved_geometry=True)
        else:
            if any(_same_relation(item, entry) for item in existing):
                raise ValueError('Такое ограничение уже есть.' if self.russian else 'This constraint already exists.')
            candidate = add_sketch_constraint(graph, feature_id, entry)
        self._draw_solution(candidate.results[feature_id], state)
        self.candidate = candidate
        self.action_label = label
        if self.russian:
            action = 'Щёлкните или нажмите Enter' if self.has_complete_selection() else 'Щёлкните'
            self.message = f'{label} · Предпросмотр. {action} для применения.'
        else:
            action = 'Click or press Enter' if self.has_complete_selection() else 'Click'
            self.message = f'{label} preview. {action} to apply.'

    def _idle_badge(self):
        # A repeatable tool stays open after applying a constraint. Its new
        # badge should be immediately selectable without an intervening Esc.
        if not self.selected:
            return self.manager.history_constraint_at(include_dimensions=False)

    def _current(self):
        manager = self.manager
        if manager.sketch_modifier is not self:
            return False
        if manager.history_edit_graph is self.source_graph and manager.history_edit_id == self.sketch_id:
            return True
        manager.stop_sketch_modifier()
        manager.status_callback('Эскиз изменился. Выберите объекты заново.' if self.russian else
                                'The sketch changed. Select the geometry again.')
        return False

    def hover(self):
        if not self._current():
            return
        manager = self.manager
        if (index := self._idle_badge()) is not None:
            self.cursor_hint(False)
            self.clear_preview(render=False)
            manager.hover_target = 'constraint', index
            manager.hover_actor = manager._draw_history_hover('constraint', index)
            manager.plotter.render()
            return
        self.cursor_hint(True)
        state = manager.history_edit_graph.results[manager.history_edit_id].constraint_status
        if state is not None:
            self._refine_contact(state)
            self._preview(None if self.has_complete_selection() else self._pick(state), state)

    def _unpick(self, state):
        """Click an existing input again to correct a partial selection."""
        manager = self.manager
        point = (manager._history_handle_at_cursor(named_only=True)
                 if any(target.kind == 'point' for target, _ in self.selected) else None)
        edges = {id(edge): i for i, (_, edge) in enumerate(self.selected) if edge is not None}
        slot = next((i for i, (target, _) in enumerate(self.selected)
                     if (target.kind == 'point' and target.refs[0] == point)
                     or (target.kind == 'origin' and self._at_sketch_origin())), None)
        if slot is None and edges:
            actors = {actor: edges[id(edge)] for actor, (_, _, edge, _) in manager.history_segment_actors.items()
                      if id(edge) in edges}
            picker = manager._pick_actor(actors, tolerance=.006)
            if picker is not None:
                slot = actors[picker.GetActor()]
        if slot is None:
            return False
        target, _ = self.selected.pop(slot)
        self.contact_actors = {actor: ref for actor, ref in self.contact_actors.items()
                               if ref[:2] != (target.kind, target.refs)}
        if manager.history_selection_items:
            manager.set_history_selection([], render=False)
        self._preview(None, state)
        return True

    def apply(self):
        if not self._current():
            return False
        manager = self.manager
        if (index := self._idle_badge()) is not None:
            manager.stop_sketch_modifier()
            return manager.select_history_constraint(index)
        state = manager.history_edit_graph.results[manager.history_edit_id].constraint_status
        if self.has_complete_selection():
            self._preview(None, state)
            return self._commit()
        picked = self._pick(state) if state is not None else None
        if picked is None:
            if self.selected and self._unpick(state):
                return False
            self._preview(None, state)
            reason = 'Выберите подходящий объект.' if self.russian else 'No matching target here.'
            self.message = f'{reason} {self.prompt()}'
            manager.status_callback(self.message)
            return False
        self._preview(picked, state)
        if self.candidate is None:
            targets = [target for target, _ in self.selected] + [picked[0]]
            if self._ordered_targets(targets) is None:
                self.selected.append(picked)
                self._preview(None, state)
            elif self.selected and self.selected[0][0].kind == 'point' and picked[0].kind != 'point':
                # The first point may sit on its own segment. A second click
                # there should undo the pick, not try to attach it to itself.
                self._unpick(state)
            return False
        return self._commit()

    def _commit(self, *, finish=False):
        candidate = self.candidate
        if candidate is None or not self._current():
            return False
        manager = self.manager
        self.clear_preview(render=False)
        self.selected.clear()
        self.contact_actors.clear()
        manager.record_sketch_constraint_change(candidate)
        manager.history_edit_graph = candidate
        self._use_graph(candidate)
        manager.history_selection = None
        manager.render_history_sketch()
        self.message = f'{self.action_label} · Готово.' if self.russian else f'{self.action_label} applied.'
        if finish:
            manager.stop_sketch_modifier()
        else:
            self.message += ' ' + self.prompt()
        manager.status_callback(self.message)
        return True
