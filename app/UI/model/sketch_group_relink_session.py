"""Viewport staging for several repairs, with one explicit graph commit."""
from dataclasses import dataclass

import numpy as np

from UI.model.project_to_surface import live_spherical_section_source
from UI.model.sketch_link_session import SketchLinkSession
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.sketch_links import restore_sketch_geometry
from UI.model.sketch_lost_projections import (
    MAX_RELINK_BATCH, check_lost_relink_pick, lost_projections, relink_lost_projections,
)


@dataclass(frozen=True)
class StagedRepair:
    source_id: str
    replacement: dict
    geometry: object
    target_id: str | None = None


class SketchGroupRelinkSession:
    command = 'group_relink'

    def __init__(self, manager, identifiers, translate=str):
        self.manager, self.translate = manager, translate
        self.graph, self.sketch_id = manager.history_edit_graph, manager.history_edit_id
        self.sketch = self.graph.results[self.sketch_id]
        self.original = self.graph.to_data()
        self.occurrence = manager.active_component_occurrence
        ordered = tuple(identifiers)
        available = {item.identifier: item for item in lost_projections(self.graph, self.sketch_id)}
        if (not 2 <= len(ordered) <= MAX_RELINK_BATCH or len(set(ordered)) != len(ordered)
                or any(name not in available for name in ordered)):
            raise ValueError('Choose between 2 and 12 different lost projections.')
        self.rows = tuple(available[name] for name in ordered)
        if not all(row.can_group_relink for row in self.rows):
            raise ValueError('Group relink needs supported sketch geometry, surface projections, or intersection groups.')
        self.original_links = {item['id']: item for item in next(
            step.parameters['links'] for step in self.graph.features if step.id == self.sketch_id)
            if item['id'] in ordered}
        self.plans = {row.identifier: GroupSurfaceRepairPlan(self.original_links[row.identifier])
                      for row in self.rows if row.surface_projection}
        self.sources, self.targets = self._catalog()
        self.fallbacks = {identifier: restore_sketch_geometry(item['fallback'], self.sketch.plane, identifier)
                          for identifier, item in self.original_links.items()}
        self.pending = {}
        self.actor_groups = {}
        self.previous = []
        self.review_actors = []
        self.review_id = None
        self.compare_previous = False
        self.picker = None
        self.identifier = None
        self.closed = False
        self.committed = False
        self.notice = ''
        self.on_change = None

    def _catalog(self):
        sources, targets = {}, {}
        timeline = {}

        def options(kind):
            if kind not in timeline:
                timeline[kind] = tuple(self.manager.sketch_link_sources(kind))
            return timeline[kind]

        for row in self.rows:
            identifier = row.identifier
            if plan := self.plans.get(identifier):
                source_list = tuple(step for step in options(plan.source_kind)
                                    if plan.allowed(self.graph, step, target=False))
                target_list = tuple(step for step in options(plan.target_kind)
                                    if plan.allowed(self.graph, step, target=True))
                if live_spherical_section_source(self.graph, plan.archived) is not None:
                    source_list = tuple(step for step in source_list if step.id == plan.archived['source_id'])
                source_list = tuple(step for step in source_list if any(
                    plan.allows_pair(self.graph, step.id, item.id) for item in target_list))
                if not source_list:
                    raise ValueError('No pair of earlier features matches the saved projection supports.')
                targets[identifier] = target_list
            else:
                source_list = options(row.kind)
                if not source_list:
                    raise ValueError('Every projection needs a compatible earlier source in the Timeline.')
            sources[identifier] = source_list
        return sources, targets

    def targets_for(self, identifier, source_id):
        plan = self.plans.get(identifier)
        return tuple(step for step in self.targets.get(identifier, ())
                     if source_id is not None and plan.allows_pair(self.graph, source_id, step.id))

    @property
    def ready(self):
        return not self.closed and not self.committed and len(self.pending) == len(self.rows)

    def current(self):
        manager = self.manager
        return (not self.closed and not self.committed and manager.sketch_editing
                and manager.history_edit_id == self.sketch_id and manager.history_edit_graph is self.graph
                and manager.active_component_occurrence == self.occurrence
                and self.graph.results.get(self.sketch_id) is self.sketch)

    def _status(self, message, **values):
        self.notice = self.translate(message).format(**values) if values else self.translate(message)
        self.manager.status_callback(self.notice)
        if self.on_change is not None:
            self.on_change()

    def _remove(self, actors):
        for actor in actors:
            self.manager.plotter.remove_actor(actor, render=False)
        actors.clear()

    def _outline(self, geometry, color):
        manager = self.manager
        actors = [manager.draw_sketch_edge(edge, color, 4, pickable=False) for _, edge in geometry.edges]
        if geometry.points:
            actors.append(manager.plotter.add_points(np.asarray([tuple(point) for point in geometry.points]),
                          color=color, point_size=10, pickable=False, render_points_as_spheres=True, render=False))
        return actors

    def _stop_pick(self):
        if self.picker is not None:
            self.picker.close()
            self.picker = None
        self.identifier = None
        self._remove(self.previous)

    def review(self, identifier, compare_previous):
        if not self.current():
            return
        if identifier not in self.fallbacks:
            identifier = None
        if (self.review_id, self.compare_previous) == (identifier, bool(compare_previous)):
            return
        self.review_id, self.compare_previous = identifier, bool(compare_previous)
        self._paint_review()

    def _paint_review(self, *, render=True):
        self._remove(self.review_actors)
        focus = self.identifier if self.picker is not None else self.review_id
        for key, actors in self.actor_groups.items():
            for actor in actors:
                props = actor.GetProperty()
                props.SetOpacity(1. if focus is None or focus == key else .28)
                props.SetLineWidth(5. if focus == key else 3.)
        if self.compare_previous and self.picker is None and focus in self.pending:
            self.review_actors = self._outline(self.fallbacks[focus], '#d9914c')
            for actor in self.review_actors:
                actor.GetProperty().SetOpacity(.66)
        if render:
            self.manager.plotter.render()

    def pick(self, identifier, source_id, target_id=None):
        if not self.current():
            self._status('The sketch changed. Reopen Group Relink.')
            return False
        row = next((item for item in self.rows if item.identifier == identifier), None)
        if row is None or not any(item.id == source_id for item in self.sources[identifier]):
            self._status('Choose a compatible earlier source for this projection.')
            return False
        plan = self.plans.get(identifier)
        if plan is not None and not any(item.id == target_id for item in self.targets_for(identifier, source_id)):
            self._status('Choose a compatible second feature from before the sketch.')
            return False
        self._stop_pick()
        try:
            if plan is not None:
                settings = plan.settings
                self.picker = SketchSurfaceProjectionSession(
                    self.manager, source_id, target_id, lambda: settings,
                    repair_id=identifier, translate=self.translate, repair_face_kinds=plan.face_kinds,
                    sketch_pair=plan.sketch_pair, face_pair=plan.face_pair)
            else:
                self.picker = SketchLinkSession(self.manager, 'project', row.kind, source_id,
                    replace_id=identifier, repair_lost=True,
                    preview_notice=self.translate('Click to stage this replacement without changing the sketch.'))
            self.identifier = identifier
            self.previous = self._outline(self.fallbacks[identifier], '#d9914c')
        except (ValueError, RuntimeError) as exc:
            self._stop_pick()
            self._status(str(exc))
            return False
        self._paint_review()
        hint = ('Original spherical section face retained. Pick the replacement second face.'
                if plan and self.picker.locked_section_source is not None
                else 'Choose the two replacement faces. Orange is the last saved section.' if plan and plan.face_pair
                else 'Choose one replacement curve in each sketch. Orange is the last saved section.' if plan and plan.sketch_pair
                else 'Choose the replacement curve, then a face. Orange is the last saved shape.' if plan
                else 'Click replacement geometry. Orange is the last saved shape.')
        self._status(hint)
        return True

    def clear_preview(self):
        if self.picker is not None:
            self.picker.clear_preview()

    def hover(self):
        if not self.current():
            self.clear_preview()
        elif self.picker is not None:
            self.picker.hover()

    refresh_preview = hover

    def cancel_pick(self):
        if self.picker is None:
            return False
        self._stop_pick()
        self._paint_review()
        self._status('Current picking cancelled. Previously staged replacements remain.')
        return True

    def remove_pick(self, identifier):
        if not self.current() or identifier not in self.pending:
            return False
        if identifier == self.identifier:
            self._stop_pick()
        del self.pending[identifier]
        self._remove(self.actor_groups.pop(identifier))
        self._paint_review()
        self._status('Replacement cleared. No source links have changed.')
        return True

    def apply(self):
        if not self.current() or self.picker is None:
            return False
        picker = self.picker
        target_id = None
        if isinstance(picker, SketchSurfaceProjectionSession):
            picker.apply()
            if picker.face is None:
                return False
            links, candidates = picker.preview_links, picker.preview_geometry
            target_id = picker.target_id
        else:
            picker.hover()
            links, candidates = picker.links, picker.projected_geometry
        if len(links) != 1 or len(candidates) != 1:
            return False
        key, source_id = self.identifier, picker.source_id
        replacement, = links
        geometry, = candidates
        try:
            check_lost_relink_pick(self.graph, self.sketch_id, key, replacement, geometry)
        except (ValueError, RuntimeError) as exc:
            self._status(str(exc))
            return False
        self._stop_pick()
        self._remove(self.actor_groups.pop(key, []))
        self.pending[key] = StagedRepair(source_id, replacement, geometry, target_id)
        self.actor_groups[key] = self._outline(geometry, '#48bcb4')
        self._paint_review()
        if self.ready:
            self._status('Review the turquoise replacements, then apply them together.')
        else:
            self._status('{ready} of {count} replacements ready. Choose another lost projection.',
                         ready=len(self.pending), count=len(self.rows))
        # Clicking only stages geometry, never records a history operation.
        return False

    def confirm(self):
        if not self.current() or self.graph.to_data() != self.original:
            self._status('The sketch changed. Reopen Group Relink.')
            return False
        if not self.ready or self.picker is not None:
            self._status('Choose and review a replacement for every projection before applying.')
            return False
        try:
            picks = [(row.identifier, self.pending[row.identifier].replacement, self.pending[row.identifier].geometry)
                     for row in self.rows]
            candidate = relink_lost_projections(self.graph, self.sketch_id, picks)
        except (ValueError, RuntimeError) as exc:
            self._status(str(exc))
            return False
        manager = self.manager
        self.committed = True
        self._clear_actors()
        manager.record_sketch_constraint_change(candidate)
        manager.history_edit_graph = candidate
        manager.history_selection = None
        manager.render_history_sketch()
        return True

    def _clear_actors(self):
        self._stop_pick()
        self._remove(self.review_actors)
        for actors in self.actor_groups.values():
            self._remove(actors)
        self.actor_groups.clear()
        self.manager.plotter.render()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.on_change = None
        self._clear_actors()
        self.pending.clear()
