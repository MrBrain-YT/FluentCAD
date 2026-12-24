"""Viewport actors for document meshes, kept out of solid selection/operations."""

from contextlib import contextmanager
from dataclasses import replace
from uuid import uuid4

import numpy as np
import pyvista as pv
from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.vtkCommonDataModel import vtkPlane
from vtkmodules.vtkCommonMath import vtkMatrix4x4
from vtkmodules.vtkRenderingCore import vtkCamera, vtkCellPicker, vtkProp, vtkRenderer

from UI.model.document_mesh import mesh_document
from UI.model.mesh_boundary_query import MeshDisplayWitness
from UI.model.mesh_component_document import MeshComponentFrames, mesh_presentation, project_mesh
from UI.model.mesh_edit_history import MeshEditHistory
from UI.model.mesh_diagnostics import diagnose_mesh
from UI.model.mesh_group_inspection import INTERFACE, NONMANIFOLD, OPEN, WINDING


_FACE_GROUP_PALETTE = np.asarray([
    (121, 177, 229), (239, 157, 125), (136, 194, 149), (190, 160, 224),
    (219, 180, 103), (104, 189, 192), (224, 133, 171), (163, 187, 108),
    (174, 178, 221), (209, 157, 109), (125, 195, 175), (214, 172, 208),
], dtype=np.uint8)


def face_group_color(index):
    return _FACE_GROUP_PALETTE[index % len(_FACE_GROUP_PALETTE)]


_PRESERVE_SCOPE = object()


class MeshSceneUpdateError(RuntimeError):
    """The mesh scene rejected a change before a complete publication."""


def _mesh_actor_name(identity):
    return f'document-mesh-{identity}'


def _stage_mesh_actor(mesh, *, group_colors=True):
    faces = mesh.geometry.faces
    cells = np.empty((len(faces), 4), dtype=np.int64)
    cells[:, 0], cells[:, 1:] = 3, faces
    # A shallow VTK point view must not make immutable document bytes
    # writable via a NumPy/VTK alias.
    data = pv.PolyData(mesh.geometry.points.copy(), cells)
    mapper = pv.DataSetMapper(dataset=data)
    actor = pv.Actor(mapper=mapper)
    actor.prop.color = '#92bba8'
    if mesh.face_groups:
        data.cell_data['FaceGroupColor'] = _FACE_GROUP_PALETTE[mesh.group_labels % len(_FACE_GROUP_PALETTE)]
        mapper.SetScalarModeToUseCellFieldData()
        mapper.SelectColorArray('FaceGroupColor')
        mapper.SetColorModeToDirectScalars()
    mapper.SetScalarVisibility(bool(mesh.face_groups and group_colors))
    actor.SetVisibility(False)
    actor.SetPickable(False)
    return actor


def apply_mesh_actor_matrix(actor, values):
    matrix = None
    if values is not None:
        matrix = vtkMatrix4x4()
        matrix.DeepCopy(values)
    actor.SetUserMatrix(matrix)


class MeshScene:
    def __init__(self, plotter):
        self.plotter = plotter
        self.show_face_groups = True
        self._group_outline_actors = ()
        self.meshes = ()
        self.history = MeshEditHistory()
        self.actors = {}
        self._reports = {}
        self._presentations = {}
        self._frame_scope = None
        self._frame_source = ()
        self._hidden_owners = frozenset()
        self._updating = False
        self._section_preview = None
        self._section_preview_source = None
        self._section_fit_actors = ()

    def install(self, meshes, *, display=None, frames=_PRESERVE_SCOPE, hidden_owners=_PRESERVE_SCOPE):
        """Install one complete mesh batch; optionally render inside the transaction.

        Browser row/selection publication is deliberately a separate caller
        responsibility. No mesh has a PyVista scalar bar or label; their
        retained native props therefore require no separate registry teardown.
        """
        if self._updating:
            raise MeshSceneUpdateError('Another mesh scene update is in progress.')
        self._updating = True
        try:
            if frames is _PRESERVE_SCOPE:
                frames = self._frame_scope
            if hidden_owners is _PRESERVE_SCOPE:
                hidden_owners = self._hidden_owners
            self._install(mesh_document(meshes), display, frames, frozenset(hidden_owners))
        finally:
            self._updating = False

    def _install(self, meshes, display, frames, hidden_owners):
        renderer = self.plotter.renderer
        before = (self.meshes, self.actors, self._reports, self._presentations,
                  self._frame_scope, self._hidden_owners)
        previous = {mesh.identity: mesh for mesh in self.meshes}
        wanted = {mesh.identity: mesh for mesh in meshes}
        proposals = {}
        for key, mesh in wanted.items():
            prior = previous.get(key)
            reusable = (frames is self._frame_scope and hidden_owners == self._hidden_owners and prior is not None
                        and prior.geometry is mesh.geometry and prior.attachment == mesh.attachment
                        and prior.visible == mesh.visible)
            proposals[key] = (self._presentations[key] if reusable
                              else mesh_presentation(mesh, frames, hidden_owners=hidden_owners))
        canonical = renderer.actors
        if any(canonical.get(_mesh_actor_name(key)) is not actor for key, actor in self.actors.items()):
            raise MeshSceneUpdateError('The mesh actor registry changed outside the scene.')
        if any(_mesh_actor_name(key) in canonical and key not in self.actors for key in wanted):
            raise MeshSceneUpdateError('A mesh actor name is already in use.')

        replacements = {key for key, mesh in wanted.items()
                        if key not in previous or previous[key].geometry is not mesh.geometry
                        or previous[key].face_groups != mesh.face_groups}
        removed = (self.actors.keys() - wanted.keys()) | (self.actors.keys() & replacements)
        retained = {key: actor for key, actor in self.actors.items() if key not in removed}
        changed_visibility = {key for key, actor in retained.items()
                              if bool(actor.GetVisibility()) != proposals[key].visible}
        changed_placement = {key for key in retained if proposals[key].matrix != self._presentations[key].matrix}
        old_props = {key: (self.actors[key].name, self.actors[key].GetVisibility(), self.actors[key].GetUserMatrix())
                     for key in removed | changed_visibility | changed_placement}
        old_camera = renderer.GetActiveCamera()
        camera_copy = vtkCamera()
        camera_copy.DeepCopy(old_camera)
        old_camera_set = renderer.camera_set
        pending = {}
        stamp = uuid4().hex
        rendered = False
        try:
            for key, mesh in wanted.items():
                if key not in replacements:
                    continue
                actor = _stage_mesh_actor(mesh, group_colors=self.show_face_groups)
                pending[key] = actor  # remember the prop even if add raises after registration
                prior = self.actors.get(key)
                self.plotter.add_actor(actor, name=f'mesh-scene-transaction-stage-{stamp}-{key}', render=False,
                                       reset_camera=False, remove_existing_actor=False,
                                       pickable=False if prior is None else bool(prior.GetPickable()))
                if not renderer.HasViewProp(actor):
                    raise MeshSceneUpdateError('The renderer did not attach a mesh actor.')
            # Keep all old registered props until every draw callback can
            # succeed. Only hide and temporarily rename superseded props.
            # We can then roll back without recreating a mesh, repicking it,
            # re-applying scalar colors, or changing renderer prop order.
            for key in removed:
                actor = self.actors[key]
                actor.SetVisibility(False)
                actor.name = f'mesh-scene-transaction-retired-{stamp}-{key}'
            for key, actor in pending.items():
                actor.name = _mesh_actor_name(key)
                apply_mesh_actor_matrix(actor, proposals[key].matrix)
                actor.SetVisibility(proposals[key].visible)
            for key in changed_placement:
                apply_mesh_actor_matrix(retained[key], proposals[key].matrix)
            for key in changed_visibility:
                retained[key].SetVisibility(proposals[key].visible)
            self.meshes = meshes
            self._presentations = proposals
            self._frame_scope, self._hidden_owners = frames, hidden_owners
            self.actors = {key: (pending[key] if key in pending else retained[key]) for key in wanted}
            self._reports = {key: value for key, value in self._reports.items()
                             if key in wanted and previous[key].geometry is wanted[key].geometry}
            if display is not None:
                rendered = True
                display()
        except Exception as exc:
            (self.meshes, self.actors, self._reports, self._presentations,
             self._frame_scope, self._hidden_owners) = before
            for actor in pending.values():
                if renderer.HasViewProp(actor):
                    vtkRenderer.RemoveViewProp(renderer, actor)
            for key, (name, visible, matrix) in old_props.items():
                actor = self.actors[key]
                actor.name = name
                vtkProp.SetVisibility(actor, visible)
                actor.SetUserMatrix(matrix)
            if renderer.GetActiveCamera() is not old_camera:
                renderer.SetActiveCamera(old_camera)
            old_camera.DeepCopy(camera_copy)
            renderer.camera_set = old_camera_set
            if rendered:
                # The failed callback may already have painted or mirrored a
                # candidate frame. Redraw the restored props without invoking
                # the failed Python display callback a second time.
                try:
                    self.plotter.ren_win.Render()
                except Exception:
                    pass  # the native renderer may be unavailable; model/props are restored
            raise MeshSceneUpdateError(f'Mesh scene update rejected: {exc}') from exc
        # The only operation left removes hidden, superseded props by
        # handle through VTK. No Python render/add/remove hook remains.
        for key in removed:
            vtkRenderer.RemoveViewProp(renderer, before[1][key])

    def refresh_component_frames(self, graph, *, hidden_owners=(), end=None, display=None):
        """Reposition live owned meshes without editing the saved triangle bytes."""
        source = (graph, getattr(graph, 'results', None), end)
        hidden = frozenset(hidden_owners)
        current = (len(self._frame_source) == 3 and source[0] is self._frame_source[0]
                   and source[1] is self._frame_source[1] and end == self._frame_source[2])
        if current and hidden == self._hidden_owners:
            return False
        frames = self._frame_scope if current else MeshComponentFrames(graph, end=end)
        has_owners = any(mesh.attachment is not None for mesh in self.meshes)
        if has_owners:
            self.install(self.meshes, display=display, frames=frames, hidden_owners=hidden)
        else:
            self._frame_scope, self._hidden_owners = frames, hidden
        self._frame_source = source
        return has_owners

    def selection_source(self, identity):
        mesh = self.find(identity)
        actor = self.actors.get(identity)
        display = self.presentation(identity)
        if (mesh is None or actor is None or display is None or not display.visible or not actor.GetVisibility()
                or self.plotter.renderer.actors.get(_mesh_actor_name(identity)) is not actor):
            return None
        mapper = actor.GetMapper()
        dataset = mapper.GetInput()
        if (dataset is None or dataset.GetNumberOfCells() != mesh.geometry.triangle_count
                or dataset.GetNumberOfPoints() != mesh.geometry.point_count or mapper.GetNumberOfClippingPlanes() != 0):
            return None
        matrix = actor.GetMatrix()
        values = tuple(matrix.GetElement(r, c) for r in range(4) for c in range(4))
        expected = display.matrix if display.matrix is not None else tuple(np.eye(4).ravel())
        if not np.allclose(values, expected, rtol=0., atol=1.e-10):
            # A move preview has intentionally not changed document geometry.
            return None
        return MeshDisplayWitness(mesh, actor, dataset, dataset.GetMTime(), values)

    @property
    def in_component_history(self):
        return bool(self._frame_source and self._frame_source[2] is not None)

    def selection_sources(self):
        return tuple(source for mesh in self.meshes if (source := self.selection_source(mesh.identity)) is not None)

    def validate_authored_placement(self, mesh):
        pose = mesh_presentation(mesh, self._frame_scope, hidden_owners=self._hidden_owners)
        if pose.issue is not None:
            raise MeshSceneUpdateError(pose.issue)
        return pose

    def presentation(self, identity):
        return self._presentations.get(identity)

    def mesh_projection(self, identity):
        """Capture a world edit input and an explicit inverse for its result."""
        mesh = self.find(identity)
        if mesh is None:
            return None
        return project_mesh(mesh, self._frame_scope, hidden_owners=self._hidden_owners)

    def append(self, mesh, *, display=None):
        self.install((*self.meshes, mesh), display=display)

    def remove(self, identity, *, display=None):
        self.install((mesh for mesh in self.meshes if mesh.identity != identity), display=display)

    def find(self, identity):
        return next((item for item in self.meshes if item.identity == identity), None)

    def inspect(self, identity):
        mesh = self.find(identity)
        if mesh is None:
            return None
        if mesh.attachment is not None:
            # Properties report current world bounds, not an earlier pose.
            world = self.mesh_projection(identity).world_edit_input()
            return world, diagnose_mesh(world.geometry)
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

    def set_face_group_display(self, visible):
        """Switch the baseline display without replacing mesh actors or document data."""
        visible = bool(visible)
        if self.show_face_groups == visible:
            return False
        affected = [(self.actors[mesh.identity].GetMapper(),
                     self.actors[mesh.identity].GetMapper().GetScalarVisibility())
                    for mesh in self.meshes if mesh.face_groups]
        before = self.show_face_groups
        try:
            self.show_face_groups = visible
            for mapper, _ in affected:
                mapper.SetScalarVisibility(visible)
            self.plotter.render()
        except Exception as exc:
            self.show_face_groups = before
            for mapper, previous in affected:
                mapper.SetScalarVisibility(previous)
            raise MeshSceneUpdateError(f'Mesh face group display rejected: {exc}') from exc
        return True

    def preview_face_groups(self, identity, selected, *, render=True):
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
        actor.GetMapper().SetScalarVisibility(bool(selected) or self.show_face_groups)
        if render:
            self.plotter.render()

    def show_group_outline(self, mesh=None, outline=None):
        """Replace transient non-pickable lines without touching the source actor."""
        self.clear_group_outline()
        original = self.actors.get(mesh.identity) if mesh is not None else None
        if (mesh is None or outline is None or self.find(mesh.identity) is not mesh
                or original is None or not original.GetVisibility()):
            self.plotter.render()
            return
        edges, flags = outline
        faults = (flags & (NONMANIFOLD | WINDING)) != 0
        try:
            for mask, color in ((~faults & ((flags & OPEN) != 0), '#ffbd52'),
                                (~faults & ((flags & INTERFACE) != 0), '#57dfff'),
                                (faults, '#ff6a72')):
                segments = mesh.geometry.points[edges[mask]].reshape(-1, 3)
                if not len(segments):
                    continue
                cells = np.arange(len(segments), dtype=np.int64).reshape(-1, 2)
                lines = np.column_stack((np.full(len(cells), 2, dtype=np.int64), cells)).ravel()
                mapper = pv.DataSetMapper(dataset=pv.PolyData(segments, lines=lines))
                mapper.SetResolveCoincidentTopologyToPolygonOffset()
                mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-1., -3.)
                actor = pv.Actor(mapper=mapper)
                actor.SetUserMatrix(original.GetUserMatrix())
                actor.prop.color = color
                actor.prop.line_width = 4.
                actor.prop.lighting = False
                actor.SetUseBounds(False)
                self._group_outline_actors += (actor,)
                self.plotter.add_actor(actor, name='mesh-group-outline-' + uuid4().hex,
                                       pickable=False, render=False, reset_camera=False, remove_existing_actor=False)
            self.plotter.render()
        except Exception:
            self.clear_group_outline()
            raise

    def clear_group_outline(self):
        renderer = self.plotter.renderer
        for actor in self._group_outline_actors:
            if renderer.HasViewProp(actor):
                vtkRenderer.RemoveViewProp(renderer, actor)
        self._group_outline_actors = ()

    @contextmanager
    def review_group_result(self, source, geometry, labels, group, *, other_sources=(), world=False, cap_start=None, affected_cells=()):
        """Show the candidate privately in place of its unchanged source meshes."""
        witnesses = []
        for mesh in (source, *other_sources):
            original = self.actors.get(mesh.identity)
            if original is None or self.find(mesh.identity) is not mesh:
                raise MeshSceneUpdateError('The source mesh or document changed.')
            witnesses.append((mesh, original, original.GetVisibility()))
        candidate = replace(source, geometry=geometry, face_groups=labels, visible=True)
        preview = _stage_mesh_actor(candidate)
        if not world:
            preview.SetUserMatrix(witnesses[0][1].GetUserMatrix())
        if group is not None:
            field = preview.GetMapper().GetInput().GetCellData().GetArray('FaceGroupColor')
            colors = vtk_to_numpy(field)
            selected = candidate.group_labels == group
            colors[selected] = (255, 215, 83)
            colors[~selected] = colors[~selected] // 2 + 42
            field.Modified()
        if cap_start is not None or affected_cells:
            data=preview.GetMapper().GetInput()
            count=data.GetNumberOfCells()
            if cap_start is not None:
                if not 0<cap_start<count:
                    raise ValueError('The replacement mesh patch is unavailable.')
                patch=slice(cap_start,None)
            else:
                patch=np.asarray(affected_cells,dtype=np.intp)
                if np.any((patch<0)|(patch>=count)):
                    raise ValueError('The selected mesh patch is unavailable.')
            colors=np.empty((count,3),dtype=np.uint8)
            colors[:]=(99,134,126)
            colors[patch]=(255,215,83)
            data.cell_data['ReplacementPatchColor']=colors
            mapper=preview.GetMapper()
            mapper.SetScalarModeToUseCellFieldData()
            mapper.SelectColorArray('ReplacementPatchColor')
            mapper.SetColorModeToDirectScalars()
            mapper.SetScalarVisibility(True)
        preview.GetProperty().SetEdgeVisibility(True)
        preview.SetUseBounds(False)
        renderer = self.plotter.renderer
        try:
            self.plotter.add_actor(preview, name='mesh-group-review-' + uuid4().hex,
                                  pickable=False, reset_camera=False, render=False, remove_existing_actor=False)
            if not renderer.HasViewProp(preview):
                raise MeshSceneUpdateError('The renderer did not attach the mesh preview.')
            preview.SetVisibility(True)
            for _, original, _ in witnesses:
                original.SetVisibility(False)
            self.plotter.render()
            yield
        finally:
            if renderer.HasViewProp(preview):
                vtkRenderer.RemoveViewProp(renderer, preview)
            for mesh, original, visible in witnesses:
                if self.find(mesh.identity) is mesh and self.actors.get(mesh.identity) is original:
                    original.SetVisibility(visible)
            self.plotter.render()

    @staticmethod
    def _section_polylines(paths):
        points = np.concatenate(paths)
        start = 0
        cells = []
        for path in paths:
            end = start + len(path)
            cells.append(np.r_[len(path), np.arange(start, end, dtype=np.int64)])
            start = end
        return pv.PolyData(points, lines=np.concatenate(cells))

    def preview_section_fits(self, saved=(), draft=(), *, render=True):
        """Overlay native-curve samples only; no source actor or pick changes."""
        if not (saved or draft or self._section_fit_actors):
            return
        for actor in self._section_fit_actors:
            self.plotter.remove_actor(actor, reset_camera=False, render=False)
        actors = []
        try:
            for name, paths, color in (('saved', saved, '#59d078'), ('draft', draft, '#44cde3')):
                if not paths:
                    continue
                actor = self.plotter.add_mesh(self._section_polylines(paths), name=f'mesh-section-fit-{name}',
                                              color=color, lighting=False, line_width=3, render_lines_as_tubes=True,
                                              pickable=False, reset_camera=False, render=False)
                actors.append(actor)
                actor.SetUseBounds(False)
                mapper = actor.GetMapper()
                mapper.SetResolveCoincidentTopologyToPolygonOffset()
                mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-3., -15.)
        finally:
            self._section_fit_actors = tuple(actors)
        if render:
            self.plotter.render()

    def preview_section(self, paths, identity=None, origin=None, normal=None):
        """Show world-space contour polylines without picking or changing camera bounds."""
        actor = self._section_preview
        restore = self._section_preview_source
        if not paths and actor is None and restore is None and not self._section_fit_actors:
            return
        if not paths:
            self.preview_section_fits(render=False)
        if restore is not None:
            mapper, plane = restore
            mapper.RemoveClippingPlane(plane)
            self._section_preview_source = None
        if actor is not None:
            self.plotter.remove_actor(actor, reset_camera=False, render=False)
            self._section_preview = None
        if paths:
            poly = self._section_polylines(paths)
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

    def set_visible(self, identity, visible, *, display=None):
        mesh = self.find(identity)
        if mesh is None or visible == mesh.visible:
            return False
        self.install((replace(item, visible=visible) if item.identity == identity else item
                      for item in self.meshes), display=display)
        return True
