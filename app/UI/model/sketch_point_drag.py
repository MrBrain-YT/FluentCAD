"""Transient geometry and screen-space snapping for a planar point drag."""
from copy import copy

import numpy as np
import pyvista as pv

from UI.model.parametric_sketch import circle_radius_name
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_fit_geometry import local_fit_curve
from UI.model.sketch_point_curve import curve_drag_projector


def _frame_points(tool, points):
    poles = np.asarray(points, dtype=float)
    if tool.type == 'periodic_nurbs' or getattr(tool, 'fit_closed', False):
        poles = np.vstack((poles, poles[0]))
    steps = np.arange(8)[:, None] / 8.
    return (poles[:-1, None] + np.diff(poles, axis=0)[:, None] * steps).reshape(-1, 3)


def spline_frame_mesh(tool):
    points = _frame_points(tool, tool.points)
    # Construct only pairs of line vertices. PolyData(points) alone also
    # renders a point cell at each end of every dash.
    lines = np.arange(len(points)).reshape(-1, 2)
    return pv.PolyData(points, lines=np.column_stack((np.full(len(lines), 2), lines)).ravel())


def unused_spline_nodes(entities, empty):
    """Keep independent points and nodes shared with surviving geometry."""
    if not empty:
        return set()
    unused = {name for i in empty for name in entities[i]['points'] if isinstance(name, str)}
    for i, entity in enumerate(entities):
        if i not in empty:
            refs = entity.get('points', (entity.get('center'),))
            unused.difference_update(name for name in refs if isinstance(name, str))
    return unused


def _snap_nodes(manager, sketch, name):
    state = sketch.constraint_status
    exclude = name[2] if isinstance(name, tuple) else name
    for key, actor in manager.history_point_actors.items():
        if isinstance(key, str) and key != exclude and actor.GetVisibility():
            yield manager.get_global_pos_in_sketch(state.points[key])
    for actor in (*manager.history_reference_points, *manager.history_mirror_point_actors):
        if actor.GetVisibility():
            world = np.asarray(actor.GetCenter())
            if abs(np.dot(world - manager.active_center, manager.active_normal)) <= 1e-6:
                yield world
    for actor, (index, token, edge, _) in manager.history_segment_actors.items():
        if (index < 0 and actor.GetVisibility() and token not in sketch.reference_section_curves
                and token not in sketch.off_plane_edge_names and not edge.is_closed):
            yield from (np.asarray(tuple(edge.position_at(t))) for t in (0., 1.))


def _nearest_node(plotter, nodes, cursor):
    ratio = getattr(plotter, 'devicePixelRatioF', lambda: 1.)()
    best = (10. * max(1., ratio)) ** 2
    nearest = None
    renderer = plotter.renderer
    for world in nodes:
        renderer.SetWorldPoint(*world, 1.)
        renderer.WorldToDisplay()
        x, y, depth = renderer.GetDisplayPoint()
        distance = (x - cursor[0]) ** 2 + (y - cursor[1]) ** 2
        if 0 <= depth <= 1 and distance <= best:
            nearest, best = world, distance
    return nearest


class SketchPointDrag:
    """Keep the original graph and actor inputs intact until release."""

    def __init__(self, manager, name):
        self.manager, self.name = manager, name
        self.graph, self.sketch_id = manager.history_edit_graph, manager.history_edit_id
        self.sketch = self.graph.results[self.sketch_id]
        state = self.sketch.constraint_status
        self.projector = None
        if isinstance(name, tuple):
            self.original = state.points[name[2]] + [state.radii[circle_radius_name(name[1])], 0.]
        else:
            self.original = state.points[name]
            self.projector = curve_drag_projector(self.graph, self.sketch_id, name)
        self.nodes = None
        self.frames = {i: actor for i, actor in manager.history_spline_frames.items()
                       if name in self.sketch.entities[i]['points']}
        self.segments = {(i, token): actor for actor, (i, token, _, _) in manager.history_segment_actors.items()
                         if i in self.frames}
        self.original_meshes = {}
        self.hint = getattr(manager, 'sketch_snap_hint_callback', None)

    def current(self):
        return (self.manager.history_edit_graph is self.graph and self.manager.history_edit_id == self.sketch_id
                and self.graph.results.get(self.sketch_id) is self.sketch)

    def position(self, cursor, *, preview=False):
        manager = self.manager
        local = manager.get_local_pos_in_sketch(manager._screen_to_sketch_plane())
        node = None
        if manager.snap_to_points and not manager.control_modifier_active():
            if self.nodes is None:
                self.nodes = tuple(_snap_nodes(manager, self.sketch, self.name))
            if self.nodes:
                node = _nearest_node(manager.plotter, self.nodes, cursor)
        if node is not None:
            target = manager.get_local_pos_in_sketch(node)
            if self.projector is None or np.linalg.norm(self.projector(target) - target) <= 1e-7:
                local = target
            else:
                node = None
        if preview and self.hint is not None:
            self.hint(node, 'coincident' if node is not None else None)
        return self.projector(local) if self.projector is not None and node is None else local

    def _update_fit_span(self, actor, points):
        if actor not in self.original_meshes:
            self.original_meshes[actor] = actor.mapper.dataset
            actor.mapper.dataset = pv.lines_from_points(points)
        else:
            actor.mapper.dataset.points = points

    def _update_spline(self, index, frame, world):
        manager = self.manager
        entity, tool = self.sketch.entities[index], self.sketch.tools[index]
        points = np.array(tool.points, dtype=float, copy=True)
        for i, ref in enumerate(entity['points']):
            if ref == self.name:
                points[i] = world
        if (tool.type == 'fit_spline' and not getattr(tool, 'curve_spans', None)
                and not getattr(tool, 'corner_limits', None)):
            # Evaluate all authored spans together, including edited handles.
            basis = np.column_stack((manager.u_axis, manager.v_axis))
            curve = local_fit_curve((points - manager.active_center) @ basis, entity)
            knots = np.arange(len(points)) if tool.fit_parameters is None else np.asarray(tool.fit_parameters)
            if tool.fit_closed:
                knots = np.append(knots, curve.x[-1])
            samples = np.linspace(knots[:-1], knots[1:], 49, axis=1)
            spans = manager.active_center + curve(samples) @ basis.T
            for token, span in enumerate(spans):
                self._update_fit_span(self.segments[index, token], span)
        else:
            # Preserve the native weights, knot intervals and any edited ranges.
            transient = copy(tool)
            transient.points = points
            for token, edge in indexed_sketch_edges(transient, manager.active_normal):
                actor = self.segments[index, token]
                self.original_meshes.setdefault(actor, actor.mapper.dataset)
                actor.mapper.dataset = manager.sketch_edge_mesh(edge)
        frame.mapper.dataset.points = _frame_points(tool, points)

    def preview(self):
        manager = self.manager
        cursor = manager.plotter.iren.get_event_position()
        local = self.position(cursor, preview=True)
        world = manager.get_global_pos_in_sketch(local)
        for index, frame in self.frames.items():
            self._update_spline(index, frame, world)
        delta = world - manager.get_global_pos_in_sketch(self.original)
        manager.history_point_actors[self.name].SetPosition(*delta)

    def restore(self):
        for actor, original in self.original_meshes.items():
            actor.mapper.dataset = original
        self.original_meshes.clear()
        for i, frame in self.frames.items():
            tool = self.sketch.tools[i]
            frame.mapper.dataset.points = _frame_points(tool, tool.points)
        if (actor := self.manager.history_point_actors.get(self.name)) is not None:
            actor.SetPosition(0, 0, 0)
        if self.hint is not None:
            self.hint(None, None)
