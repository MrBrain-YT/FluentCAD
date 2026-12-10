"""A new renderer gets real model geometry without the cost of a new mesh."""
from pathlib import Path
import sys
import unittest

import vtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.viewport_actor_mirror import ViewportActorMirror


class ViewportActorMirrorTest(unittest.TestCase):
    def setUp(self):
        self.renderer = vtk.vtkRenderer()
        self.mirror = ViewportActorMirror(self.renderer)
        self.addCleanup(self.mirror.clear)
        self.mapper = vtk.vtkPolyDataMapper()
        self.shape = vtk.vtkCubeSource()
        self.mapper.SetInputConnection(self.shape.GetOutputPort())
        self.actor = vtk.vtkActor()
        self.actor.SetMapper(self.mapper)

    def test_props_keep_canonical_identity_and_share_mapper_only(self):
        self.actor.GetProperty().SetColor(.2, .7, .85)
        self.actor.SetPosition(2., 4., 8.)
        self.actor.RotateZ(20.)
        self.mirror.sync({'main_part': self.actor, 'ignore2d': vtk.vtkActor2D()})
        mirror = self.mirror.actor('main_part')
        self.assertIsNotNone(mirror)
        self.assertIsNone(self.mirror.actor('ignore2d'))
        self.assertNotEqual(mirror, self.actor)
        self.assertEqual(mirror.GetMapper(), self.mapper)
        self.assertNotEqual(mirror.GetProperty(), self.actor.GetProperty())
        self.assertEqual(mirror.GetProperty().GetColor(), (.2, .7, .85))
        expected, actual = self.actor.GetMatrix(), mirror.GetMatrix()
        for row in range(4):
            for col in range(4):
                self.assertAlmostEqual(expected.GetElement(row, col), actual.GetElement(row, col))
        self.actor.SetVisibility(False)
        self.actor.SetPickable(False)
        self.actor.GetProperty().SetOpacity(.2)
        self.mirror.sync({'main_part': self.actor})
        self.assertIs(self.mirror.actor('main_part'), mirror)
        self.assertFalse(mirror.GetVisibility() or mirror.GetPickable())
        self.assertAlmostEqual(mirror.GetProperty().GetOpacity(), .2)
        self.assertTrue(self.renderer.HasViewProp(mirror))

    def test_swap_inputs_and_remove_expired_canonical_names(self):
        self.mirror.sync({'main_part': self.actor})
        previous = self.mirror.actor('main_part')
        second = vtk.vtkActor()
        second.SetMapper(self.mapper)
        self.mirror.sync({'main_part': second, 'preview': self.actor})
        self.assertFalse(self.renderer.HasViewProp(previous))
        self.assertTrue(self.renderer.HasViewProp(self.mirror.actor('main_part')))
        self.assertIsNotNone(self.mirror.actor('preview'))
        other_mapper = vtk.vtkPolyDataMapper()
        other_mapper.SetInputConnection(self.shape.GetOutputPort())
        second.SetMapper(other_mapper)
        self.mirror.sync({'main_part': second})
        self.assertIsNone(self.mirror.actor('preview'))
        self.assertEqual(self.mirror.actor('main_part').GetMapper(), other_mapper)
        self.mirror.clear()
        self.assertEqual(self.renderer.GetActors().GetNumberOfItems(), 0)

    def test_picks_are_scoped_to_native_pane_and_return_original_mesh_cell_ids(self):
        window = vtk.vtkRenderWindow()
        window.SetOffScreenRendering(True)
        window.SetSize(760, 420)
        window.AddRenderer(self.renderer)
        self.addCleanup(window.RemoveRenderer, self.renderer)
        self.renderer.SetViewport(.5, 0., 1., 1.)
        self.renderer.GetActiveCamera().SetPosition(0., 0., 5.)
        self.renderer.GetActiveCamera().SetFocalPoint(0., 0., 0.)
        self.renderer.GetActiveCamera().SetParallelProjection(True)
        self.renderer.GetActiveCamera().SetParallelScale(2.)
        self.renderer.ResetCameraClippingRange()
        self.mirror.sync({'main_part': self.actor})
        target = self.mirror.pick((570, 210))
        self.assertIsNotNone(target)
        self.assertEqual(target.name, 'main_part')
        self.assertGreaterEqual(target.cell_id, 0)
        self.assertAlmostEqual(target.position[2], .5)
        self.assertIsNone(self.mirror.pick((190, 210)))
        self.actor.SetVisibility(False)
        self.mirror.sync({'main_part': self.actor})
        self.assertIsNone(self.mirror.pick((570, 210)))


if __name__ == '__main__':
    unittest.main()
