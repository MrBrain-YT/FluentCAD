"""Interactive picking and exact preview for Project to Surface."""
from copy import deepcopy

from UI.model.feature_graph import FeatureGraph
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.project_to_surface import (
    ANALYTIC_INTERSECTION_MODES, CIRCULAR_CLOSEST_MODES, CLOSEST_CYLINDER_TRIM, CLOSEST_CYLINDER_SECTOR_ARC, CLOSEST_SPATIAL_CYLINDER,
    LINEAR_CLOSEST_MODES, SKEW_CURVE_MODES, VECTOR_ROUND_MODES,
    make_sketch_curve_intersection, make_surface_projection, named_surface_projection_curves,
    named_surface_projection_lines, same_surface_projection,
)


class SketchSurfaceProjectionSession:
    command = 'project_surface'
    max_target_faces = 12

    def __init__(self, manager, source_id, target_id, settings, *, repair_id=None, sketch_pair=False, translate=str):
        self.manager = manager
        self.translate = translate
        self.source_id, self.target_id = source_id, target_id
        self.settings = settings
        self.sketch_pair = sketch_pair
        graph = manager.history_edit_graph
        self.repair_id = repair_id
        self.edit_context = (graph, manager.history_edit_id)
        self.repair_context = (graph, manager.history_edit_id) if repair_id is not None else None
        self.original_mode = None
        if repair_id is not None:
            feature = next((item for item in graph.features if item.id == manager.history_edit_id), None)
            original = next((link for link in feature.parameters.get('links', []) if link['id'] == repair_id), None)
            if not original or original['operation'] != self.command:
                raise ValueError('The surface projection is no longer available to relink.')
            self.original_mode = original['direction_mode']
        straight_only = self.original_mode in ('normal', 'vector', *LINEAR_CLOSEST_MODES, *ANALYTIC_INTERSECTION_MODES,
                                               *VECTOR_ROUND_MODES)
        named = named_surface_projection_lines if straight_only else named_surface_projection_curves
        self.source_hint = ('Select a straight segment of the source sketch.' if straight_only
                            else 'Select a named curve from the source sketch.')
        self.lines = dict(named(graph.results[source_id]))
        if self.original_mode in CIRCULAR_CLOSEST_MODES:
            self.lines = {name: edge for name, edge in self.lines.items() if edge.geom_type.name == 'CIRCLE'}
        if self.original_mode in ('normal_curve', 'vector_curve', *SKEW_CURVE_MODES):
            self.lines = {name: edge for name, edge in self.lines.items() if edge.geom_type.name != 'LINE'}
        if not self.lines:
            raise ValueError('Choose an earlier sketch containing supported named curves.')
        self.target_shape = graph.results[target_id]
        self.target_actors = {}
        self.target_actor = self.target_mesh = None
        if sketch_pair:
            targets = named_surface_projection_curves(self.target_shape)
            if not targets:
                raise ValueError('Choose a second earlier sketch containing supported named curves.')
            self.target_actors = {manager.draw_sketch_edge(edge, '#7761a0', 3): key for key, edge in targets}
        else:
            self.target_mesh = b123d_to_pro_mesh(self.target_shape)
            self.target_actor = manager.plotter.add_mesh(self.target_mesh, color='#778a9b', opacity=.35,
                                                         pickable=True, reset_camera=False, render=False)
        self.actors = {manager.draw_sketch_edge(edge, '#436d83', 3): key for key, edge in self.lines.items()}
        self.source = self.face = self.preview_key = self.preview_link = None
        self.multiple_faces = False
        self.faces = []
        self.preview_links = ()
        self.preview = []
        manager.refresh_camera_clipping()
        self.status('Select a curve from the first sketch (blue).' if sketch_pair else self.source_hint)
        manager.plotter.render()

    def status(self, message):
        self.manager.status_callback(self.translate(message))

    def clear_preview(self, render=True):
        for actor in self.preview:
            self.manager.plotter.remove_actor(actor, render=False)
        changed = bool(self.preview)
        self.preview.clear()
        self.preview_key = self.preview_link = None
        self.preview_links = ()
        if render and changed:
            self.manager.plotter.render()

    def close(self):
        self.clear_preview(render=False)
        target = self.target_actors if self.sketch_pair else (self.target_actor,)
        for actor in (*self.actors, *target):
            self.manager.plotter.remove_actor(actor, render=False)
        self.manager.plotter.render()

    def _picked_source(self):
        picker = self.manager._pick_actor(self.actors, tolerance=.008)
        return self.actors.get(picker.GetActor()) if picker is not None else None

    def _picked_face(self):
        picker = self.manager._pick_actor([self.target_actor], tolerance=.006)
        if picker is not None and 0 <= picker.GetCellId() < self.target_mesh.n_cells:
            return int(self.target_mesh.cell_data['face_id'][picker.GetCellId()])
        return None

    def _picked_target(self):
        if not self.sketch_pair:
            return self._picked_face()
        picker = self.manager._pick_actor(self.target_actors, tolerance=.008)
        return self.target_actors.get(picker.GetActor()) if picker is not None else None

    def _build_link(self, face, graph, mode, vector):
        if self.sketch_pair:
            return make_sketch_curve_intersection(
                self.source_id, graph.results[self.source_id], self.source,
                self.target_id, graph.results[self.target_id], face, link_id=self.repair_id)
        link, geometry = make_surface_projection(
            self.source_id, graph.results[self.source_id], self.source,
            self.target_id, graph.results[self.target_id], face, graph.body_names.get(self.target_id), vector,
            closest=mode == 'closest', intersection=mode in ('intersection', 'intersection_curtain'), link_id=self.repair_id,
            use_curtain=mode == 'intersection_curtain', preserve_skew=self.original_mode in SKEW_CURVE_MODES,
            preserve_trim=self.original_mode == CLOSEST_CYLINDER_TRIM,
            preserve_sector_arc=self.original_mode == CLOSEST_CYLINDER_SECTOR_ARC,
            preserve_spatial=self.original_mode == CLOSEST_SPATIAL_CYLINDER)
        if self.original_mode is not None and link['direction_mode'] != self.original_mode:
            raise ValueError('Relink must keep the original surface projection direction and mode.')
        return link, geometry

    def _preview_faces(self, faces):
        manager = self.manager
        graph = manager.history_edit_graph
        mode, vector = self.settings()
        intersection = self.sketch_pair or mode in ('intersection', 'intersection_curtain')
        apply_label = 'Apply Intersection' if intersection else 'Apply Projection'
        key = id(graph), self.source, faces, mode, vector, self.multiple_faces, self.face, tuple(self.faces)
        if key == self.preview_key:
            return
        had_preview = bool(self.preview)
        self.clear_preview(render=False)
        self.preview_key = key
        if self.source is not None and faces:
            try:
                pairs = [self._build_link(face, graph, mode, vector) for face in faces]
                self.preview_links = tuple(link for link, _ in pairs)
                self.preview_link = self.preview_links[0]
                self.preview.extend(manager.draw_sketch_edge(edge, '#d77a22', 5, pickable=False)
                                    for _, geometry in pairs for _, edge in geometry.edges)
                if self.multiple_faces and self.faces:
                    self.status('Click more faces to add them, or click a selected face to remove it.')
                else:
                    if self.sketch_pair:
                        self.status('Click the second sketch curve to select it.' if self.face is None
                                                else 'Spatial intersection preview ready. Click Apply Intersection.')
                    else:
                        self.status('Click the previewed face to select it.' if self.face is None
                                                else f'Preview is on the trimmed face. Click {apply_label}.')
            except (ValueError, RuntimeError) as exc:
                had_preview = had_preview or bool(self.preview)
                self.clear_preview(render=False)
                self.preview_key = key
                self.status(str(exc))
        elif self.source is not None:
            self.status('Point to the second sketch curve (violet).' if self.sketch_pair
                                    else 'Point to a supported face to preview the curve.')
        if self.preview or had_preview:
            manager.plotter.render()

    def hover(self):
        if self.source is None:
            key = self._picked_source()
            if key == self.preview_key:
                return
            had_preview = bool(self.preview)
            self.clear_preview(render=False)
            self.preview_key = key
            if key is not None:
                self.preview.append(self.manager.draw_sketch_edge(self.lines[key], '#d77a22', 4, pickable=False))
            if had_preview or self.preview:
                self.manager.plotter.render()
        else:
            selected = tuple(self.faces) if self.multiple_faces else (() if self.face is None else (self.face,))
            face = self._picked_target() if not selected else None
            self._preview_faces(selected or (() if face is None else (face,)))

    refresh_preview = hover

    def apply(self):
        if self.source is None:
            self.source = self._picked_source()
            if self.source is not None:
                self.clear_preview()
                self.status('Select a curve from the second sketch (violet).' if self.sketch_pair
                                             else 'Now select a face on the target solid.')
            return False
        if (face := self._picked_target()) is not None:
            if self.multiple_faces and face in self.faces:
                self.faces.remove(face)
            elif self.multiple_faces:
                if len(self.faces) >= self.max_target_faces:
                    self.status('Select at most 12 target faces per projection.')
                    return False
                self.faces.append(face)
            else:
                self.face = face
            self._preview_faces(tuple(self.faces) if self.multiple_faces else (self.face,))
        return False

    def set_multiple_faces(self, enabled):
        if self.repair_id is not None or self.sketch_pair:
            return
        self.multiple_faces = bool(enabled)
        if self.multiple_faces:
            self.faces = [] if self.face is None else [self.face]
            self.face = None
        else:
            self.face = self.faces[0] if self.faces else None
            self.faces.clear()
        self.hover()

    def reset_selection(self):
        self.source = self.face = None
        self.faces.clear()
        self.clear_preview()
        self.status('Select a curve from the first sketch (blue).' if self.sketch_pair
                                     else self.source_hint)

    def confirm(self):
        faces = tuple(self.faces) if self.multiple_faces else (() if self.face is None else (self.face,))
        if not faces or self.source is None:
            self.status('Select one curve in each sketch before applying.' if self.sketch_pair
                                         else 'Select a source curve and a target face before applying.')
            return False
        if self.sketch_pair and self.edit_context != (self.manager.history_edit_graph, self.manager.history_edit_id):
            self.status('The sketch changed. Reopen Intersection Curve from Sketches.')
            return False
        self._preview_faces(faces)
        if len(self.preview_links) != len(faces):
            return False
        manager = self.manager
        graph, sketch_id = manager.history_edit_graph, manager.history_edit_id
        if self.repair_id is not None:
            from UI.model.sketch_lost_projections import relink_lost_projection

            try:
                if self.repair_context != (graph, sketch_id):
                    raise ValueError('The sketch changed. Reopen Manage Lost Projections.')
                mode, vector = self.settings()
                replacement, geometry = self._build_link(faces[0], graph, mode, vector)
                candidate = relink_lost_projection(graph, sketch_id, self.repair_id, replacement, geometry)
            except (ValueError, RuntimeError) as exc:
                self.status(str(exc))
                return False
            self._install(candidate, 'Spatial intersection relinked.' if self.sketch_pair else 'Surface projection relinked.')
            return True
        params = deepcopy(next(feature.parameters for feature in graph.features if feature.id == sketch_id))
        links = params.setdefault('links', [])
        if any(same_surface_projection(link, proposed) for link in links for proposed in self.preview_links):
            self.status('These curves already have an intersection in this sketch.' if self.sketch_pair
                        else 'This segment is already projected to that face in this direction.')
            return False
        links.extend(self.preview_links)
        try:
            candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
            candidate.edit(sketch_id, parameters=params)
            if (candidate.blocked.keys() - graph.blocked.keys()
                    or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                           for key, issues in candidate.link_issues.items())):
                raise ValueError('Projection would leave a dependent feature or projected link unresolved.')
        except (ValueError, RuntimeError) as exc:
            self.status(str(exc))
            return False
        self._install(candidate, 'Spatial intersection added. Continue selecting or click Done.' if self.sketch_pair
                      else 'Surface projection added. Continue selecting or click Done.')
        return True

    def _install(self, candidate, message):
        manager = self.manager
        self.source = self.face = None
        self.faces.clear()
        self.clear_preview(render=False)
        manager.record_sketch_constraint_change(candidate)
        manager.history_edit_graph = candidate
        self.edit_context = (candidate, manager.history_edit_id)
        manager.history_selection = None
        manager.render_history_sketch()
        self.status(message)
