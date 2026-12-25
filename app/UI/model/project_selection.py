"""Translate viewport selection into project objects and highlight tree selections."""
from collections import Counter, defaultdict

import numpy as np
import pyvista as pv

from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.component_graph import component_occurrence_projection
from UI.model.profiles import sketch_edges
from UI.model.object_visibility import project_object_category
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.shell_face_region import OpenShellTopology


class ProjectSelection:
    def __init__(self, manager, color):
        self.manager = manager
        self.color = color
        self.changed = lambda: None
        self.outlines = {}
        self.components = set()
        self._body_intent = None
        self.component_actors = {}
        self._component_cache = None
        self.surface_scene = None
        self._surface_witnesses = {}
        self._shell_region = None
        self.mesh_scene = None
        self._mesh_witnesses = {}

    def clear(self):
        for actor in self.outlines.values():
            self.manager.highlight_renderer.RemoveActor(actor)
        self.outlines.clear()
        self._surface_witnesses.clear()
        self._mesh_witnesses.clear()
        self._shell_region = None
        self.components.clear()
        self.clear_body_intent()
        self.refresh_component_highlights()

    def _component_records(self):
        manager = self.manager
        graph, part = manager.parametric_graph, manager.current_part
        cached = self._component_cache
        if cached is not None and cached[0] is graph and cached[1] is part:
            return cached
        by_body, members, labels = {}, defaultdict(set), {}
        covered = {}
        if graph is not None:
            records, _, owners = component_occurrence_projection(graph)
            labels = {record.occurrence.identity: record.definition.name for record in records.values()}
            names = graph.body_names.get(graph.latest_solid_id, ())
            if part is not None and graph.latest_solid is part and len(names) == len(part.solids()):
                counts = Counter(names)
                for index, name in enumerate(names):
                    identity = owners.get(name)
                    if name is not None and counts[name] == 1 and identity in labels:
                        by_body[index] = identity
                        members[identity].add(index)
            # Structural components may own children without owning a body
            # directly. Keep click targets on the exact nearest native owner,
            # but render all descendants when a parent row is selected.
            by_definition = defaultdict(list)
            for record in records.values():
                by_definition[record.definition.identity].append(record.occurrence.identity)
            covered = {identity: set(members.get(identity, ())) for identity in labels}
            # Parent precedes child in validated feature order. A shared
            # definition is not positive evidence of an occurrence parent.
            for record in reversed(tuple(records.values())):
                occurrence = record.occurrence
                parents = by_definition.get(occurrence.owner_definition_id, ())
                if len(parents) == 1:
                    covered[parents[0]].update(covered[occurrence.identity])
        self._component_cache = (graph, part, by_body, dict(members), labels,
                                 {key: frozenset(indices) for key, indices in covered.items()})
        return self._component_cache

    def component_index(self):
        """Return direct pick ownership, direct members and occurrence labels."""
        return self._component_records()[2:5]

    def component_covered_body_indices(self, identity):
        """Return directly owned and unambiguously nested bodies for highlighting."""
        return self._component_records()[5].get(identity, frozenset())

    def component_at_face(self, face):
        topology = self.manager._cached_solid_topology()
        if topology is None or not 0 <= face < len(topology[1]):
            return None
        return self.component_index()[0].get(int(topology[1][face]))

    def component_cell_groups(self, faces):
        topology = self.manager._cached_solid_topology()
        by_body, _, labels = self.component_index()
        ids = tuple(labels)
        group = {identity: i for i, identity in enumerate(ids)}
        if topology is None or not by_body:
            return None, ids
        lookup = np.full(len(topology[2]) + 1, -1, dtype=np.intp)
        for index, identity in by_body.items():
            lookup[index + 1] = group[identity]
        return lookup[topology[1][faces] + 1], ids

    def component_mesh(self, identity):
        manager = self.manager
        members = self.component_covered_body_indices(identity)
        actor = manager.plotter.actors.get('main_part')
        if not members or actor is None or not actor.GetVisibility():
            return None
        topology = manager._cached_solid_topology()
        shown = manager._face_cache.present_faces(actor.mapper.dataset)
        # A shared face may still be drawn through another, visible body.
        # Only highlight member bodies with positively identified visible cells.
        visible_members = {int(topology[1][face]) for face in shown} & members
        if not visible_members:
            return None
        faces = set().union(*(topology[2][index] for index in visible_members)) & shown
        mesh = manager._face_mesh(faces, actor)
        return mesh if mesh.n_cells else None

    def refresh_component_highlights(self):
        for actor in self.component_actors.values():
            self.manager.highlight_renderer.RemoveActor(actor)
        self.component_actors.clear()
        if not self.components:
            return
        self.components.intersection_update(self.component_index()[2])
        for identity in self.components:
            mesh = self.component_mesh(identity)
            if mesh is not None:
                self.component_actors[identity] = self.manager._highlight_geometry(mesh, self.color, opacity=.55)

    def surface_available(self, identity):
        return self._displayed_surface(identity) is not None

    def _displayed_surface(self, identity):
        scene = self.surface_scene
        return (scene.selection_source(self.manager.parametric_graph, identity)
                if scene is not None and scene.plotter is self.manager.plotter else None)

    def _select_surface(self, identity):
        source = self._displayed_surface(identity)
        if source is not None:
            key = 'surface_body', identity
            self.outlines[key] = self.manager._highlight_geometry(source.mesh, self.color, opacity=.55)
            self._surface_witnesses[identity] = source

    def select_shell_region(self, selected, topology):
        manager = self.manager
        if manager.sketch_editing or not manager.scene_selection_enabled():
            return False
        identity = selected.source.identity
        source = self._displayed_surface(identity)
        if not topology.current(source):
            return False
        mesh = topology.mesh_for(selected.faces)
        if mesh is None or not mesh.n_cells:
            return False
        manager.clear_scene_selection(render=False)
        self.outlines['surface_body', identity] = manager._highlight_geometry(mesh, self.color, opacity=.65)
        self._surface_witnesses[identity] = source
        self._shell_region = selected, topology
        manager.plotter.render()
        return True

    def shell_region(self, identity=None):
        self.prune_surface_selection()
        if self._shell_region is None:
            return None
        region, _ = self._shell_region
        return region if identity is None or region.source.identity == identity else None

    def shell_region_bookmark(self):
        region = self.shell_region()
        return self._shell_region[1].bookmark(region) if region is not None else None

    def restore_shell_region(self, bookmark):
        source = self._displayed_surface(bookmark.shell)
        if source is None or self.surface_scene.timeline_end is not None:
            return False
        topology = OpenShellTopology(source)
        return self.select_shell_region(topology.restore(bookmark), topology)

    def selected_native_surfaces(self):
        if self.surface_scene is None or self.surface_scene.timeline_end is not None:
            return ()
        if self._shell_region is not None:
            raise ValueError('Select a complete planar surface body, not an open shell region.')
        sources = []
        for identity, witness in self._surface_witnesses.items():
            current = self._displayed_surface(identity)
            if not witness.corresponds(current):
                raise ValueError('A selected surface changed. Select it again in the Browser.')
            sources.append(current)
        return tuple(sources)

    def prune_surface_selection(self):
        if self.surface_scene is not None and self.surface_scene.timeline_end is not None:
            # Timeline review temporarily hides live witnesses and their
            # highlights; only live scene changes retire a real selection.
            return
        for identity, source in tuple(self._surface_witnesses.items()):
            display = self._displayed_surface(identity)
            is_region = self._shell_region is not None and self._shell_region[0].source.identity == identity
            if (not source.corresponds(display)
                    or is_region and not self._shell_region[1].current(display)):
                self._surface_witnesses.pop(identity)
                if is_region:
                    self._shell_region = None
                actor = self.outlines.pop(('surface_body', identity), None)
                if actor is not None:
                    self.manager.highlight_renderer.RemoveActor(actor)

    def mesh_available(self, identity):
        return self._displayed_mesh(identity) is not None

    def _displayed_mesh(self, identity):
        scene = self.mesh_scene
        return (scene.selection_source(identity) if scene is not None and scene.plotter is self.manager.plotter else None)

    def _select_mesh(self, identity):
        source = self._displayed_mesh(identity)
        if source is not None:
            actor = self.manager._highlight_geometry(source.dataset, self.color, opacity=.55)
            actor.SetUserMatrix(source.actor.GetUserMatrix())
            self.outlines['mesh', identity] = actor
            self._mesh_witnesses[identity] = source

    def prune_mesh_selection(self):
        if self.mesh_scene is not None and self.mesh_scene.in_component_history:
            return
        for identity, witness in tuple(self._mesh_witnesses.items()):
            if not witness.corresponds(self._displayed_mesh(identity)):
                self._mesh_witnesses.pop(identity)
                actor = self.outlines.pop(('mesh', identity), None)
                if actor is not None:
                    self.manager.highlight_renderer.RemoveActor(actor)

    def clear_body_intent(self):
        self._body_intent = None

    def _explicit_body_keys(self):
        manager=self.manager
        if self._body_intent is None:
            return None
        graph,part,faces,indices=self._body_intent
        if (manager.parametric_graph is not graph or manager.current_part is not part
                or frozenset(manager.selected_face_ids)!=faces or manager.selected_edge_indices
                or manager.selected_vertices):
            self.clear_body_intent()
            return None
        return {('body',index) for index in indices}

    def keys(self):
        manager = self.manager
        self.prune_surface_selection()
        self.prune_mesh_selection()
        keys = set(self.outlines)
        if self.components:
            keys.update(('component', identity) for identity in self.components if identity in self.component_index()[2])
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
        explicit=self._explicit_body_keys()
        if explicit is not None:
            keys.update(explicit)
        elif part is not None and (manager.selected_face_ids or manager.selected_edge_indices or manager.selected_vertices):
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
        intended_bodies=set()
        for key in keys:
            kind, identity = key
            if not manager.object_visibility.visible(project_object_category(manager, key)):
                continue
            if kind == 'body':
                if self._select_body(identity):
                    intended_bodies.add(identity)
            elif kind == 'component':
                if identity in self.component_index()[2]:
                    self.components.add(identity)
            elif kind == 'surface_body':
                self._select_surface(identity)
            elif kind == 'mesh':
                self._select_mesh(identity)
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
        if intended_bodies:
            self._body_intent=(manager.parametric_graph,manager.current_part,
                               frozenset(manager.selected_face_ids),frozenset(intended_bodies))
        self.refresh_component_highlights()
        manager._highlight_selected_faces(render=False)
        if self.outlines:
            manager.refresh_camera_clipping()
        manager.plotter.render()
        return True

    def _select_body(self, index):
        manager = self.manager
        if (manager.current_part is None or type(index) is not int
                or not 0<=index<len(manager.current_part.solids())):
            return False
        face_indices = manager.solid_body_face_ids(index)
        if not face_indices:
            return False
        actor = manager.plotter.actors.get('main_part')
        if actor is not None and actor.GetVisibility():
            visible_faces = manager._face_cache.present_faces(actor.mapper.dataset)
            shown = face_indices & visible_faces
            if shown:
                manager.selected_face_ids.update(shown)
                return True
        mesh = manager.canonical_body_subset(face_indices)
        if mesh is None or not mesh.n_points:
            mesh = b123d_to_pro_mesh(manager.current_part.solids()[index])
        edges = mesh.extract_feature_edges(boundary_edges=True, non_manifold_edges=False, manifold_edges=False)
        if edges.n_points:
            self._outline(('body', index), edges)
        else:
            self._outline(('body', index), mesh, opacity=.25)
        return ('body',index) in self.outlines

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
