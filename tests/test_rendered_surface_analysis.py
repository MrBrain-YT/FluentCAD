"""Render real Draft and Zebra overlays using the native VTK camera and CAD mesh."""
import sys
import unittest
from pathlib import Path

import build123d as cad
import numpy as np
import pyvista as pv

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.body_coloring import BodyTopology
from UI.main.surface_overlay import ACTOR_NAME, SurfaceOverlay
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.multi_view_scene import MultiViewScene
from UI.model.surface_analysis import DraftSettings, StripeFrame, ZebraSettings


class SurfaceRenderingTest(unittest.TestCase):
    def setUp(self):
        plotter = self.plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        self.overlay = SurfaceOverlay(plotter)
        self.addCleanup(self.overlay.clear)
        self.model = cad.Part([cad.Sphere(4.), cad.Pos(12., 12., 0.) * cad.Box(5., 5., 5.)])
        self.topology = BodyTopology.from_part(self.model, self.model.solids())
        self.mesh = b123d_to_pro_mesh(self.model, .015, .18)
        self.main = plotter.add_mesh(self.mesh, name='main_part', color='#999999', lighting=False)
        plotter.set_background('#334658')
        plotter.camera.position = (0., -16., 10.)
        plotter.camera.focal_point = (0., 0., 0.)
        plotter.camera.up = (0., 0., 1.)
        plotter.camera.parallel_projection = True
        plotter.camera.parallel_scale = 6.
        plotter.reset_camera_clipping_range()

    def update(self, settings, body_ids=frozenset({0})):
        return self.overlay.update(self.main, self.topology, body_ids, settings)

    def test_signed_draft_changes_with_pull_and_reuses_geometry(self):
        self.plotter.camera.position = (0., -16., 0.)
        self.plotter.reset_camera_clipping_range()
        self.assertTrue(self.update(DraftSettings()))
        plotter = self.plotter
        plotter.show(auto_close=False)
        image = plotter.screenshot()
        top, bottom = image[135, 300, :3], image[285, 300, :3]
        self.assertGreater(top[1], top[0])
        self.assertGreater(bottom[0], bottom[1])
        original = self.overlay.geometry
        uniforms = self.overlay.actor.GetShaderProperty().GetFragmentCustomUniforms()
        layout_mtime = uniforms.GetUniformListMTime()
        self.assertFalse(self.update(DraftSettings()))
        self.assertTrue(self.update(DraftSettings(flipped=True, quality=False)))
        plotter.render()
        image = plotter.screenshot()
        self.assertGreater(image[135, 300, 0], image[135, 300, 1])
        self.assertIs(self.overlay.geometry, original)
        self.assertEqual(uniforms.GetUniformListMTime(), layout_mtime)
        self.update(DraftSettings(opacity=0.))
        self.assertFalse(self.overlay.actor.GetVisibility())
        self.update(DraftSettings(opacity=.5))
        self.assertTrue(self.overlay.actor.GetVisibility())
        self.assertIs(self.overlay.geometry, original)
        self.assertIs(self.main.mapper.dataset, self.mesh)
        self.assertEqual(self.main.GetProperty().GetOpacity(), 1.)
        self.assertFalse(self.overlay.actor.GetPickable())
        self.assertFalse(self.overlay.actor.GetUseBounds())

    def test_zebra_uses_native_camera_in_each_pane_and_lock_preserves_phase(self):
        plotter = self.plotter
        self.update(ZebraSettings(repeats=14))
        settings = self.overlay.settings
        plotter.show(auto_close=False)
        image = plotter.screenshot()
        self.assertGreater(np.count_nonzero(np.diff(image[220, 205:395, 0].astype(int)) > 80), 2)
        scene = MultiViewScene(plotter)
        self.addCleanup(scene.close)
        scene.set_layout('quad')
        scene.activate('right')
        self.update(ZebraSettings(repeats=14, angle=32.))
        plotter.render()
        for pane in scene.secondary.values():
            actor = pane.mirror.actor(ACTOR_NAME)
            self.assertIsNotNone(actor)
            self.assertEqual(actor.GetShaderProperty(), self.overlay.actor.GetShaderProperty())
        tiled = plotter.screenshot()
        for renderer in (plotter.renderer, *(pane.renderer for pane in scene.secondary.values())):
            renderer.SetWorldPoint(0., 0., 0., 1.)
            renderer.WorldToDisplay()
            x, y = [round(v) for v in renderer.GetDisplayPoint()[:2]]
            y = tiled.shape[0] - 1 - y
            region = tiled[y - 15:y + 16, x - 15:x + 16, 0]
            self.assertGreater(region.max(), 225, renderer.GetOrigin())
            self.assertLess(region.min(), 40, renderer.GetOrigin())

        before = self.overlay.actor.GetMapper().GetInputDataObject(0, 0)
        frame = StripeFrame.capture(plotter.camera)
        self.update(ZebraSettings(False, 11, 0.9, True, frame))
        plotter.render()
        eye = self.overlay.settings.locked.eye
        plotter.camera.azimuth += 63.
        plotter.render()
        self.assertEqual(self.overlay.settings.locked.eye, eye)
        self.assertEqual(self.overlay.actor.GetMapper().GetInputDataObject(0, 0), before)
        self.assertNotEqual(settings, self.overlay.settings)


    def test_real_custom_angles_rotate_the_gradient_and_locked_angle_survives_camera_roll(self):
        plotter = self.plotter
        plotter.camera.position = (0., -16., 0.)
        plotter.reset_camera_clipping_range()
        self.update(ZebraSettings(repeats=7, quality=True))
        plotter.show(auto_close=False)
        geometry = self.overlay.geometry
        uniforms = self.overlay.actor.GetShaderProperty().GetFragmentCustomUniforms()
        shader_layout = uniforms.GetUniformListMTime()

        def sample():
            plotter.render()
            return plotter.screenshot()[183:257, 263:337, 0].astype(float)

        def gradient(image):
            y, x = np.gradient(image)
            return np.mean(x ** 2), np.mean(y ** 2), np.corrcoef(x.ravel(), y.ravel())[0, 1]

        vertical = sample()
        vx, vy, _ = gradient(vertical)
        self.assertGreater(vx, 3. * vy)
        self.update(ZebraSettings(False, repeats=7, quality=True))
        horizontal = sample()
        hx, hy, _ = gradient(horizontal)
        self.assertGreater(hy, 3. * hx)
        self.update(ZebraSettings(angle=0., repeats=7, quality=True))
        np.testing.assert_array_equal(vertical, sample())
        self.update(ZebraSettings(angle=90., repeats=7, quality=True))
        np.testing.assert_array_equal(horizontal, sample())
        self.update(ZebraSettings(angle=45., repeats=7, quality=True))
        diagonal = sample()
        dx, dy, coefficient = gradient(diagonal)
        self.assertLess(coefficient, -.6)
        self.assertAlmostEqual(dx / dy, 1., delta=.25)
        self.update(ZebraSettings(angle=-45., repeats=7, quality=True))
        self.assertGreater(gradient(sample())[2], .6)
        self.update(ZebraSettings(angle=45., repeats=7, quality=True))
        locked = ZebraSettings(angle=45., repeats=7, quality=True, locked=StripeFrame.capture(plotter.camera))
        self.update(locked)
        np.testing.assert_allclose(sample(), diagonal, atol=1.)
        plotter.camera.Roll(90.)
        self.assertGreater(gradient(sample())[2], .6)
        self.update(ZebraSettings(angle=45., repeats=7, quality=True))
        self.assertLess(gradient(sample())[2], -.6)
        self.assertIs(self.overlay.geometry, geometry)
        self.assertEqual(uniforms.GetUniformListMTime(), shader_layout)
        self.assertIs(self.main.mapper.dataset, self.mesh)


class SurfaceWorkspaceTest(unittest.TestCase):
    def setUp(self):
        from types import SimpleNamespace
        from UI.main.model_browser import ModelBrowser
        from UI.main.surface_controller import SurfaceController
        from test_rendered_measure import RenderedMeasureTest

        RenderedMeasureTest.setUpClass()
        fixture = self.fixture = RenderedMeasureTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.addCleanup(fixture.close_active)
        layout = self.layout = fixture.layout
        self.manager = fixture.manager
        self.plotter = fixture.native
        layout.view_controls = SimpleNamespace(viewport_scene=None)
        self.browser = layout.model_browser = ModelBrowser(layout.window)
        self.browser.refresh(self.manager)
        self.controller = layout.surface_analysis = SurfaceController(layout)
        layout.update_tool_state.side_effect = self.controller.refresh
        self.browser.command_requested.connect(layout.run_browser_command)
        self.addCleanup(self.controller.overlay.clear)
        self.plotter.show(auto_close=False)

    def test_command_first_draft_body_and_planar_canvas_direction(self):
        before = self.manager.project_selection.keys()
        graph = self.manager.parametric_graph
        main = self.plotter.actors['main_part']
        original = self.plotter.screenshot().copy()
        self.assertTrue(self.layout.inspect_solid_analysis('draft'))
        dialog = self.layout.active_operation_dialog
        self.assertEqual(dialog.chosen, set())
        self.fixture.move((0., 0., 1.5))
        self.manager._on_click()
        self.assertEqual(dialog.chosen, {0})
        dialog.pick_direction.click()
        self.layout.cancel_selection()
        self.assertIs(self.layout.active_operation_dialog, dialog)
        self.assertFalse(dialog.pick_direction.isChecked())
        dialog.pick_direction.click()
        self.manager._on_click()
        self.assertFalse(dialog.pick_direction.isChecked())
        np.testing.assert_allclose(dialog.pull, (0., 0., 1.))
        dialog.flip.setChecked(True)
        dialog.low.setValue(-25.)
        dialog.high.setValue(20.)
        dialog.opacity.setValue(64)
        dialog.flush()
        self.assertIsNotNone(self.controller.overlay.actor)
        self.assertFalse(np.array_equal(self.plotter.screenshot(), original))
        dialog.accept()
        book = self.controller.book
        self.assertIsNone(book.active)
        analysis, = book.entries
        self.assertEqual(analysis.settings.scale.low, -25.)
        self.assertEqual(analysis.settings.opacity, .64)
        np.testing.assert_allclose(analysis.settings.direction, (0., 0., -1.))
        self.assertIsNone(self.controller.overlay.actor)
        self.assertNotIn('surface_analysis_overlay', self.plotter.actors)
        self.assertIs(self.plotter.actors['main_part'], main)
        np.testing.assert_array_equal(self.plotter.screenshot(), original)
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertEqual(self.manager.graph_undo, [])
        self.assertEqual(self.manager.project_selection.keys(), before)

    def test_zebra_uses_preselection_browser_controls_and_cancel(self):
        from PySide6 import QtCore

        self.manager.project_selection.select({('body', 0)})
        before = self.manager.project_selection.keys()
        graph = self.manager.parametric_graph
        undo = self.manager.graph_undo.copy()
        self.assertTrue(self.layout.inspect_solid_analysis('zebra'))
        dialog = self.layout.active_operation_dialog
        self.assertEqual(dialog.chosen, {0})
        dialog.clear_selection()
        self.browser.object_rows['body', 0].setSelected(True)
        self.assertEqual(dialog.chosen, {0})
        self.assertFalse(dialog.stripe_angle.isEnabled())
        dialog.stripes.setCurrentIndex(dialog.stripes.findData('angle'))
        self.assertTrue(dialog.stripe_angle.isEnabled())
        dialog.stripe_angle.setValue(33.25)
        dialog.lock.setChecked(True)
        dialog.repeats.setValue(38)
        dialog.accept()
        book = self.controller.book
        self.assertIsNone(book.active)
        entry, = book.entries
        self.assertIsNone(self.controller.overlay.actor)
        self.assertIsNotNone(entry.settings.locked)
        self.assertEqual(entry.settings.repeats, 38)
        self.assertEqual(entry.settings.angle, 33.25)
        row = self.browser._surface_rows[entry.identity]
        self.assertEqual(row.checkState(0), QtCore.Qt.Unchecked)
        row.setCheckState(0, QtCore.Qt.Checked)
        self.assertIsNotNone(self.controller.overlay.actor)
        self.assertTrue(self.controller.edit(entry.identity))
        dialog = self.layout.active_operation_dialog
        self.assertEqual(dialog.stripes.currentData(), 'angle')
        self.assertEqual(dialog.stripe_angle.value(), 33.25)
        dialog.stripe_angle.setValue(-18.)
        dialog.repeats.setValue(22)
        dialog.flush()
        self.assertEqual(self.controller.overlay.settings.angle, -18.)
        self.assertEqual(self.controller.overlay.settings.repeats, 22)
        self.layout.cancel_selection()
        self.assertEqual(self.controller.overlay.settings.repeats, 38)
        self.assertEqual(self.controller.overlay.settings.angle, 33.25)
        self.assertEqual(self.controller.overlay.settings.locked, entry.settings.locked)
        self.assertTrue(self.controller.edit(entry.identity))
        self.layout.active_operation_dialog.accept()
        self.assertIsNone(self.controller.book.active)
        self.assertIsNone(self.controller.overlay.actor)
        self.assertIsNone(self.browser.body_target_picker)
        self.assertIsNone(self.manager.operation_scene_click)
        self.assertEqual(self.manager.project_selection.keys(), before)
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertEqual(self.manager.graph_undo, undo)

    def test_environment_accept_visible_edit_cancel_and_browser_visibility(self):
        from PySide6 import QtCore

        graph = self.manager.parametric_graph
        original = self.plotter.screenshot().copy()
        self.assertTrue(self.layout.run_browser_command('new_environment'))
        dialog = self.layout.active_operation_dialog
        self.fixture.move((0., 0., 1.5))
        self.manager._on_click()
        self.assertEqual(dialog.chosen, {0})
        dialog.environment.setCurrentIndex(dialog.environment.findData('warm'))
        dialog.env_rotation.setValue(-63.375)
        dialog.exposure.setValue(.87)
        dialog.flush()
        settings = self.controller.overlay.settings
        self.assertEqual(settings.rotation, -63.375)
        self.assertEqual(settings.exposure, .87)
        self.assertEqual(settings.preset, 'warm')
        self.assertFalse(np.array_equal(self.plotter.screenshot(), original))
        dialog.accept()
        entry, = self.controller.book.entries
        self.assertEqual(entry.settings, settings)
        self.assertEqual(self.controller.book.active, entry.identity)
        row = self.browser._surface_rows[entry.identity]
        self.assertEqual(row.checkState(0), QtCore.Qt.Checked)
        self.assertTrue(self.controller.edit(entry.identity))
        editor = self.layout.active_operation_dialog
        editor.mirror.setChecked(False)
        self.assertFalse(editor.env_rotation.isEnabled())
        editor.flush()
        self.assertFalse(self.controller.overlay.settings.mirror)
        editor.reject()
        self.assertEqual(self.controller.overlay.settings, settings)
        self.browser._surface_rows[entry.identity].setCheckState(0, QtCore.Qt.Unchecked)
        self.assertIsNone(self.controller.overlay.actor)
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertFalse(self.manager.graph_undo)
        self.assertIsNone(self.browser.body_target_picker)
        np.testing.assert_array_equal(self.plotter.screenshot(), original)
