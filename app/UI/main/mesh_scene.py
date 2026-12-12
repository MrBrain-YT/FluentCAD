"""Viewport actors for document meshes, kept out of solid selection/operations."""

from dataclasses import replace

import numpy as np
import pyvista as pv

from UI.model.document_mesh import mesh_document
from UI.model.mesh_diagnostics import diagnose_mesh


_FACE_GROUP_PALETTE = np.asarray([
    (121, 177, 229), (239, 157, 125), (136, 194, 149), (190, 160, 224),
    (219, 180, 103), (104, 189, 192), (224, 133, 171), (163, 187, 108),
    (174, 178, 221), (209, 157, 109), (125, 195, 175), (214, 172, 208),
], dtype=np.uint8)


class MeshScene:
    def __init__(self, plotter):
        self.plotter = plotter
        self.meshes = ()
        self.actors = {}
        self._reports = {}

    def install(self, meshes):
        meshes = mesh_document(meshes)
        previous = {item.identity: item for item in self.meshes}
        wanted = {item.identity for item in meshes}
        for key in previous.keys() - wanted:
            self.plotter.remove_actor(self.actors.pop(key), render=False)
            self._reports.pop(key, None)
        for mesh in meshes:
            key = mesh.identity
            old = previous.get(key)
            changed_geometry = old is None or old.geometry is not mesh.geometry
            if changed_geometry or old.face_groups != mesh.face_groups:
                if changed_geometry:
                    self._reports.pop(key, None)
                faces = mesh.geometry.faces
                cells = np.empty((len(faces), 4), dtype=np.int64)
                cells[:, 0], cells[:, 1:] = 3, faces
                # A shallow VTK point view must not make the immutable
                # document bytes writable via a NumPy/VTK alias.
                data = pv.PolyData(mesh.geometry.points.copy(), cells)
                style = {'color': '#92bba8'}
                if mesh.face_groups:
                    data.cell_data['FaceGroupColor'] = _FACE_GROUP_PALETTE[mesh.group_labels % len(_FACE_GROUP_PALETTE)]
                    style = {'scalars': 'FaceGroupColor', 'preference': 'cell', 'rgb': True, 'show_scalar_bar': False}
                self.actors[key] = self.plotter.add_mesh(
                    data, name=f'document-mesh-{key}', pickable=False, reset_camera=False, render=False, **style)
            self.actors[key].SetVisibility(mesh.visible)
        self.meshes = meshes

    def append(self, mesh):
        self.install((*self.meshes, mesh))

    def remove(self, identity):
        self.install(mesh for mesh in self.meshes if mesh.identity != identity)

    def find(self, identity):
        return next((item for item in self.meshes if item.identity == identity), None)

    def inspect(self, identity):
        mesh = self.find(identity)
        if mesh is None:
            return None
        if identity not in self._reports:
            self._reports[identity] = diagnose_mesh(mesh.geometry)
        return mesh, self._reports[identity]

    def set_visible(self, identity, visible):
        mesh = self.find(identity)
        if mesh is None or visible == mesh.visible:
            return False
        self.actors[identity].SetVisibility(visible)
        self.meshes = tuple(replace(item, visible=visible) if item.identity == identity else item
                            for item in self.meshes)
        return True
