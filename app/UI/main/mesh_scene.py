"""Viewport actors for document meshes, kept out of solid selection/operations."""

from dataclasses import replace

import numpy as np
import pyvista as pv
from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.vtkCommonDataModel import vtkPlane
from vtkmodules.vtkRenderingCore import vtkCellPicker

from UI.model.document_mesh import mesh_document
from UI.model.mesh_diagnostics import diagnose_mesh


_FACE_GROUP_PALETTE = np.asarray([
    (121, 177, 229), (239, 157, 125), (136, 194, 149), (190, 160, 224),
    (219, 180, 103), (104, 189, 192), (224, 133, 171), (163, 187, 108),
    (174, 178, 221), (209, 157, 109), (125, 195, 175), (214, 172, 208),
], dtype=np.uint8)


def face_group_color(index):
    return _FACE_GROUP_PALETTE[index % len(_FACE_GROUP_PALETTE)]


class MeshScene:
    def __init__(self, plotter):
        self.plotter = plotter
        self.meshes = ()
        self.actors = {}
        self._reports = {}
        self._section_preview = None
        self._section_preview_source = None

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

    def pick_face_group(self, identity, display_position):
        """Pick a visible group on this command's mesh, without enabling CAD selection."""
        mesh = self.find(identity)
        actor = self.actors.get(identity)
        if mesh is None or actor is None or not actor.GetVisibility() or not mesh.face_groups:
            return None
        previous = actor.GetPickable()
        try:
            actor.SetPickable(True)
            picker = vtkCellPicker()
            picker.SetTolerance(.0005)
            # Use the same renderer and event pixels as native CAD picking;
            # retain other visible pickable actors so they can occlude this mesh.
            x, y = display_position
            if not picker.Pick(float(x), float(y), 0., self.plotter.renderer):
                return None
            cell = picker.GetCellId()
            if picker.GetActor() != actor or not 0 <= cell < mesh.geometry.triangle_count:
                return None
            return int(mesh.group_labels[cell])
        finally:
            actor.SetPickable(previous)

    def preview_face_groups(self, identity, selected):
        mesh = self.find(identity)
        actor = self.actors.get(identity)
        if mesh is None or actor is None or not mesh.face_groups:
            return
        data = actor.GetMapper().GetInput()
        field = data.GetCellData().GetArray('FaceGroupColor')
        if field is None:
            return
        ids = mesh.group_labels
        colors = vtk_to_numpy(field)
        colors[:] = _FACE_GROUP_PALETTE[ids % len(_FACE_GROUP_PALETTE)]
        if selected:
            highlight = np.zeros(mesh.group_count, dtype=bool)
            highlight[list(selected)] = True
            marked = highlight[ids]
            colors[~marked] = colors[~marked] // 2 + 42
            colors[marked] = (255, 215, 83)
        field.Modified()
        data.GetCellData().Modified()
        self.plotter.render()

    def preview_section(self, paths, identity=None, origin=None, normal=None):
        """Show world-space contour polylines without picking or changing camera bounds."""
        actor = self._section_preview
        restore = self._section_preview_source
        if not paths and actor is None and restore is None:
            return
        if restore is not None:
            mapper, plane = restore
            mapper.RemoveClippingPlane(plane)
            self._section_preview_source = None
        if actor is not None:
            self.plotter.remove_actor(actor, reset_camera=False, render=False)
            self._section_preview = None
        if paths:
            points = np.concatenate(paths)
            start = 0
            cells = []
            for path in paths:
                end = start + len(path)
                cells.append(np.r_[len(path), np.arange(start, end, dtype=np.int64)])
                start = end
            poly = pv.PolyData(points, lines=np.concatenate(cells))
            actor = self.plotter.add_mesh(
                poly, name='mesh-section-contour-preview', color='#f08d30', lighting=False,
                line_width=4, render_lines_as_tubes=True, pickable=False, reset_camera=False, render=False)
            actor.SetUseBounds(False)
            mapper = actor.GetMapper()
            mapper.SetResolveCoincidentTopologyToPolygonOffset()
            mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-2., -8.)
            self._section_preview = actor
            source = self.actors.get(identity)
            if source is not None:
                # Hide the viewer-facing half of only this actor for the preview.
                # A mapper clip leaves the source points, materials and filters intact.
                clip = vtkPlane()
                direction = np.asarray(normal)
                camera = self.plotter.camera
                towards_viewer = (-np.asarray(camera.GetDirectionOfProjection())
                                  if camera.GetParallelProjection() else np.asarray(camera.GetPosition()) - origin)
                if np.dot(towards_viewer, direction) > 0.:
                    direction = -direction
                clip.SetOrigin(*origin)
                clip.SetNormal(*direction)
                mapper = source.GetMapper()
                mapper.AddClippingPlane(clip)
                self._section_preview_source = (mapper, clip)
        self.plotter.render()

    def set_visible(self, identity, visible):
        mesh = self.find(identity)
        if mesh is None or visible == mesh.visible:
            return False
        self.actors[identity].SetVisibility(visible)
        self.meshes = tuple(replace(item, visible=visible) if item.identity == identity else item
                            for item in self.meshes)
        return True
