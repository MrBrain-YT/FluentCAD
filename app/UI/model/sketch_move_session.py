"""Select native sketch objects and preview a validated Move / Copy."""
import numpy as np
import pyvista as pv

from UI.model.profiles import sketch_edges
from UI.model.sketch_drag import sketch_transform
from UI.model.sketch_move import sketch_selection, transform_sketch_selection
from UI.model.sketch_move_grips import SketchMoveGrips


class SketchMoveSession:
    command = 'sketch_move'
    prompt = 'Move / Copy: select curves and points by clicking or dragging a box, then enter the displacement and angle.'
    def __init__(self, manager, settings, *, controls=None):
        self.manager = manager
        self.settings = settings
        self.selected = []
        self.preview = []
        self.preview_key = None
        self.candidate = None
        self.controls = controls
        self.manipulators = SketchMoveGrips(manager, controls)
        self.fixed_pivot = None
        self._selection_pivot = None
        self._pivot_key = None
        self.choosing_pivot = False
        self.point_pick = None
        self._from_point = None
        self._point_overlay = []

    @property
    def selecting_sources(self):
        return self.point_pick is None and not self.choosing_pivot and self.manipulators.drag is None

    def _center(self, graph, feature_id):
        sketch = graph.results[feature_id]
        key = graph, tuple(self.selected)
        if key == self._pivot_key:
            return self._selection_pivot
        params = next(feature.parameters for feature in graph.features if feature.id == feature_id)
        indices, names = sketch_selection(params, self.selected)
        points = [sketch.constraint_status.points[name] for name in names]
        bounds = [sketch.plane.to_local_coords(edge).bounding_box()
                  for index in indices for edge in sketch_edges([sketch.tools[index]], tuple(sketch.plane.z_dir))]
        minima = [tuple(bound.min)[:2] for bound in bounds] + points
        maxima = [tuple(bound.max)[:2] for bound in bounds] + points
        if not minima:
            raise ValueError('Select a curve or point before setting the pivot.')
        self._pivot_key = key
        self._selection_pivot = tuple((np.min(minima, axis=0) + np.max(maxima, axis=0)) / 2)
        return self._selection_pivot

    def pivot(self, graph, feature_id):
        if self.controls is None:
            return None
        return self.fixed_pivot if self.fixed_pivot is not None else self._center(graph, feature_id)

    def _set_pivot(self, point):
        if self.controls is None or not self.selected or self.manipulators.drag is not None:
            return False
        manager = self.manager
        graph, feature_id = manager.history_edit_graph, manager.history_edit_id
        new = self._center(graph, feature_id) if point is None else tuple(point)
        old = self.pivot(graph, feature_id)
        translation, angle, _ = self.settings()
        if angle % 360 and old != new:
            if not self.controls.can_drag('free'):
                manager.status_callback('Edit the translation expressions before changing the rotated pivot.')
                return False
            # Re-anchor the same rigid transform, not the geometry itself.
            difference = np.asarray(old) - np.asarray(new)
            compensation = difference - sketch_transform((0., 0.), angle)(difference)
            adjusted = np.asarray(translation) + compensation
            if not np.isfinite(adjusted).all() or any(abs(v) > 1_000_000. for v in adjusted):
                manager.status_callback('This pivot would move the translation outside the allowed range.')
                return False
            self.controls.set_drag_value('free', adjusted, refresh=False, exact=True)
        self.fixed_pivot = None if point is None else new
        self.choosing_pivot = False
        self.refresh_preview()
        return True

    def choose_pivot(self):
        if not self.selected or self.manipulators.drag is not None:
            return False
        self.point_pick = self._from_point = None
        self.choosing_pivot = True
        self.refresh_preview()
        return True

    def use_selection_center(self):
        return self._set_pivot(None)

    def use_sketch_origin(self):
        return self._set_pivot((0., 0.))

    def clear_reference_pick(self):
        self.choosing_pivot = False
        self.point_pick = self._from_point = None
        self.refresh_preview()

    def choose_move_points(self):
        if self.controls is None or not self.selected:
            self.manager.status_callback('Select the curves or points to move first.')
            return False
        if not self.controls.can_drag('free'):
            self.manager.status_callback('Edit the translation expressions before setting a point-to-point move.')
            return False
        self.choosing_pivot = False
        self.point_pick = 'source'
        self._from_point = None
        self.refresh_preview()
        return True

    def _point_translation(self, destination):
        manager = self.manager
        graph, feature_id = manager.history_edit_graph, manager.history_edit_id
        angle = self.settings()[1]
        rotation = sketch_transform((0., 0.), angle, pivot=self.pivot(graph, feature_id))
        return np.asarray(destination) - rotation(self._from_point)

    def _apply_point_pick(self):
        point = self._pointer_location()
        if self.point_pick == 'source':
            self._from_point = point
            self.point_pick = 'destination'
        else:
            translation = self._point_translation(point)
            if (not self.controls.can_drag('free') or not np.isfinite(translation).all()
                    or max(map(abs, translation)) > 1_000_000.):
                raise ValueError('The destination does not give a valid literal translation.')
            self.controls.set_drag_value('free', translation, refresh=False, exact=True)
            self.point_pick = self._from_point = None
        self.refresh_preview()
        return True

    def grip_at(self, cursor=None):
        return (self.point_pick is None and not self.choosing_pivot
                and self.manipulators.hit(cursor) is not None)

    def _pointer_location(self):
        manager = self.manager
        name = manager._history_handle_at_cursor(named_only=True)
        if name is not None:
            result = manager.history_edit_graph.results[manager.history_edit_id]
            return tuple(result.constraint_status.points[name])
        _, local = manager.get_snapped_pos(manager._screen_to_sketch_plane())
        return tuple(local)

    def _clear_point_overlay(self):
        for actor in self._point_overlay:
            self.manager.plotter.remove_actor(actor, render=False)
        self._point_overlay.clear()

    def _preview_point_pick(self):
        self._clear_point_overlay()
        manager = self.manager
        try:
            world = manager.get_global_pos_in_sketch(self._pointer_location())
        except (ValueError, RuntimeError):
            return
        points = [world]
        if self._from_point is not None:
            start = manager.get_global_pos_in_sketch(self._from_point)
            points.append(start)
            if np.linalg.norm(world - start) > 1e-8:
                self._point_overlay.append(manager.plotter.add_mesh(pv.Line(start, world), color='#428ab7',
                                                line_width=2, pickable=False, reset_camera=False, render=False))
        self._point_overlay.append(manager.plotter.add_points(np.asarray(points), color='#4c9bd0', point_size=12,
                                               pickable=False, reset_camera=False, render=False))
        manager.plotter.render()

    def clear_preview(self, *, render=True):
        had_preview = bool(self.preview or self.manipulators.badges.labels or self._point_overlay)
        self._clear_point_overlay()
        self.manipulators.clear()
        for actor in self.preview:
            self.manager.plotter.remove_actor(actor, render=False)
        if had_preview and render:
            self.manager.plotter.render()
        self.preview.clear()
        self.preview_key = None
        self.candidate = None

    def close(self):
        self.clear_preview()

    def select_scene_sources(self, targets, extend=False):
        current = self.selected if extend else ()
        self.selected = list(dict.fromkeys([*current, *targets]))
        self.refresh_preview()

    def scene_sources(self):
        return self.selected.copy()

    def _pick(self):
        return self.manager._pick_history_selection(named_only=True)

    def refresh_preview(self, hovered=None):
        manager = self.manager
        graph, feature_id = manager.history_edit_graph, manager.history_edit_id
        settings = self.settings()
        key = tuple(self.selected), hovered, settings, self.fixed_pivot, self.choosing_pivot, self.point_pick, self._from_point
        if key == self.preview_key:
            return
        self.clear_preview(render=False)
        self.preview_key = key
        sketch = graph.results[feature_id]
        message = self.prompt
        selected = self.selected + ([hovered] if hovered is not None and hovered not in self.selected else [])
        for kind, ref in selected:
            if kind == 'entity':
                self._draw_edges(sketch_edges([sketch.tools[ref]], manager.active_normal), '#c58524', 4)
            else:
                self._draw_points(sketch, [ref], '#c58524')
        if self.selected and self.controls is not None:
            try:
                pivot = self.pivot(graph, feature_id)
                if not self.choosing_pivot and self.point_pick is None:
                    self.manipulators.rebuild(sketch.plane, pivot, settings[0], settings[1])
            except (ValueError, RuntimeError) as exc:
                message = str(exc)
        if self.selected and self.can_preview(settings):
            try:
                self.candidate, copy = self.transform(graph, feature_id, settings)
                result = self.candidate.results[feature_id]
                if copy:
                    tools = result.tools[len(sketch.tools):]
                    points = set(result.constraint_status.points) - set(sketch.constraint_status.points)
                    edges = sketch_edges(tools, manager.active_normal)
                    edges.extend(edge for _, edge in result.corner_edges[len(sketch.corner_edges):])
                else:
                    points = [name for name, point in result.constraint_status.points.items()
                              if np.linalg.norm(point - sketch.constraint_status.points[name]) > 1e-7]
                    edges = sketch_edges(result.tools, manager.active_normal)
                    edges.extend(edge for _, edge in (*result.corner_edges, *result.offset_edges,
                                                       *result.mirror_edges, *result.pattern_edges))
                self._draw_edges(edges, '#199987', 4)
                self._draw_points(result, points, '#199987')
                message = 'Press Enter or click Apply Transform.'
            except (ValueError, RuntimeError) as exc:
                self.candidate = None
                message = str(exc)
        if self.choosing_pivot:
            message = 'Click a named point or any position on the sketch plane to set the pivot.'
        elif self.point_pick == 'source':
            message = 'Select the original reference point for the move.'
        elif self.point_pick == 'destination':
            message = 'Select where the reference point should end up.'
        manager.status_callback(message)
        manager.plotter.render()

    def can_preview(self, settings):
        displacement, angle, _ = settings
        return any(displacement) or angle % 360

    def transform(self, graph, feature_id, settings):
        return transform_sketch_selection(graph, feature_id, self.selected, *settings,
                                          pivot=self.pivot(graph, feature_id)), settings[2]

    def _draw_edges(self, edges, color, width):
        for edge in edges:
            self.preview.append(self.manager.draw_sketch_edge(edge, color, width, pickable=False))

    def _draw_points(self, sketch, names, color):
        points = [self.manager.get_global_pos_in_sketch(sketch.constraint_status.points[name]) for name in names]
        if points:
            self.preview.append(self.manager.plotter.add_points(
                np.asarray(points), color=color, point_size=14, pickable=False, reset_camera=False, render=False))

    def hover_manipulators(self):
        if self.choosing_pivot or self.point_pick is not None:
            self._preview_point_pick()
            return True
        return self.manipulators.hover()

    def release(self):
        return self.manipulators.release()

    def hover(self):
        self.refresh_preview(None if self.selected else self._pick())

    def apply(self):
        if self.choosing_pivot or self.point_pick is not None:
            try:
                return (self._set_pivot(self._pointer_location()) if self.choosing_pivot else self._apply_point_pick())
            except (ValueError, RuntimeError) as exc:
                self.manager.status_callback(str(exc))
                return False
        if (key := self.manipulators.hit()) is not None:
            return self.manipulators.begin(key)
        picked = self._pick()
        if picked is None:
            return False
        if picked in self.selected:
            self.selected.remove(picked)
        else:
            self.selected.append(picked)
        self.refresh_preview()
        return True

    def confirm(self):
        if self.choosing_pivot or self.point_pick is not None or self.manipulators.drag is not None:
            return False
        self.refresh_preview()
        if self.candidate is None:
            return False
        self.manager.record_sketch_constraint_change(self.candidate)
        self.manager.history_edit_graph = self.candidate
        self.clear_preview()
        self.selected.clear()
        self.fixed_pivot = None
        self._pivot_key = None
        self._selection_pivot = None
        self.manager.history_selection = None
        self.manager.render_history_sketch()
        self.manager.status_callback('Transform applied. ' + self.prompt)
        return True
