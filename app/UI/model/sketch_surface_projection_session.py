"""Interactive picking and exact preview for Project to Surface."""
from UI.model.feature_graph import FeatureGraph
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.project_to_surface import make_surface_projection, named_surface_projection_lines


class SketchSurfaceProjectionSession:
    command = 'project_surface'

    def __init__(self, manager, source_id, target_id, settings):
        self.manager = manager
        self.source_id, self.target_id = source_id, target_id
        self.settings = settings
        graph = manager.history_edit_graph
        self.lines = dict(named_surface_projection_lines(graph.results[source_id]))
        if not self.lines:
            raise ValueError('Choose an earlier sketch containing uniquely named straight segments.')
        self.target_shape = graph.results[target_id]
        self.target_mesh = b123d_to_pro_mesh(self.target_shape)
        self.target_actor = manager.plotter.add_mesh(self.target_mesh, color='#778a9b', opacity=.35,
                                                     pickable=True, reset_camera=False, render=False)
        self.actors = {manager.draw_sketch_edge(edge, '#436d83', 3): key for key, edge in self.lines.items()}
        self.source = self.face = self.preview_key = self.preview_link = None
        self.preview = []
        manager.refresh_camera_clipping()
        manager.status_callback('Select a straight segment of the source sketch.')
        manager.plotter.render()

    def clear_preview(self, render=True):
        for actor in self.preview:
            self.manager.plotter.remove_actor(actor, render=False)
        changed = bool(self.preview)
        self.preview.clear()
        self.preview_key = self.preview_link = None
        if render and changed:
            self.manager.plotter.render()

    def close(self):
        self.clear_preview(render=False)
        for actor in (*self.actors, self.target_actor):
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

    def _preview_face(self, face):
        manager = self.manager
        graph = manager.history_edit_graph
        vector = self.settings()
        key = id(graph), self.source, face, vector
        if key == self.preview_key:
            return
        had_preview = bool(self.preview)
        self.clear_preview(render=False)
        self.preview_key = key
        if self.source is not None and face is not None:
            try:
                self.preview_link, geometry = make_surface_projection(
                    self.source_id, graph.results[self.source_id], self.source,
                    self.target_id, graph.results[self.target_id], face, graph.body_names.get(self.target_id), vector)
                self.preview.extend(manager.draw_sketch_edge(edge, '#d77a22', 5, pickable=False)
                                    for _, edge in geometry.edges)
                manager.status_callback('Click the planar face to select it.' if self.face is None
                                        else 'Preview is on the trimmed face. Click Apply Projection.')
            except (ValueError, RuntimeError) as exc:
                manager.status_callback(str(exc))
        elif self.source is not None:
            manager.status_callback('Point to the target planar face to preview the entire projected segment.')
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
            self._preview_face(self.face if self.face is not None else self._picked_face())

    refresh_preview = hover

    def apply(self):
        if self.source is None:
            self.source = self._picked_source()
            if self.source is not None:
                self.clear_preview()
                self.manager.status_callback('Now select a planar face on the target solid.')
            return False
        if (face := self._picked_face()) is not None:
            self.face = face
            self.clear_preview(render=False)
            self._preview_face(self.face)
        return False

    def reset_selection(self):
        self.source = self.face = None
        self.clear_preview()
        self.manager.status_callback('Select a straight segment of the source sketch.')

    def confirm(self):
        if self.face is None or self.source is None:
            self.manager.status_callback('Select a source segment and a target planar face before applying.')
            return False
        self._preview_face(self.face)
        if self.preview_link is None:
            return False
        manager = self.manager
        graph, sketch_id = manager.history_edit_graph, manager.history_edit_id
        params = next(feature.parameters for feature in graph.features if feature.id == sketch_id)
        links = params.setdefault('links', [])
        fields = ('operation', 'source_id', 'curve', 'target_face', 'direction_mode', 'vector')
        if any(all(link.get(key) == self.preview_link.get(key) for key in fields) for link in links):
            manager.status_callback('This segment is already projected to that face in this direction.')
            return False
        links.append(self.preview_link)
        try:
            candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
            candidate.edit(sketch_id, parameters=params)
            if (candidate.blocked.keys() - graph.blocked.keys()
                    or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                           for key, issues in candidate.link_issues.items())):
                raise ValueError('Projection would leave a dependent feature or projected link unresolved.')
        except (ValueError, RuntimeError) as exc:
            manager.status_callback(str(exc))
            return False
        self.source = self.face = None
        self.clear_preview(render=False)
        manager.record_sketch_constraint_change(candidate)
        manager.history_edit_graph = candidate
        manager.history_selection = None
        manager.render_history_sketch()
        manager.status_callback('Surface projection added. Continue selecting or click Done.')
        return True
