"""Select a sketch pattern's sources and reference in the scene."""
from uuid import uuid4

import build123d as cad
import numpy as np

from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_constraint_badges import ConstraintBadges
from UI.model.sketch_pattern_grips import SketchPatternGrips
from UI.model.sketch_mirror_session import SketchMirrorSession
from UI.model.sketch_pattern import (RECTANGULAR_DEFAULTS, RECTANGULAR_OPTIONS, SKETCH_X_DIRECTION, UNCHANGED_AXIS,
                                     build_sketch_pattern, rectangular_direction,
                                     edit_circular_pattern, edit_rectangular_pattern, sketch_pattern_entry,
                                     sketch_pattern_instance_anchors, sketch_x_direction)


class SketchPatternSession(SketchMirrorSession):
    command = 'sketch_pattern'

    def __init__(self, manager, kind, settings, *, suppressed=None, edit_id=None, authored=None,
                 canvas_suppression=None):
        self.kind = kind
        self.settings = settings
        self.suppressed = suppressed or tuple
        self.edit_id = edit_id
        self.authored = authored or settings
        self.hidden_copies = {}
        self.canvas_suppression = canvas_suppression
        self.copy_badges = ConstraintBadges(manager.plotter)
        self.manipulators = SketchPatternGrips(manager, canvas_suppression)
        self.reference = None
        self.second_reference = None
        self._picking = None
        self._edited_reference = None
        self._edited_second = UNCHANGED_AXIS
        label = 'Direction' if kind == 'rectangular' else 'Center'
        self.prompt = f'{kind.title()} Pattern: select curves and points, then click Select {label}.'
        super().__init__(manager)
        if self.edit_id is not None:
            graph, sketch_id = manager.history_edit_graph, manager.history_edit_id
            entry = sketch_pattern_entry(graph, sketch_id, self.edit_id, kind=self.kind)
            if self.kind == 'rectangular':
                self.reference = entry['direction']
                self.second_reference = entry.get('direction_y')
                reference_available = self.reference in self.edges and (
                    self.second_reference is None or self.second_reference in self.edges)
            else:
                center = entry['center']
                if isinstance(center, str):
                    self.reference = center
                    reference_available = center in self.points
                else:
                    from UI.model.expressions import evaluate_expression
                    self.reference = tuple(evaluate_expression(str(value), graph.values_for(sketch_id)) for value in center)
                    reference_available = True
            self.selected = ([('curve', name) for name in entry.get('curves', ())] +
                             [('point', name) for name in entry.get('points', ())])
            if (not reference_available or any(name not in (self.edges if kind == 'curve' else self.points)
                                                for kind, name in self.selected)):
                raise ValueError('The pattern reference or sources are not available for preview.')
            self.selecting_axis = True
            self._hide_saved_copies()

    def _load_sources(self):
        super()._load_sources()
        if self.kind == 'rectangular':
            self.edges[SKETCH_X_DIRECTION] = sketch_x_direction(self.plane), True

    def use_sketch_axes(self):
        if self.kind != 'rectangular' or not self.selected:
            return False
        self.selecting_axis = True
        self._picking = None
        self.reference = self._edited_reference = SKETCH_X_DIRECTION
        self.second_reference = self._edited_second = None
        self.refresh_preview()
        return True

    def _hide_saved_copies(self):
        self.manager.history_pattern_badges.set_pattern_visible(self.edit_id, False)
        prefix = f'pattern:{self.edit_id}:'
        actors = {actor: name for actor, name in self.actors.items()}
        actors.update(self.manager.history_mirror_point_actors)
        self.hidden_copies = {actor: actor.GetVisibility() for actor, name in actors.items() if name.startswith(prefix)}
        for actor in self.hidden_copies:
            actor.SetVisibility(False)

    def clear_preview(self):
        self.copy_badges.close()
        self.manipulators.clear()
        super().clear_preview()

    def close(self):
        if self.edit_id is not None:
            self.manager.history_pattern_badges.set_pattern_visible(self.edit_id, True)
        had_hidden_copies = bool(self.hidden_copies)
        for actor, visible in self.hidden_copies.items():
            actor.SetVisibility(visible)
        self.hidden_copies.clear()
        had_preview = bool(self.preview)
        super().close()
        if (had_hidden_copies or self.edit_id is not None) and not had_preview:
            self.manager.plotter.render()

    @property
    def repicking_reference(self):
        return self._picking is not None

    def choose_reference(self):
        return self._choose_pattern_reference('primary')

    def choose_second_direction(self):
        return self.kind == 'rectangular' and self._choose_pattern_reference('secondary')

    def clear_second_direction(self):
        if self.kind != 'rectangular' or not self.selecting_axis:
            return False
        self._picking = None
        self._edited_second = self.second_reference = None
        self.refresh_preview()
        return True

    def _choose_pattern_reference(self, which):
        if not self.selected:
            self.manager.status_callback(self.prompt)
            return False
        if which == 'secondary' and self.reference is None:
            self.manager.status_callback('Select the first pattern direction before the second.')
            return False
        self.selecting_axis = True
        self._picking = which
        self.refresh_preview()
        return True

    def _pick_direction(self):
        actors = {actor: name for actor, name in self.actors.items()
                  if self.edges[name][0].geom_type == cad.GeomType.LINE}
        picker = self.manager._pick_actor(actors, tolerance=.006)
        return actors.get(picker.GetActor()) if picker is not None else None

    def _validate_direction_pair(self, primary, secondary):
        if secondary is not None:
            u, v = (rectangular_direction(self.edges[name][0]) for name in (primary, secondary))
            if u.cross(v).length < 1e-6:
                raise ValueError('The two pattern directions cannot be parallel.')

    def _pick_center(self):
        source = self._picked_source()
        if source is not None and source[0] == 'point':
            return source[1]
        manager = self.manager
        _, local = manager.get_snapped_pos(manager._screen_to_sketch_plane())
        return tuple(map(float, local))

    def apply(self):
        if not self.repicking_reference and (grip := self.manipulators.hit()) is not None:
            return self.manipulators.begin(grip)
        if (self.canvas_suppression is not None and self.canvas_suppression.shown()
                and not self.repicking_reference and self.reference is not None):
            cursor = self.manager.plotter.iren.get_event_position()
            address = self.copy_badges.hit(cursor)
            return address is not None and self.canvas_suppression.toggle(address)
        if not self.selecting_axis:
            return super().apply()
        if self.edit_id is not None and not self.repicking_reference:
            return False
        try:
            reference = self._pick_direction() if self.kind == 'rectangular' else self._pick_center()
            if reference is None:
                return False
            if self._picking == 'secondary':
                self._validate_direction_pair(self.reference, reference)
                self._edited_second = self.second_reference = reference
            else:
                if self.kind == 'rectangular':
                    self._validate_direction_pair(reference, self.second_reference)
                self.reference = self._edited_reference = reference
        except (ValueError, RuntimeError) as exc:
            self.manager.status_callback(str(exc))
            return False
        self._picking = None
        self.refresh_preview()
        return True

    def hover(self):
        if self.manipulators.hover():
            return
        if not self.selecting_axis:
            super().hover()
        elif self.edit_id is None or self.repicking_reference:
            if self.kind == 'rectangular':
                self.refresh_preview(self._pick_direction())
            elif self.repicking_reference:
                source = self._picked_source()
                hovered = source[1] if source is not None and source[0] == 'point' else None
                self.refresh_preview(hovered)

    def release(self):
        return self.manipulators.release()

    def refresh_preview(self, hovered_reference=None):
        values = self.settings()
        if self._picking == 'secondary':
            reference, second = self.reference, hovered_reference or self.second_reference
        else:
            reference, second = hovered_reference or self.reference, self.second_reference
        if not self.selecting_axis:
            self._show()
            return
        excluded = self.suppressed()
        show_toggles = (self.canvas_suppression is not None and self.canvas_suppression.shown()
                        and not self.repicking_reference and self.reference is not None)
        if show_toggles:
            reference, second = self.reference, self.second_reference
        key = tuple(self.selected), reference, second, values, excluded, self._picking, show_toggles
        if key == self.preview_key:
            return
        self.clear_preview()
        self.preview_key = key
        manager = self.manager
        edges = [self.edges[name] for kind, name in self.selected if kind == 'curve']
        points = [self.points[name] for kind, name in self.selected if kind == 'point']
        for edge, _ in edges:
            self.preview.append(manager.draw_sketch_edge(edge, '#c58524', 4, pickable=False))
        self._draw_points(points, '#c58524')
        message = ('Click a straight sketch segment for the direction.' if self.kind == 'rectangular'
                   else 'Click a point or a location on the sketch plane for the center.')
        if reference is not None:
            try:
                second_edge = None
                if self.kind == 'rectangular':
                    geometry = self.edges[reference][0]
                    if second is not None:
                        second_edge = self.edges[second][0]
                        self.preview.append(manager.draw_sketch_edge(second_edge, '#8a6ac1', 4, pickable=False))
                    if reference != SKETCH_X_DIRECTION:
                        self.preview.append(manager.draw_sketch_edge(geometry, '#4499c4', 4, pickable=False))
                else:
                    geometry = (self.points[reference] if isinstance(reference, str)
                                else self.plane.from_local_coords((*reference, 0)))
                    self._draw_points([geometry], '#4499c4')
                anchor = edges[0][0].position_at(.5) if edges else points[0]
                slots = {}
                if show_toggles:
                    anchors = sketch_pattern_instance_anchors(self.plane, self.kind, geometry, values, anchor,
                                                              second_reference=second_edge)
                    hidden = set(excluded)
                    for address, world in anchors:
                        slot_key = tuple(np.round(world, 7))
                        slot = slots.get(slot_key, 0)
                        slots[slot_key] = slot + 1
                        self.copy_badges.add(address, world,
                                             'pattern_excluded' if address in hidden else 'pattern_included',
                                             slot, False)
                if reference == self.reference and second == self.second_reference and not self.repicking_reference:
                    self.manipulators.rebuild(self.plane, self.kind, geometry, second_edge, values, anchor, slots)
                result = build_sketch_pattern(self.plane, 'preview', self.kind, edges, points, geometry, values,
                                              suppressed=excluded, second_reference=second_edge)
                for _, edge in result.edges:
                    self.preview.append(manager.draw_sketch_edge(edge, '#199987', 4, pickable=False))
                self._draw_points((point for _, point in result.points), '#199987')
                if self.repicking_reference:
                    if self.kind == 'rectangular':
                        axis = 'second' if self._picking == 'secondary' else 'first'
                        message = f'Click a straight sketch segment for the {axis} direction.'
                    else:
                        message = 'Click a new sketch point or location for the center.'
                else:
                    message = ('Click to select this direction.' if reference != self.reference
                               else 'Press Enter or click Apply Pattern.')
                if not result.edges and not result.points:
                    message = 'All pattern instances coincide with the source.'
            except (ValueError, RuntimeError) as exc:
                message = str(exc)
        manager.status_callback(message)
        manager.plotter.render()

    def _confirm_edit(self):
        manager = self.manager
        graph = manager.history_edit_graph
        try:
            if self.repicking_reference:
                label = ('second direction' if self._picking == 'secondary'
                         else 'first direction' if self.kind == 'rectangular' else 'center')
                raise ValueError(f'Choose the new {label} before applying the pattern.')
            if self.kind == 'circular':
                candidate = edit_circular_pattern(graph, manager.history_edit_id, self.edit_id,
                                                  self.authored(), self.suppressed(), center=self._edited_reference)
            else:
                candidate = edit_rectangular_pattern(graph, manager.history_edit_id, self.edit_id,
                                                     self.authored(), self.suppressed(),
                                                     direction=self._edited_reference,
                                                     second_direction=self._edited_second)
        except (ValueError, RuntimeError) as exc:
            manager.status_callback(str(exc))
            return False
        if candidate is graph:
            manager.status_callback('Pattern settings are unchanged.')
            return True
        self.close()
        manager.record_sketch_constraint_change(candidate)
        manager.history_edit_graph = candidate
        manager.render_history_sketch()
        manager.status_callback('Pattern updated.')
        return True

    def confirm(self):
        if self.manipulators.drag is not None:
            return False
        if self.edit_id is not None:
            return self._confirm_edit()
        if not self.selecting_axis:
            return self.use_sketch_axes() if self.kind == 'rectangular' else self.choose_reference()
        manager = self.manager
        if self.reference is None or self.repicking_reference:
            self.refresh_preview()
            return False
        graph = manager.history_edit_graph
        features = graph.features
        feature = next(item for item in features if item.id == manager.history_edit_id)
        identifier = uuid4().hex
        entry = {'id': identifier, 'kind': self.kind,
                 'curves': [name for kind, name in self.selected if kind == 'curve'],
                 'points': [name for kind, name in self.selected if kind == 'point']}
        if self.kind == 'rectangular':
            entry['direction'] = self.reference
            if self.second_reference is not None:
                entry['direction_y'] = self.second_reference
            fields = ('count_x', 'count_y', 'spacing_x', 'spacing_y')
        else:
            entry['center'] = list(self.reference) if isinstance(self.reference, tuple) else self.reference
            fields = ('count', 'angle')
        values = self.settings()
        entry.update(zip(fields, self.authored()))
        if self.kind == 'rectangular':
            entry.update({key: value for key, default, value in
                          zip(RECTANGULAR_OPTIONS, RECTANGULAR_DEFAULTS, values[4:]) if value != default})
        elif len(values) == 3 and values[2]:
            entry['symmetric'] = True
        if excluded := self.suppressed():
            entry['suppressed_instances'] = list(excluded)
        feature.parameters.setdefault('patterns', []).append(entry)
        try:
            candidate = FeatureGraph(features, graph.parameters, previous=graph)
        except ValueError as exc:
            manager.status_callback(str(exc))
            return False
        if (candidate.blocked.keys() - graph.blocked.keys()
                or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                       for key, issues in candidate.link_issues.items())):
            manager.status_callback('Pattern would leave a dependent feature or projected link unresolved.')
            return False
        sketch = candidate.results[feature.id]
        if not any(name.startswith(f'pattern:{identifier}:') for name, _ in (*sketch.pattern_edges, *sketch.pattern_points)):
            manager.status_callback('All pattern instances coincide with the source.')
            return False
        self.clear_preview()
        self.selected.clear()
        self.reference = self.second_reference = None
        self._picking = None
        self.selecting_axis = False
        manager.history_selection = None
        manager.record_sketch_constraint_change(candidate)
        manager.history_edit_graph = candidate
        manager.render_history_sketch()
        self._load_sources()
        manager.status_callback('Pattern applied. ' + self.prompt)
        return True
