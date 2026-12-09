"""Distinct styles need independent mapper state, not independent tessellation."""
import os
from pathlib import Path
import sys
import unittest

import vtk

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.body_coloring import COLOR_ARRAY
from UI.main.viewport_surface_style import apply_viewport_surface_style
from UI.model.viewport_actor_mirror import ViewportActorMirror


class ViewportSurfaceStyleTest(unittest.TestCase):
    def setUp(self):
        shape = vtk.vtkCubeSource()
        shape.Update()
        mesh = shape.GetOutput()
        colors = vtk.vtkUnsignedCharArray()
        colors.SetName(COLOR_ARRAY)
        colors.SetNumberOfComponents(4)
        for _ in range(mesh.GetNumberOfCells()):
            colors.InsertNextTuple4(180, 193, 214, 230)
        mesh.GetCellData().AddArray(colors)
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(mesh)
        self.mesh, self.mapper = mesh, mapper
        self.actor = vtk.vtkActor()
        self.actor.SetMapper(mapper)
        self.first = ViewportActorMirror(vtk.vtkRenderer(), independent_mappers={'main_part'})
        self.second = ViewportActorMirror(vtk.vtkRenderer(), independent_mappers={'main_part'})
        self.addCleanup(self.first.clear)
        self.addCleanup(self.second.clear)
        for pane in (self.first, self.second):
            pane.sync({'main_part': self.actor})

    def test_shaded_and_hidden_line_panes_share_mesh_but_not_mapper_or_color_state(self):
        body1, body2 = [pane.actor('main_part') for pane in (self.first, self.second)]
        self.mapper.ScalarVisibilityOff()
        apply_viewport_surface_style(body1, 'shaded', linework=False)
        apply_viewport_surface_style(body2, 'wireframe_hidden', linework=True)
        self.assertNotEqual(body1.GetMapper(), body2.GetMapper())
        self.assertNotEqual(body1.GetMapper(), self.mapper)
        self.assertEqual(body1.GetMapper().GetInput(), self.mesh)
        self.assertEqual(body2.GetMapper().GetInput(), self.mesh)
        self.assertTrue(body1.GetMapper().GetScalarVisibility())
        self.assertFalse(body2.GetMapper().GetScalarVisibility() or self.mapper.GetScalarVisibility())
        self.assertEqual(body1.GetProperty().GetRepresentationAsString(), 'Surface')
        self.assertEqual(body2.GetProperty().GetRepresentationAsString(), 'Wireframe')
        self.assertEqual(body1.GetMapper().GetArrayName(), COLOR_ARRAY)

    def test_switching_style_and_shared_mesh_updates_without_replacing_local_mapper(self):
        body = self.first.actor('main_part')
        pane_mapper = body.GetMapper()
        apply_viewport_surface_style(body, 'xray', linework=False)
        self.assertAlmostEqual(body.GetProperty().GetOpacity(), .28)
        shape = vtk.vtkConeSource()
        shape.Update()
        self.mapper.SetInputData(shape.GetOutput())
        self.assertTrue(self.first.sync({'main_part': self.actor}))
        apply_viewport_surface_style(body, 'edges', linework=False)
        self.assertEqual(body.GetMapper(), pane_mapper)
        self.assertEqual(pane_mapper.GetInput(), shape.GetOutput())
        self.assertFalse(pane_mapper.GetScalarVisibility())
        self.assertTrue(body.GetProperty().GetEdgeVisibility())

    def test_local_style_does_not_change_default_mirror_path_for_other_actors(self):
        self.first.sync({'other': self.actor})
        mirror = self.first.actor('other')
        self.assertEqual(mirror.GetMapper(), self.mapper)
        self.assertIsNone(self.first.actor('main_part'))


if __name__ == '__main__':
    unittest.main()
