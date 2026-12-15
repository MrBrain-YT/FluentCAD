"""Non-selectable, shader-colored views of the canonical CAD tessellation."""
import numpy as np
import pyvista as pv
from vtkmodules.vtkCommonDataModel import vtkPolyData
from vtkmodules.vtkRenderingCore import vtkActor
from vtkmodules.vtkRenderingOpenGL2 import vtkOpenGLPolyDataMapper

from UI.main.surface_shader import curvature_ink, draft_ink, zebra_ink, environment_ink, environment_model_uniforms
from UI.model.curvature_mesh import CURVATURE, curvature_field
from UI.model.surface_analysis import CurvatureSettings, DraftSettings, ZebraSettings
from UI.model.reflection_environment import EnvironmentSettings

ACTOR_NAME = 'surface_analysis_overlay'


class SurfaceOverlay:
    def __init__(self, plotter):
        self.plotter = plotter
        self.actor = None
        self.geometry = None
        self.settings = None
        self.mapper = None
        self._geometry_key = None
        self._curved = None
        self._plane = None

    def clear(self):
        if self.actor is None:
            return False
        self.plotter.remove_actor(self.actor, render=False)
        self.actor = self.geometry = self.settings = self.mapper = self._plane = None
        self._geometry_key = None
        self._curved = None
        return True

    @staticmethod
    def _subset(data, topology, body_ids):
        mesh = pv.wrap(data)
        face_ids = np.asarray(mesh.cell_data.get('face_id', []), dtype=np.intp)
        if len(face_ids) != mesh.n_cells or 'Normals' not in mesh.point_data:
            return None
        face_mask = np.isin(topology.owners, tuple(body_ids))
        for face_id, owners in topology.shared.items():
            if body_ids.intersection(owners):
                face_mask[face_id] = True
        valid = np.flatnonzero((face_ids >= 0) & (face_ids < len(face_mask)))
        cells = valid[face_mask[face_ids[valid]]]
        if not len(cells):
            return None
        if len(cells) == mesh.n_cells:
            return data
        # The subset retains original oriented normals and face IDs, with no OCC remeshing.
        return mesh.extract_cells(cells).extract_surface(algorithm='dataset_surface')

    def _install(self, geometry):
        mapper = self.mapper = vtkOpenGLPolyDataMapper()
        mapper.SetInputData(geometry)
        mapper.ScalarVisibilityOff()
        mapper.SetResolveCoincidentTopologyToPolygonOffset()
        mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-1., -3.)
        actor = self.actor = vtkActor()
        actor.SetMapper(mapper)
        actor.SetPickable(False)
        actor.SetUseBounds(False)
        self.plotter.add_actor(actor, name=ACTOR_NAME, reset_camera=False, pickable=False, render=False)

    def update(self, main, topology, body_ids, settings, section_plane=None, *, source=None):
        data = (main.GetMapper().GetInputDataObject(0, 0)
                if main is not None and main.GetVisibility() else None)
        if (not body_ids or settings is None or not isinstance(data, vtkPolyData)):
            return self.clear()
        body_ids = frozenset(body_ids)
        identity = data.GetAddressAsString(''), data.GetMeshMTime(), id(topology), body_ids
        changed = False
        if self._geometry_key != identity:
            self._curved = None
            geometry = self._subset(data, topology, body_ids)
            if geometry is None:
                return self.clear()
            self.geometry = geometry
            self._geometry_key = identity
            changed = True
        geometry = self.geometry
        if isinstance(settings, CurvatureSettings):
            if source is None:
                return self.clear()
            if self._curved is None or self._curved[0] is not source:
                mesh = pv.wrap(geometry).copy(deep=False)
                mesh.point_data[CURVATURE] = curvature_field(source, mesh)
                self._curved = source, mesh
            geometry = self._curved[1]
        if self.actor is None:
            self._install(geometry)
            changed = True
        elif self.mapper.GetInputDataObject(0, 0) != geometry:
            self.mapper.SetInputData(geometry)
            changed = True
        # A document/viewport rebuild can replace the PyVista actor collection.
        if self.plotter.actors.get(ACTOR_NAME) is not self.actor:
            self.plotter.add_actor(self.actor, name=ACTOR_NAME, reset_camera=False, pickable=False, render=False)
            changed = True
        if self._plane is not section_plane:
            if self._plane is not None:
                self.mapper.RemoveClippingPlane(self._plane)
            self._plane = section_plane
            if section_plane is not None:
                self.mapper.AddClippingPlane(section_plane)
            changed = True
        # The model actor's matrix is the authoritative placement.
        matrix = main.GetMatrix()
        if self.actor.GetUserMatrix() != matrix:
            self.actor.SetUserMatrix(matrix)
            changed = True
        if self.settings != settings:
            old = self.settings
            self.settings = settings
            self.actor.GetProperty().SetOpacity(settings.opacity)
            self.actor.SetVisibility(settings.opacity > 0.)
            if isinstance(settings, DraftSettings):
                if (not isinstance(old, DraftSettings) or
                        (old.scale, old.direction, old.quality) != (settings.scale, settings.direction, settings.quality)):
                    draft_ink(self.actor, settings.scale, settings.direction, quality=settings.quality,
                              install=not isinstance(old, DraftSettings))
            elif isinstance(settings, CurvatureSettings):
                curvature_ink(self.actor, settings, install=not isinstance(old, CurvatureSettings))
            elif isinstance(settings, EnvironmentSettings):
                environment_ink(self.actor, settings, install=not isinstance(old, EnvironmentSettings))
            elif (not isinstance(old, ZebraSettings) or
                  (old.vertical, old.angle, old.repeats, old.quality, old.locked) !=
                  (settings.vertical, settings.angle, settings.repeats, settings.quality, settings.locked)):
                zebra_ink(self.actor, vertical=settings.vertical, angle=settings.angle,
                          repeats=settings.repeats, quality=settings.quality,
                          locked=settings.locked.shader_frame() if settings.locked is not None else None,
                          install=not isinstance(old, ZebraSettings))
            changed = True
        if changed and isinstance(settings, EnvironmentSettings):
            environment_model_uniforms(self.actor)
        return changed
