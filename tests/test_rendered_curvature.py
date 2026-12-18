"""Exercise exact Curvature Map and Comb in the real operation panel."""
from unittest.mock import patch
import unittest

import build123d as cad
import numpy as np
from PySide6 import QtCore

from UI.main.comb_overlay import COMB_ACTOR, comb_geometry
from UI.model.cad_curvature import CurvatureTooth, edge_comb
from UI.model.curvature_mesh import CURVATURE, curvature_field
from UI.model.surface_analysis import CombSettings


class CurvatureWorkspaceTest(unittest.TestCase):
    def setUp(self):
        from test_rendered_surface_analysis import SurfaceWorkspaceTest
        fixture = self.fixture = SurfaceWorkspaceTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.layout, self.manager, self.plotter = fixture.layout, fixture.manager, fixture.plotter
        self.browser, self.controller = fixture.browser, fixture.controller
        self.manager.parametric_graph = None

    def install(self, part):
        self.manager._restore_result(part)
        self.browser.refresh(self.manager)
        self.plotter.camera.position = (0., 0., 18.)
        self.plotter.camera.focal_point = (0., 0., 0.)
        self.plotter.camera.up = (0., 1., 0.)
        self.plotter.camera.parallel_projection = True
        self.plotter.camera.parallel_scale = 8.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        self.fixture.fixture.center[:] = (0., 0., 0.)

    def click(self, offset):
        self.fixture.fixture.move(offset)
        self.manager._on_click()

    def test_map_preview_exact_fields_and_gpu_modes_without_resampling(self):
        self.install(cad.Sphere(4.))
        main = self.plotter.actors['main_part']
        with patch('UI.main.surface_overlay.curvature_field',
                   wraps=curvature_field) as evaluate:
            self.assertTrue(self.layout.inspect_solid_analysis('curvature'))
            dialog = self.layout.active_operation_dialog
            self.click((0., 0., 0.))
            dialog.flush()
            overlay = self.controller.overlay
            data = overlay.mapper.GetInputDataObject(0, 0)
            self.assertEqual(evaluate.call_count, 1)
            fields = overlay._curved[1].point_data[CURVATURE]
            self.assertGreater(np.count_nonzero(fields[:, 3]), 100)
            warm = self.plotter.screenshot()[210, 300, :3]
            self.assertGreater(int(warm[0]), int(warm[1]))
            dialog.curvature_modes.setCurrentIndex(dialog.curvature_modes.findData('mean'))
            dialog.curvature_limit.setValue(.25)
            dialog.flush()
            self.assertTrue(dialog.curvature_display.isEnabled())
            self.assertFalse(dialog.curvature_limit.suffix().endswith('²'))
            mean = self.plotter.screenshot()[210, 300, :3]
            self.assertGreater(int(mean[0]), int(mean[1]))
            self.assertEqual(evaluate.call_count, 1)
            dialog.curvature_modes.setCurrentIndex(dialog.curvature_modes.findData('maximum'))
            dialog.curvature_limit.setValue(-.1)
            dialog.flush()
            self.assertEqual(evaluate.call_count, 1)
            self.assertEqual(overlay.mapper.GetInputDataObject(0, 0), data)
            self.assertNotIn(CURVATURE, main.mapper.dataset.point_data)
            self.plotter.camera.azimuth += 27.
            self.plotter.render()
            self.assertEqual(evaluate.call_count, 1)
            dialog.accept()
            self.assertIsNone(self.controller.book.active)
            self.assertIsNone(self.controller.overlay.actor)
            self.assertEqual(self.controller.book.entries[0].settings.mode, 'maximum')

    def test_comb_real_edge_pick_scale_cache_and_browser_visibility(self):
        self.install(cad.Cylinder(4., 4.))
        self.assertTrue(self.layout.inspect_solid_analysis('comb'))
        dialog = self.layout.active_operation_dialog
        with (patch('UI.main.comb_overlay.edge_comb', wraps=edge_comb) as sample,
              patch.object(self.controller, 'references', wraps=self.controller.references) as references):
            self.click((4., 0., 2.))
            self.assertEqual(len(dialog.chosen), 1)
            dialog.flush()
            self.assertEqual(sample.call_count, 1)
            self.assertEqual(references.call_count, 1)
            actor = self.plotter.actors[COMB_ACTOR]
            self.assertFalse(actor.GetPickable())
            self.assertFalse(actor.GetUseBounds())
            self.assertGreater(actor.GetMapper().GetInputDataObject(0, 0).GetNumberOfLines(), 30)
            dialog.comb_scale.setValue(30.)
            dialog.flush()
            self.assertEqual(sample.call_count, 1)
            dialog.comb_count.setValue(35)
            dialog.flush()
            self.assertEqual(sample.call_count, 2)
            self.assertEqual(references.call_count, 1)
            dialog.accept()
        self.assertIsNone(self.controller.book.active)
        identity = self.controller.book.entries[0].identity
        row = self.browser._surface_rows[identity]
        self.assertEqual(row.checkState(0), QtCore.Qt.Unchecked)
        self.assertNotIn(COMB_ACTOR, self.plotter.actors)
        row.setCheckState(0, QtCore.Qt.Checked)
        self.assertIn(COMB_ACTOR, self.plotter.actors)
        row.setCheckState(0, QtCore.Qt.Unchecked)
        self.assertNotIn(COMB_ACTOR, self.plotter.actors)

    def test_comb_geometry_never_connects_tip_across_invalid_or_break(self):
        a = CurvatureTooth((0.,0.,0.), (0.,1.,0.))
        b = CurvatureTooth((1.,0.,0.), None)
        c = CurvatureTooth((2.,0.,0.), (0.,1.,0.))
        d = CurvatureTooth((3.,0.,0.), (0.,1.,0.), break_before=True)
        mesh = comb_geometry(((a,b,c,d),), CombSettings())
        # Three base segments and three teeth, zero tip segments.
        self.assertEqual(mesh.GetNumberOfLines(), 6)

    def test_map_and_comb_coexist_in_a_document_and_follow_native_pane_switch(self):
        from UI.model.multi_view_scene import MultiViewScene

        self.install(cad.Cylinder(4., 4.))
        self.assertTrue(self.layout.inspect_solid_analysis('curvature'))
        map_panel = self.layout.active_operation_dialog
        map_panel.select_all()
        map_panel.accept()
        map_id = self.controller.book.entries[0].identity
        self.assertTrue(self.layout.inspect_solid_analysis('comb'))
        self.click((4., 0., 2.))
        self.layout.active_operation_dialog.accept()
        comb_id = self.controller.book.entries[1].identity
        self.assertIsNone(self.controller.book.active)
        self.assertNotEqual(map_id, comb_id)
        saved = self.controller.snapshot()
        self.controller.restore(None)
        self.assertFalse(self.browser._surface_rows)
        self.controller.restore(saved)
        self.assertEqual(len(self.browser._surface_rows), 2)
        viewport = MultiViewScene(self.plotter)
        self.addCleanup(viewport.close)
        viewport.set_layout('quad')
        viewport.activate('right')
        self.plotter.render()
        for pane in viewport.secondary.values():
            self.assertIsNone(pane.mirror.actor(COMB_ACTOR))
            self.assertIsNone(pane.mirror.actor('surface_analysis_overlay'))
        self.browser._surface_rows[comb_id].setCheckState(0, QtCore.Qt.Checked)
        viewport.sync()
        for pane in viewport.secondary.values():
            self.assertIsNotNone(pane.mirror.actor(COMB_ACTOR))
        self.browser._surface_rows[map_id].setCheckState(0, QtCore.Qt.Checked)
        viewport.sync()
        for pane in viewport.secondary.values():
            self.assertIsNone(pane.mirror.actor(COMB_ACTOR))
            self.assertIsNotNone(pane.mirror.actor('surface_analysis_overlay'))


    def test_surface_previews_clear_on_save_and_cancel_in_every_pane(self):
        from UI.model.multi_view_scene import MultiViewScene

        self.install(cad.Cylinder(4., 4.))
        viewport = MultiViewScene(self.plotter)
        self.addCleanup(viewport.close)
        viewport.set_layout('quad')
        for mode, name in (('draft', 'surface_analysis_overlay'), ('zebra', 'surface_analysis_overlay'),
                           ('curvature', 'surface_analysis_overlay'), ('comb', COMB_ACTOR)):
            for save in (False, True):
                with self.subTest(mode=mode, save=save):
                    entries = len(self.controller.book.entries)
                    self.assertTrue(self.layout.inspect_solid_analysis(mode))
                    dialog = self.layout.active_operation_dialog
                    if mode == 'comb':
                        self.click((4., 0., 2.))
                    else:
                        dialog.select_all()
                    dialog.flush()
                    viewport.sync()
                    self.assertIn(name, self.plotter.actors)
                    for pane in viewport.secondary.values():
                        self.assertIsNotNone(pane.mirror.actor(name))
                    if save:
                        dialog.accept()
                    else:
                        self.layout.cancel_selection()
                    viewport.sync()
                    self.assertIsNone(self.layout.active_operation_dialog)
                    self.assertIsNone(self.controller.book.active)
                    self.assertEqual(len(self.controller.book.entries), entries + int(save))
                    self.assertNotIn(name, self.plotter.actors)
                    for pane in viewport.secondary.values():
                        self.assertIsNone(pane.mirror.actor(name))
