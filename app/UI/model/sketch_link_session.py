"""Scene selection and preview for associative sketch geometry."""
import numpy as np
from vtkmodules.vtkRenderingCore import vtkPointPicker

from UI.model.edge_selection import face_edge_indices
from UI.model.feature_graph import FeatureGraph
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.sketch_links import PROJECT_ENTITY_KINDS, PROJECT_PICK_KINDS, freeze_sketch_geometry, make_sketch_link
from UI.model.sketch_projection_curves import projectable_sketch_curves


class SketchLinkSession:
    def __init__(self, manager, command, kind, source_id, replace_id=None, preselected=(), *, repair_lost=False, preview_notice=None):
        self.manager = manager
        self.command = command
        self.kind = kind
        self.source_id = source_id
        self.replace_id = replace_id
        self.repair_lost = repair_lost
        self.preview_notice = preview_notice
        self.keep_projection_link = True
        self.projection_picker_available = command == 'project' and kind in PROJECT_PICK_KINDS and replace_id is None
        self.independent_projection_available = (command == 'project' and kind in PROJECT_ENTITY_KINDS
                                                 and replace_id is None)
        self.preselected = tuple(dict.fromkeys(preselected))
        self.shape = manager.history_edit_graph.results[source_id]
        self.source_actor = self.source_outline = self.vertex_pins = None
        self.source_curves = {}
        if self.kind == 'sketch_curve':
            self.source_curves = {manager.draw_sketch_edge(edge, '#4f707c', 3): index
                                  for index, (_, edge) in enumerate(projectable_sketch_curves(self.shape))}
        else:
            self.source_mesh = b123d_to_pro_mesh(self.shape)
            self.source_actor = manager.plotter.add_mesh(
                self.source_mesh, name=f'sketch_link_source:{id(self)}', color='#7d8fa2', opacity=.3,
                pickable=True, reset_camera=False, render=False,
            )
            if self.kind == 'vertex':
                self.vertex_positions = np.array([tuple(vertex.center()) for vertex in self.shape.vertices()])
                self.vertex_pins = manager.plotter.add_points(
                    self.vertex_positions, color='#446c89', point_size=9, render_points_as_spheres=True,
                    pickable=True, reset_camera=False, render=False)
            outlines = self.source_mesh.extract_feature_edges(non_manifold_edges=False, manifold_edges=False)
            if outlines.n_cells:
                self.source_outline = manager.plotter.add_mesh(outlines, color='#586c7f', line_width=1,
                                                               pickable=False, reset_camera=False, render=False)
        self.preview_actors = []
        self.preview_key = None
        self.links = []
        self.projected_geometry = ()
        manager.refresh_camera_clipping()
        if self.preselected:
            self.hover()
        else:
            manager.plotter.render()

    def set_projection_link(self, enabled):
        if not self.independent_projection_available or type(enabled) is not bool:
            raise ValueError('Projection Link can be disabled only when projecting new sketch curves, solid edges or vertices.')
        if self.keep_projection_link == enabled:
            return
        self.keep_projection_link = enabled
        self.hover()

    def _report_preview(self):
        if self.preview_notice is not None:
            self.manager.status_callback(self.preview_notice)
            return
        confirm = 'Click or press Enter' if self.preselected else 'Click'
        if self.replace_id:
            message = f'Replacement preview. {confirm} to relink.'
        elif not self.keep_projection_link:
            message = f'Independent projection preview. {confirm} to keep an exact copy without a link.'
        else:
            message = f'{self.command.title()} preview. {confirm} to create the link.'
        self.manager.status_callback(message)

    def clear_preview(self, render=True):
        for actor in self.preview_actors:
            self.manager.plotter.remove_actor(actor, render=False)
        changed = bool(self.preview_actors)
        self.preview_actors.clear()
        self.preview_key = None
        self.links = []
        self.projected_geometry = ()
        if changed and render:
            self.manager.plotter.render()

    def close(self):
        self.clear_preview(render=False)
        if self.vertex_pins is not None:
            self.manager.plotter.remove_actor(self.vertex_pins, render=False)
        if self.source_outline is not None:
            self.manager.plotter.remove_actor(self.source_outline, render=False)
        if self.source_actor is not None:
            self.manager.plotter.remove_actor(self.source_actor)
        else:
            for actor in self.source_curves:
                self.manager.plotter.remove_actor(actor, render=False)
            self.manager.plotter.render()

    def _pin_at_cursor(self):
        plotter = self.manager.plotter
        renderer = plotter.renderer
        x, y = plotter.iren.get_event_position()
        ratio = getattr(plotter, 'devicePixelRatioF', lambda: 1.)()
        radius = 10. * max(float(ratio), 1.)
        width, height = plotter.ren_win.GetSize()
        picker = vtkPointPicker()
        picker.PickFromListOn()
        picker.AddPickList(self.vertex_pins)
        picker.SetTolerance(radius / max(float(np.hypot(width, height)), 1.))
        if not picker.Pick(x, y, 0., renderer):
            return None
        index = picker.GetPointId()
        if not 0 <= index < len(self.vertex_positions):
            return None
        location = self.vertex_positions[index]
        renderer.SetWorldPoint(*location, 1.)
        renderer.WorldToDisplay()
        px, py, _ = renderer.GetDisplayPoint()
        if np.hypot(px - x, py - y) > radius:
            return None
        # Coincident points on distinct topology are not a unique pick;
        # don't let the render order silently choose a different solid.
        if np.count_nonzero(np.linalg.norm(self.vertex_positions - location, axis=1) <= 1.e-8) != 1:
            return None
        return index

    def _selection_at_cursor(self):
        if self.kind == 'vertex':
            return self._pin_at_cursor()
        if self.kind == 'sketch_curve':
            picker = self.manager._pick_actor(self.source_curves, tolerance=.008)
            return self.source_curves.get(picker.GetActor()) if picker is not None else None
        picker = self.manager._pick_actor([self.source_actor], tolerance=.008)
        if picker is None or not 0 <= picker.GetCellId() < self.source_mesh.n_cells:
            return None
        face_index = int(self.source_mesh.cell_data['face_id'][picker.GetCellId()])
        if self.kind != 'edge':
            return face_index
        edges, indices = face_edge_indices(self.shape, face_index)
        return self.manager._nearest_edge(edges, indices)

    def hover(self):
        manager = self.manager
        indices = self.preselected
        if not indices:
            index = self._selection_at_cursor()
            if index is None:
                self.clear_preview()
                return
            indices = (index,)
        key = indices, self.keep_projection_link
        if key == self.preview_key:
            return
        self.clear_preview(render=False)
        self.preview_key = key
        try:
            graph = manager.history_edit_graph
            sketch = graph.results[manager.history_edit_id]
            if self.repair_lost and self.kind == 'face':
                from UI.model.sketch_face_relink import make_reviewed_face_replacement
                feature = next(step for step in graph.features if step.id == manager.history_edit_id)
                original = next(link for link in feature.parameters['links'] if link['id'] == self.replace_id)
                index, = indices
                results = [make_reviewed_face_replacement(original, self.source_id, self.shape, index,
                                                              graph.body_names.get(self.source_id), sketch.plane)]
            else:
                from UI.model.sketch_exact_orthographic import EXACT_ORTHOGRAPHIC_CONIC, ORTHOGRAPHIC_CONIC_SHADOW

                from UI.model.sketch_spline_orthographic import (
                    EXACT_ORTHOGRAPHIC_PERIODIC, EXACT_ORTHOGRAPHIC_PERIODIC_SPAN, EXACT_ORTHOGRAPHIC_SPLINE,
                )

                from UI.model.sketch_brep_blend_endpoints import BREP_BLEND_ENDS

                exact_conic = exact_spline = conic_shadow = exact_periodic = periodic_span = None
                end_witness = 'auto'
                if self.repair_lost:
                    feature = graph.feature_step(manager.history_edit_id)
                    original = next(link for link in feature.parameters['links'] if link['id'] == self.replace_id)
                    exact_conic = original.get(EXACT_ORTHOGRAPHIC_CONIC) is True
                    exact_spline = original.get(EXACT_ORTHOGRAPHIC_SPLINE) is True
                    conic_shadow = original.get(ORTHOGRAPHIC_CONIC_SHADOW) is True
                    exact_periodic = original.get(EXACT_ORTHOGRAPHIC_PERIODIC) is True
                    periodic_span = original.get(EXACT_ORTHOGRAPHIC_PERIODIC_SPAN) is True
                    end_witness = BREP_BLEND_ENDS in original
                results = [make_sketch_link(self.command, self.kind, self.source_id, self.shape, index,
                                            graph.body_names.get(self.source_id), sketch.plane, link_id=self.replace_id,
                                            exact_conic=exact_conic, exact_spline=exact_spline,
                                            conic_shadow=conic_shadow, exact_periodic=exact_periodic, periodic_span=periodic_span,
                                            end_witness=end_witness)
                           for index in indices]
            self.links = [link for link, _ in results]
            self.projected_geometry = tuple(geometry for _, geometry in results)
            color = '#cc75ed' if self.keep_projection_link else '#3998c6'
            points = []
            for _, geometry in results:
                for _, edge in geometry.edges:
                    self.preview_actors.append(manager.draw_sketch_edge(edge, color, 5, pickable=False))
                points.extend(tuple(point) for point in geometry.points)
            if points:
                self.preview_actors.append(manager.plotter.add_points(np.asarray(points), color=color, point_size=10,
                                                                     pickable=False, reset_camera=False, render=False))
            self._report_preview()
        except (ValueError, RuntimeError) as exc:
            self.clear_preview(render=False)
            self.preview_key = key
            manager.status_callback(str(exc))
        manager.plotter.render()

    def apply(self):
        self.hover()
        if not self.links:
            return False
        manager = self.manager
        graph, feature_id = manager.history_edit_graph, manager.history_edit_id
        if self.repair_lost:
            return self._apply_lost_repair(graph, feature_id)
        params = next(feature.parameters for feature in graph.features if feature.id == feature_id)
        if not self.keep_projection_link:
            return self._apply_independent_projection(graph, feature_id, params)
        links = params.setdefault('links', [])
        selection_fields = ('kind', 'operation', 'source_id', 'body_id', 'reference', 'curve', 'curve_reference')
        if self.replace_id is None:
            additions = []
            for link in self.links:
                if not any(all(item.get(field) == link.get(field) for field in selection_fields)
                           for item in (*links, *additions)):
                    additions.append(link)
            if not additions:
                manager.status_callback('This geometry is already linked to the sketch.')
                return False
            links.extend(additions)
        else:
            index = next(i for i, item in enumerate(links) if item['id'] == self.replace_id)
            link, = self.links
            if any(item['id'] != self.replace_id and all(item.get(field) == link.get(field) for field in selection_fields)
                   for item in links):
                manager.status_callback('This geometry is already linked to the sketch.')
                return False
            links[index] = link
        try:
            candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
            candidate.edit(feature_id, parameters=params)
        except ValueError as exc:
            manager.status_callback(str(exc))
            return False
        self.clear_preview(render=False)
        self.preselected = ()
        if self.projection_picker_available:
            manager.record_sketch_constraint_change(candidate)
        manager.history_edit_graph = candidate
        manager.history_selection = None
        manager.render_history_sketch()
        if self.replace_id is not None:
            manager.stop_sketch_modifier()
            manager.status_callback('Sketch geometry relinked. Finish the sketch to apply.')
        else:
            manager.status_callback(f'{self.command.title()} linked. Continue selecting geometry or press Enter to finish.')
        return True


    def _apply_lost_repair(self, graph, feature_id):
        from UI.model.sketch_lost_projections import relink_lost_projection

        manager = self.manager
        try:
            replacement, = self.links
            geometry, = self.projected_geometry
            candidate = relink_lost_projection(graph, feature_id, self.replace_id, replacement, geometry)
        except (ValueError, RuntimeError) as exc:
            manager.status_callback(str(exc))
            return False
        self.clear_preview(render=False)
        manager.record_sketch_constraint_change(candidate)
        manager.history_edit_graph = candidate
        manager.history_selection = None
        manager.render_history_sketch()
        manager.stop_sketch_modifier()
        manager.status_callback('Lost projection repaired. The projection keeps its original identity.')
        return True

    def _apply_independent_projection(self, graph, feature_id, params):
        manager = self.manager
        try:
            plane = graph.results[feature_id].plane
            frozen = [{'id': link['id'], 'geometry': freeze_sketch_geometry(geometry, plane)}
                      for link, geometry in zip(self.links, self.projected_geometry, strict=True)]
            params.setdefault('detached_links', []).extend(frozen)
            candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
            candidate.edit(feature_id, parameters=params)
            if (candidate.blocked.keys() - graph.blocked.keys()
                    or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                           for key, issues in candidate.link_issues.items())):
                raise ValueError('Projection would leave a dependent feature or projected link unresolved.')
        except (ValueError, RuntimeError) as exc:
            manager.status_callback(str(exc))
            return False
        self.clear_preview(render=False)
        self.preselected = ()
        manager.record_sketch_constraint_change(candidate)
        manager.history_edit_graph = candidate
        manager.history_selection = None
        manager.render_history_sketch()
        manager.status_callback('Independent projection added. It will not update from the source.')
        return True
