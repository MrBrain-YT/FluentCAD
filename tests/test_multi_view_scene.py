"""Real native viewport swaps keep the canonical editing scene intact."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

import vtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.multi_view_scene import MultiViewScene, read_pane_camera


class MultiViewSceneTest(unittest.TestCase):
    def setUp(self):
        window = vtk.vtkRenderWindow()
        window.SetOffScreenRendering(True)
        window.SetSize(900, 600)
        primary = vtk.vtkRenderer()
        camera = primary.GetActiveCamera()
        camera.SetPosition(10., 12., 15.)
        camera.SetFocalPoint(0., 0., 0.)
        camera.SetViewUp(0., 0., 1.)
        window.AddRenderer(primary)
        cube = vtk.vtkCubeSource()
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputConnection(cube.GetOutputPort())
        body = vtk.vtkActor()
        body.SetMapper(mapper)
        primary.AddActor(body)
        self.plotter = Mock(spec=['ren_win', 'renderer', 'actors', '_fluent_overlay_renderer'])
        self.plotter.ren_win = window
        self.plotter.renderer = primary
        self.plotter.actors = {'main_part': body}
        self.plotter._fluent_overlay_renderer = None
        self.before, self.after = Mock(), Mock()
        self.scene = MultiViewScene(self.plotter, before_activate=self.before, after_activate=self.after)
        self.camera = camera
        self.addCleanup(self.scene.close)

    def test_promoted_camera_edits_do_not_change_inactive_poses_or_canonical_scene_objects(self):
        renderer = self.plotter.renderer
        body = self.plotter.actors['main_part']
        original = read_pane_camera(self.camera)
        self.assertTrue(self.scene.set_layout('quad'))
        self.assertEqual(renderer.GetViewport(), (.5, .5, 1., 1.))
        self.assertEqual(len(self.scene.secondary), 3)
        self.assertEqual(self.plotter.ren_win.GetRenderers().GetNumberOfItems(), 4)
        self.assertTrue(self.scene.activate_at((80., 50.), (720, 480)))
        self.assertEqual(self.scene.active, 'top')
        self.assertEqual(renderer.GetViewport(), (0., .5, .5, 1.))
        self.assertIs(renderer.GetActiveCamera(), self.camera)
        self.assertIs(self.plotter.actors['main_part'], body)
        self.assertEqual(self.scene.snapshot()['poses']['model'], original)
        self.camera.SetParallelScale(12.)
        self.assertTrue(self.scene.activate('right'))
        self.assertAlmostEqual(self.scene.snapshot()['poses']['top']['scale'], 12.)
        self.assertEqual(self.scene.snapshot()['poses']['model'], original)
        self.assertFalse(self.scene.activate('right'))
        self.assertEqual(self.before.call_count, 3)
        self.assertEqual(self.after.call_count, 3)

    def test_overlay_tracks_canonical_renderer_and_leaving_restores_full_canvas(self):
        self.scene.set_layout('quad')
        overlay = vtk.vtkRenderer()
        self.plotter._fluent_overlay_renderer = overlay
        self.scene.sync()
        self.assertEqual(overlay.GetViewport(), (.5, .5, 1., 1.))
        self.scene.activate('front')
        self.assertEqual(overlay.GetViewport(), (0., 0., .5, .5))
        self.scene.set_layout('single')
        self.assertEqual(overlay.GetViewport(), (0., 0., 1., 1.))
        self.assertEqual(self.plotter.ren_win.GetRenderers().GetNumberOfItems(), 1)
        self.assertIsNone(self.scene._observer)
        self.camera.SetParallelScale(8.)
        self.scene.set_layout('quad')
        self.assertEqual(self.scene.active, 'front')
        self.assertAlmostEqual(self.camera.GetParallelScale(), 8.)

    def test_native_mirrors_follow_geometry_visibility_without_replacing_the_mesh(self):
        self.scene.set_layout('quad')
        body = self.plotter.actors['main_part']
        self.assertTrue(all(pane.mirror.actor('main_part').GetVisibility()
                            for pane in self.scene.secondary.values()))
        body.SetVisibility(False)
        self.plotter.ren_win.InvokeEvent(vtk.vtkCommand.StartEvent)
        for pane in self.scene.secondary.values():
            actor = pane.mirror.actor('main_part')
            self.assertFalse(actor.GetVisibility())
            self.assertNotEqual(actor.GetMapper(), body.GetMapper())
            self.assertEqual(actor.GetMapper().GetInput(), body.GetMapper().GetInput())
        self.plotter.actors.clear()
        self.scene.sync()
        self.assertTrue(all(pane.mirror.actor('main_part') is None for pane in self.scene.secondary.values()))

    def test_file_state_round_trip_restores_active_pane_but_blank_stays_single(self):
        self.scene.set_layout('quad')
        self.scene.activate('right')
        self.camera.SetParallelScale(5.)
        saved = self.scene.snapshot()
        self.scene.restore({})
        self.assertEqual(self.scene.layout, 'single')
        self.assertFalse(self.scene.cameras)
        self.scene.restore(saved)
        self.assertEqual(self.scene.active, 'right')
        self.assertEqual(self.scene.snapshot(), saved)
        self.assertEqual(self.plotter.renderer.GetViewport(), (.5, 0., 1., .5))

    def test_synchronize_transmits_pan_and_zoom_while_preserving_each_orientation(self):
        self.scene.set_layout('quad')
        directions = {key: pane.renderer.GetActiveCamera().GetDirectionOfProjection()
                      for key, pane in self.scene.secondary.items()}
        self.scene.set_synchronized(True)
        self.camera.SetFocalPoint(40., 12., 3.)
        self.camera.SetPosition(50., 22., 14.)
        self.camera.SetParallelProjection(True)
        self.camera.SetParallelScale(9.)
        self.scene.sync()
        for key, pane in self.scene.secondary.items():
            camera = pane.renderer.GetActiveCamera()
            self.assertEqual(camera.GetFocalPoint(), (40., 12., 3.))
            self.assertAlmostEqual(camera.GetParallelScale(), 9.)
            self.assertEqual(camera.GetDirectionOfProjection(), directions[key])
        self.assertTrue(self.scene.snapshot()['synchronized'])
        self.scene.set_synchronized(False)
        other = self.scene.secondary['top'].renderer.GetActiveCamera()
        self.camera.SetParallelScale(7.)
        self.scene.sync()
        self.assertAlmostEqual(other.GetParallelScale(), 9.)
        self.assertNotIn('synchronized', self.scene.snapshot())

    def test_validation_does_not_change_live_renderers(self):
        with self.assertRaises(ValueError):
            self.scene.set_layout('unsupported')
        self.assertEqual(self.scene.layout, 'single')
        self.assertFalse(self.scene.activate('front'))


if __name__ == '__main__':
    unittest.main()
