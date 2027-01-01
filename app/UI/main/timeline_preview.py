"""Display a saved timeline result without editing the document."""
import numpy as np
from vtkmodules.util.numpy_support import vtk_to_numpy

from UI.main.joint_symbols import JOINT_SYMBOL_PREFIX
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.joint_origin import JointOrigin


class TimelinePreview:
    def displayed_face_ids(self):
        """Capture visible canonical face IDs before closing the rollback preview."""
        if self.actor is None or not self.actor.GetVisibility():
            return ()
        data = self.actor.GetMapper().GetInput()
        ids = data.GetCellData().GetArray('face_id') if data is not None else None
        return () if ids is None else tuple(map(int, np.unique(vtk_to_numpy(ids))))

    def __init__(self, manager, *, graph=None, surfaces=None, meshes=None, hidden_mesh_owners=None):
        manager.clear_scene_hover(render=False)
        self.manager = manager
        self.plotter = manager.plotter
        self.graph = manager.parametric_graph if graph is None else graph
        self.features = self.graph.features
        self.actor = None
        self.solid_id = None
        self.surfaces = surfaces
        self.meshes = meshes
        self.hidden_mesh_owners = hidden_mesh_owners or (lambda: ())
        self.hidden = []
        actors = self.plotter.actors
        live_graph = manager.parametric_graph
        # Joint markers describe the live occurrence frame, not the
        # independent rolled-back aggregate rendered by this preview.
        joints = [actors.get(manager.datum_actor_name(identity)) for identity in manager.visible_datum_planes
                  if live_graph is not None and isinstance(live_graph.results.get(identity), JointOrigin)]
        symbols = (actor for name, actor in actors.items()
                   if isinstance(name, str) and name.startswith(JOINT_SYMBOL_PREFIX))
        for actor in (*joints, *symbols, actors.get('main_part'), manager.highlight_actor, *manager.edge_selection_actors,
                      *manager.selected_vertices.values(), *manager.project_selection.outlines.values(),
                      *manager.sketch_spatial_actors, *manager.history_edit_actors, *manager.sketch_edge_actors,
                      *(actors.get(profile['name']) for profile in manager.profiles),
                      *(actor for name, actor in actors.items()
                        if surfaces is None and isinstance(name, str) and name.startswith('document-surface-'))):
            if actor is not None and actor.GetVisibility():
                self.hidden.append(actor)
                actor.SetVisibility(False)

    def show(self, row):
        if self.surfaces is not None:
            self.surfaces.sync(self.graph, end=row)
        if self.meshes is not None and any(mesh.attachment is not None for mesh in self.meshes.meshes):
            self.meshes.refresh_component_frames(self.graph, hidden_owners=self.hidden_mesh_owners(), end=row)
        self.show_solid(self.graph.solid_id_at(row))

    def show_solid(self, solid_id, *, pickable=False, mesh_filter=None, prepared_mesh=None):
        if solid_id != self.solid_id:
            mesh = prepared_mesh
            if mesh is None and solid_id is not None:
                mesh = b123d_to_pro_mesh(self.graph.results[solid_id])
            if self.actor is not None:
                self.plotter.remove_actor(self.actor, render=False)
                self.actor = None
            if mesh is not None and mesh_filter is not None:
                mesh = mesh_filter(mesh)
            if mesh is not None and mesh.n_cells:
                self.actor = self.plotter.add_mesh(mesh, color='#d1d8e2', smooth_shading=True, split_sharp_edges=False,
                                                   pickable=pickable, reset_camera=False, render=False)
            self.solid_id = solid_id
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()

    def set_face_picking(self, enabled):
        if self.actor is not None:
            self.actor.SetPickable(enabled)

    def picked_face(self, picker):
        if picker is None or self.actor is None or picker.GetActor() != self.actor:
            return None
        ids = self.actor.GetMapper().GetInput().GetCellData().GetArray('face_id')
        cell = picker.GetCellId()
        if ids is None or not 0 <= cell < ids.GetNumberOfTuples():
            return None
        return int(ids.GetValue(cell)), tuple(picker.GetPickPosition())

    def close(self):
        if self.actor is not None:
            self.plotter.remove_actor(self.actor, render=False)
            self.actor = None
        for actor in self.hidden:
            actor.SetVisibility(True)
        self.hidden.clear()
        if self.surfaces is not None:
            self.surfaces.sync(self.graph)
        if self.meshes is not None and any(mesh.attachment is not None for mesh in self.meshes.meshes):
            self.meshes.refresh_component_frames(self.manager.parametric_graph, hidden_owners=self.hidden_mesh_owners())
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
