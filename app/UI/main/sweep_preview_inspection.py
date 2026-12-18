"""Read-only analysis of a Sweep preview, separate from document Analysis."""
from OCP.Standard import Standard_Failure
import pyvista as pv
from vtkmodules.vtkRenderingOpenGL2 import vtkOpenGLPolyDataMapper

from UI.main.isocurve_dialog import _curve_mesh
from UI.main.surface_shader import curvature_ink, zebra_ink
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.curvature_mesh import CURVATURE, curvature_field
from UI.model.surface_analysis import CurvatureSettings
from UI.model.surface_isocurves import face_isocurves


class SweepInspection:
    def __init__(self, manager):
        self.manager = manager
        self.plotter = manager.plotter
        self.actor = self.mesh = self.source = None
        self.iso_actors = []
        self.face_index = None
        self.sampled = False
        self.mode = 'none'
        self.base_opacity = .42

    def bind(self, actor, mesh, source):
        self.clear()
        mapper = vtkOpenGLPolyDataMapper()
        mapper.SetInputData(mesh)
        mapper.ScalarVisibilityOff()
        actor.SetMapper(mapper)
        self.actor, self.mesh, self.source = actor, mesh, source
        self.base_opacity = actor.GetProperty().GetOpacity()

    def _remove_lines(self):
        for actor in self.iso_actors:
            self.plotter.remove_actor(actor, render=False)
        self.iso_actors.clear()

    def _reset_actor(self):
        if self.actor is None:
            return
        shader = self.actor.GetShaderProperty()
        shader.ClearAllShaderReplacements()
        shader.GetFragmentCustomUniforms().RemoveAllUniforms()
        mapper = self.actor.GetMapper()
        mapper.RemoveVertexAttributeMapping('inspectNormalMC')
        mapper.RemoveVertexAttributeMapping('inspectCurvatureMC')
        self.actor.GetProperty().SetOpacity(self.base_opacity)
        self.actor.SetPickable(False)

    def clear(self):
        self._remove_lines()
        self._reset_actor()
        self.actor = self.mesh = self.source = None
        self.face_index = None
        self.sampled = False
        self.mode = 'none'

    def update(self, mode, *, detail=4, curvature_mode='gaussian', curvature_limit=.04):
        self._remove_lines()
        self._reset_actor()
        self.mode = mode
        if self.actor is None or self.source is None or mode == 'none':
            return ''
        if mode == 'zebra':
            zebra_ink(self.actor, repeats=detail)
            self.actor.GetProperty().SetOpacity(1.)
            return 'Zebra stripes are shown only on the preview.'
        if mode == 'curvature':
            if not self.sampled:
                uv_mesh = b123d_to_pro_mesh(self.source, capture_parameters=True)
                field = curvature_field(self.source, uv_mesh)
                if field.shape != (uv_mesh.n_points, 4) or not any(field[:, 3]):
                    return 'No reliable CAD curvature samples are available on this preview.'
                uv_mesh.point_data[CURVATURE] = field
                self.actor.GetMapper().SetInputData(uv_mesh)
                self.mesh = uv_mesh
                self.sampled = True
            settings = CurvatureSettings(mode=curvature_mode, limit=curvature_limit)
            curvature_ink(self.actor, settings)
            self.actor.GetProperty().SetOpacity(1.)
            return 'Curvature is sampled from the native surfaces, not from mesh angles.'
        if mode != 'isocurves':
            raise ValueError('Choose a supported Sweep analysis.')
        self.actor.SetPickable(True)
        self.actor.GetProperty().SetOpacity(1.)
        if self.face_index is None:
            return 'Click a supported planar, cylindrical, conical, or toroidal face of the preview.'
        try:
            face = self.source.faces()[self.face_index]
            curves = face_isocurves(face, detail, detail)
        except (ValueError, RuntimeError, Standard_Failure, IndexError) as exc:
            return str(exc)
        for group, color in ((curves.constant_u, '#5abcfb'), (curves.constant_v, '#ffb04e')):
            if not group:
                continue
            actor = self.plotter.add_mesh(pv.wrap(_curve_mesh(group)), color=color, line_width=2.,
                                          lighting=False, pickable=False, reset_camera=False, render=False)
            actor.UseBoundsOff()
            mapper = actor.GetMapper()
            mapper.SetResolveCoincidentTopologyToPolygonOffset()
            mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-2., -512.)
            self.iso_actors.append(actor)
        return 'Constant U in blue and constant V in orange.'

    def pick_face(self):
        if self.mode != 'isocurves' or self.actor is None:
            return False
        picker = self.manager._pick_actor([self.actor], tolerance=.004)
        if picker is None or picker.GetActor() != self.actor:
            return False
        index = picker.GetCellId()
        face_ids = self.mesh.cell_data.get('face_id')
        if face_ids is None or not 0 <= index < len(face_ids):
            return False
        candidate = int(face_ids[index])
        if not 0 <= candidate < len(self.source.faces()):
            return False
        self.face_index = candidate
        return True
