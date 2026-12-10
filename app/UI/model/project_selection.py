"""Translate viewport selection into project objects and highlight tree selections."""
import numpy as np
import pyvista as pv

from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.profiles import sketch_edges
from UI.model.object_visibility import OBJECT_CATEGORIES
from UI.model.sketch_projection_curves import projectable_sketch_curves


class ProjectSelection:
    def __init__(self, manager, color):
        self.manager = manager
        self.color = color
        self.changed = lambda: None
        self.outlines = {}

    def clear(self):
        for actor in self.outlines.values():
            self.manager.highlight_renderer.RemoveActor(actor)
        self.outlines.clear()

    def keys(self):
        manager = self.manager
        keys = set(self.outlines)
        if manager.sketch_editing and manager.history_edit_id and manager.history_selection_items:
            keys.add(('sketch', manager.history_edit_id))
        actors = manager.plotter.actors
        for index in manager.selected_profile_indices:
            profile = manager.profiles[index]
            actor = actors.get(profile['name'])
            if actor is not None and actor.GetVisibility():
                if profile.get('sketch_id'):
                    keys.add(('sketch', profile['sketch_id']))
                elif profile.get('legacy_sketch_id') is not None:
                    keys.add(('legacy_sketch', profile['legacy_sketch_id']))
        picked = {actor for actor in manager.selected_scene_actors if actor.GetVisibility()}
        if picked:
            keys.update(('legacy_sketch' if isinstance(source_id, int) else 'sketch', source_id)
                        for source_id, geometry in manager.sketch_spatial_by_feature.items()
                        if not picked.isdisjoint(geometry))
            keys.update(key for key, name in manager.project_plane_names().items() if actors.get(name) in picked)
        part = manager.current_part
        if part is not None and (manager.selected_face_ids or manager.selected_edge_indices or manager.selected_vertices):
            manager._cache_body_topology()
            faces = {manager._body_faces[index] for index in manager.selected_face_ids}
            edges = {manager._body_edges[index] for index in manager.selected_edge_indices}
            for index, body in enumerate(part.solids()):
                if (faces and not faces.isdisjoint(body.faces()) or edges and not edges.isdisjoint(body.edges())
                        or manager.selected_vertices and any(tuple(vertex.center()) in manager.selected_vertices
                                                             for vertex in body.vertices())):
                    keys.add(('body', index))
        return keys

    def select(self, keys):
        manager = self.manager
        if manager.sketch_editing or not manager.scene_selection_enabled():
            return False
        manager.clear_scene_selection(render=False)
        for key in keys:
            kind, identity = key
            if not manager.object_visibility.visible(OBJECT_CATEGORIES.get(kind)):
                continue
            if kind == 'body':
                self._select_body(identity)
            elif kind in ('sketch', 'legacy_sketch'):
                self._select_sketch(key)
            else:
                actor = manager.plotter.actors.get(manager.project_plane_names().get(key, ''))
                if actor is not None and actor.GetVisibility():
                    manager._toggle_scene_actor(actor, render=False)
                else:
                    mesh = manager.project_plane_mesh(key)
                    if mesh is not None:
                        self._outline(key, mesh.extract_feature_edges())
        manager._highlight_selected_faces(render=False)
        if self.outlines:
            manager.refresh_camera_clipping()
        manager.plotter.render()
        return True

    def _select_body(self, index):
        manager = self.manager
        if manager.current_part is None:
            return
        face_indices = manager.solid_body_face_ids(index)
        if not face_indices:
            return
        actor = manager.plotter.actors.get('main_part')
        if actor is not None and actor.GetVisibility():
            visible_faces = manager._face_cache.present_faces(actor.mapper.dataset)
            shown = face_indices & visible_faces
            if shown:
                manager.selected_face_ids.update(shown)
                return
        mesh = manager.canonical_body_subset(face_indices)
        if mesh is None or not mesh.n_points:
            mesh = b123d_to_pro_mesh(manager.current_part.solids()[index])
        edges = mesh.extract_feature_edges(boundary_edges=True, non_manifold_edges=False, manifold_edges=False)
        if edges.n_points:
            self._outline(('body', index), edges)
        else:
            self._outline(('body', index), mesh, opacity=.25)

    def _select_sketch(self, key):
        manager = self.manager
        kind, identity = key
        if kind == 'sketch':
            graph = manager.parametric_graph
            sketch = graph.results.get(identity) if graph is not None else None
            edges = [edge for _, edge in projectable_sketch_curves(sketch)]
            points = [tuple(point) for point in (*getattr(sketch, 'linked_points', ()),
                                                  *getattr(sketch, 'detached_points', ()))]
            constraints = getattr(sketch, 'constraint_status', None)
            if constraints is not None and not edges:
                points.extend(tuple(sketch.plane.from_local_coords((*point, 0.)))
                              for point in constraints.points.values())
        else:
            sketch = manager.sketchs_data.get(identity, {})
            edges = sketch_edges(sketch.get('sketch_func', ()), sketch.get('normal', manager.active_normal))
            points = []
        meshes = [manager.sketch_edge_mesh(edge) for edge in edges]
        if points:
            meshes.append(pv.PolyData(np.asarray(points)))
        if meshes:
            self._outline(key, pv.merge(meshes, merge_points=False))

    def _outline(self, key, mesh, opacity=1.):
        if mesh.n_points:
            actor = self.manager._highlight_geometry(mesh, self.color, opacity=opacity, width=4, size=10)
            actor.UseBoundsOn()
            self.outlines[key] = actor
