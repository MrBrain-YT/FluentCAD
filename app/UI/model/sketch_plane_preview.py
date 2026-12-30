"""Small non-pickable viewport overlays for a checked sketch plane transfer."""
import numpy as np
import build123d as cad
import pyvista as pv

from UI.model.sketch_projection_curves import projectable_sketch_curves


STATIONARY_POINT_COLOR = '#f18cdb'


def _sample_limit(records, limit):
    if len(records) <= limit:
        return records
    return (records[index * len(records) // limit] for index in range(limit))


def _wire_preview(curves):
    budget = max(4, min(96, 80_000 // max(1, len(curves))))
    vertices, connectivity = [], []
    for curve in _sample_limit(curves, 16_000):
        count = 2 if curve.geom_type.name == 'LINE' else min(budget, max(24, int(min(curve.length, 100.) * 6)))
        start = len(vertices)
        if count == 2:
            vertices.extend(tuple(curve.position_at(station)) for station in (0., 1.))
        else:
            vertices.extend(tuple(curve.position_at(float(station))) for station in np.linspace(0., 1., count))
        connectivity.extend((count, *range(start, start + count)))
    if not vertices:
        return None
    mesh = pv.PolyData(np.asarray(vertices))
    mesh.lines = np.asarray(connectivity, dtype=np.int64)
    return mesh


def _terminal_placement_geometry(plan):
    parents = {stage.input_id for stage in (*plan.retained_moves, *plan.local_booleans)}
    stage_ids = tuple(dict.fromkeys((*plan.surface_extrusion_ids, *plan.face_extrusion_ids, *plan.rigid_consumer_ids,
                                    *(stage.identifier for stage in (*plan.retained_moves, *plan.local_booleans)))))
    # A generated body superseded by a reviewed placement is not a second output.
    last = tuple(identifier for identifier in stage_ids if identifier not in parents)
    fixed_tube_moves = {stage.identifier: stage.targets for stage in plan.retained_moves
                        if stage.identifier in plan.fixed_pipe_move_ids and stage.identifier in last}
    curves = tuple(edge for identifier in last if identifier not in fixed_tube_moves
                   for edge in plan.graph.results[identifier].edges())
    for identifier, targets in fixed_tube_moves.items():
        names = plan.graph.body_names[identifier]
        bodies = plan.graph.results[identifier].solids()
        curves += tuple(edge for target in targets for edge in bodies[names.index(target)].edges())
    if plan.native_chain_ids:
        curves += tuple(plan.graph.results[plan.native_chain_ids[-1]].edges())
    for identifier, body_index in plan.owned_consumer_bodies:
        curves += tuple(plan.graph.results[identifier].solids()[body_index].edges())
    return _wire_preview(curves)


def sketch_plane_preview_geometry(sketch, *, omit_ids=(), omit_linked_point_indices=()):
    """Sample display wires, while the actual transaction keeps exact CAD geometry."""
    curves = tuple(edge for name, edge in projectable_sketch_curves(sketch) if name not in omit_ids)
    mesh = _wire_preview(curves)
    excluded = frozenset(omit_linked_point_indices)
    linked = tuple(point for i,point in enumerate(sketch.linked_points) if i not in excluded)
    points = [tuple(point) for point in (*linked, *sketch.detached_points, *sketch.inline_spatial_points,
                                       *(point for _, point in (*sketch.mirror_points, *sketch.pattern_points)))]
    state = sketch.constraint_status
    if state is not None:
        points.extend(tuple(sketch.plane.from_local_coords((*point, 0.))) for point in state.points.values())
    return mesh, np.asarray(list(_sample_limit(points, 16_000)), dtype=float).reshape(-1, 3)


def _fixed_link_points(graph, sketch_id, identities):
    """Match the plan's fixed link IDs to complete rendered point records."""
    sketch = graph.results[sketch_id]
    records, offset = {}, 0
    links = graph.feature_step(sketch_id).parameters.get('links', ())
    for link in links:
        count = len(link.get('fallback', {}).get('points', ()))
        if link['id'] in identities:
            if count != 1 or offset >= len(sketch.linked_points) or link['id'] in records:
                raise ValueError('The preview cannot identify every stationary model point.')
            records[link['id']] = offset, tuple(sketch.linked_points[offset])
        offset += count
    if offset != len(sketch.linked_points) or records.keys() != identities:
        raise ValueError('The preview cannot identify every stationary model point.')
    return records


def stationary_redefine_preview_points(graph, sketch_id, plan):
    ids = frozenset(plan.fixed_live_points)
    if not ids:
        return (), (), ()
    if len(ids) != len(plan.fixed_live_points):
        raise ValueError('The preview cannot identify every stationary model point.')
    old = _fixed_link_points(graph,sketch_id,ids)
    new = _fixed_link_points(plan.graph,sketch_id,ids)
    old_slots, new_slots, positions = [], [], []
    for identity in plan.fixed_live_points:
        left, position = old[identity]
        right, rebuilt = new[identity]
        if (len(position) != 3 or len(rebuilt) != 3 or not np.isfinite((*position,*rebuilt)).all()
                or not np.allclose(position,rebuilt,rtol=0.,atol=2.e-7)):
            raise ValueError('The preview cannot verify that the reviewed model points stay fixed.')
        old_slots.append(left)
        new_slots.append(right)
        positions.append(position)
    # Coincident points share a display marker only, never a link or ID.
    return tuple(old_slots), tuple(new_slots), tuple(dict.fromkeys(positions))


class SketchPlanePreview:
    def __init__(self, plotter, graph, sketch_id):
        self.plotter, self.graph, self.sketch_id = plotter, graph, sketch_id
        self.original = None
        self._original_key = None
        self.actors = []
        self.pending = None
        self.moved_geometry = None
        self.stationary_geometry = None
        self.plan = None

    def _add(self, mesh, *, color, lines=False, point_size=8.):
        if mesh is None or not mesh.n_points:
            return
        actor = self.plotter.add_mesh(mesh, color=color, line_width=3., point_size=point_size, pickable=False,
                                      reset_camera=False, render=False,
                                      style='wireframe' if lines else 'points', lighting=False)
        actor.UseBoundsOff()
        self.actors.append(actor)

    def _draw(self, result, color):
        mesh, points = result
        self._add(mesh, color=color, lines=True)
        if len(points):
            self._add(pv.PolyData(points), color=color)

    def _draw_axes(self, sketch, geometry):
        origin = np.asarray(tuple(sketch.plane.origin))
        mesh, points = geometry
        if mesh is not None:
            b = np.asarray(mesh.bounds).reshape(3, 2)
            span = np.max(b[:, 1] - b[:, 0])
        else:
            span = np.max(np.ptp(points, axis=0)) if len(points) else 1.
        length = max(.5, min(20., span * .23))
        for axis, color in ((sketch.plane.x_dir, '#e27559'), (sketch.plane.y_dir, '#6cc08a')):
            direction = np.asarray(tuple(axis))
            self._add(pv.Line(origin, origin + direction * length), color=color, lines=True)

    def _clear(self):
        for actor in self.actors:
            self.plotter.remove_actor(actor, render=False)
        had_actors = bool(self.actors)
        self.actors.clear()
        return had_actors

    def show(self, plan):
        if plan is self.plan or self.plotter is None:
            return
        had_actors = self._clear()
        self.plan = plan
        self.pending = None
        self.moved_geometry = None
        self.stationary_geometry = None
        if plan is not None:
            try:
                if plan.restored_lost_support:
                    # No valid old sketch/pose exists. Draw only the real
                    # recovered sketch and terminal dependent solid(s).
                    sketch=plan.graph.results[self.sketch_id]
                    self.original=None;self._original_key=None
                    self.pending=sketch_plane_preview_geometry(sketch)
                    self._draw(self.pending,'#48cdbb');self._draw_axes(sketch,self.pending)
                    from UI.model.sketch_generic_trimmed_closest import is_generic_approximate_curve_name
                    reference_edges=tuple(edge for name,edge in sketch.linked_edges if is_generic_approximate_curve_name(name))
                    if reference_edges:
                        # Reference-only curves intentionally do not enter
                        # the local projectable/profile preview. Display the
                        # actually recovered model geometry separately.
                        self.stationary_geometry=_wire_preview(reference_edges)
                        self._add(self.stationary_geometry,color='#a887e3',lines=True)
                    recovered=set(plan.recovered_ids)
                    from UI.model.feature_graph import feature_dependencies
                    consumed=set().union(*(feature_dependencies(step) for step in plan.graph.features
                                         if step.id in recovered))
                    if plan.owned_consumer_bodies:
                        curves=tuple(edge for key,index in plan.owned_consumer_bodies
                                     for edge in plan.graph.results[key].solids()[index].edges())
                    else:
                        curves=tuple(edge for key in plan.recovered_ids if key not in consumed
                                     for shape in (plan.graph.results[key],) if isinstance(shape,cad.Shape)
                                     for edge in shape.edges())
                    self.moved_geometry=_wire_preview(curves)
                    self._add(self.moved_geometry,color='#75b5ff',lines=True)
                    if (support:=plan.support_face) is not None:
                        face=self.graph.results[support.source_id].faces()[support.index]
                        self._add(_wire_preview(tuple(face.edges())),color='#a88bdd',lines=True)
                    self.plotter.render()
                    return
                old_slots,new_slots,fixed_points = stationary_redefine_preview_points(
                    self.graph,self.sketch_id,plan)
                omit = frozenset(f'derived:{name}' for name in plan.fixed_curves)
                key = omit,old_slots
                if self.original is None or self._original_key != key:
                    self.original = sketch_plane_preview_geometry(
                        self.graph.results[self.sketch_id],
                        omit_ids=omit,omit_linked_point_indices=old_slots)
                    self._original_key = key
                sketch = plan.graph.results[self.sketch_id]
                self.pending = sketch_plane_preview_geometry(sketch,omit_linked_point_indices=new_slots)
                if (support := plan.support_face) is not None:
                    face = self.graph.results[support.source_id].faces()[support.index]
                    self._add(_wire_preview(tuple(face.edges())), color='#a88bdd', lines=True)
                if (support := plan.support_surface) is not None:
                    surface = self.graph.results[support.source_id]
                    self._add(_wire_preview(tuple(surface.face.edges())), color='#a88bdd', lines=True)
                self._draw(self.original, '#d6a64f')
                self._draw(self.pending, '#48cdbb')
                if fixed_points:
                    self.stationary_geometry = pv.PolyData(np.asarray(fixed_points,dtype=float))
                    self._add(self.stationary_geometry,color=STATIONARY_POINT_COLOR,point_size=11.)
                self._draw_axes(sketch, self.pending)
                if (plan.surface_extrusion_ids or plan.face_extrusion_ids or plan.retained_moves
                        or plan.rigid_consumer_ids or plan.local_booleans or plan.owned_consumer_bodies or plan.native_chain_ids):
                    self.moved_geometry = _terminal_placement_geometry(plan)
                    self._add(self.moved_geometry, color='#75b5ff', lines=True)
            except (ValueError, RuntimeError):
                # Failure to draw a review overlay cannot change an approved
                # CAD candidate or leave half of its preview visible.
                had_actors = self._clear() or had_actors
                self.pending = None
                self.moved_geometry = None
                self.stationary_geometry = None
        if had_actors or self.actors:
            self.plotter.render()

    def close(self):
        self.show(None)
        self.original = None
        self._original_key = None
