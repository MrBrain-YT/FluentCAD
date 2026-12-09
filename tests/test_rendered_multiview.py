"""Real rendered panes with independent cameras, one geometry and pick registry."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.camera_transition import CameraTransition
from UI.main.model_browser import ModelBrowser
from UI.main.timeline_preview import TimelinePreview
from UI.main.view_controls import ViewControls
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.multi_view_scene import MultiViewScene
from UI.model.snapshot import load_snapshot, save_snapshot


class RenderedMultiViewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        plotter = self.plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        manager = self.manager = ActionManager(plotter)
        first = Feature.create('Bracket', 'primitive', {'type': 'box', 'dimensions': [6, 4, 3]})
        datum = Feature.create('Offset', 'datum_plane', {'origin': [0, 0, 4]})
        self.graph = FeatureGraph([first, datum])
        self.datum = datum.id
        self.manager.install_parametric_graph(self.graph)
        owner = self.owner = type('Owner', (), {})()
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.action_manager, owner.plotter = manager, plotter
        owner.view_menu = QtWidgets.QMenu('Display Settings', owner.window)
        owner.view_menu.addAction('Fit')
        owner.model_origin_axes = plotter.add_axes_at_origin(labels_off=True)
        owner.model_browser = ModelBrowser(owner.window)
        owner.model_browser.refresh(manager)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.camera_transition = CameraTransition(owner.window, plotter, manager)
        owner.camera_transition.animations_enabled = False
        owner.timeline_groups = []
        owner.selection_sets = Mock(sets={})
        owner.apply_timeline_groups = Mock()
        owner.report_status = Mock()
        owner.documents = Mock()
        owner.default_display_style = lambda: 'shaded'
        self.controls = ViewControls(owner)
        self.controls.viewport_scene = self.scene = MultiViewScene(
            plotter, before_activate=owner.camera_transition.stop,
            after_activate=self.controls.refresh_viewport_layout)
        self.addCleanup(self.close_viewports)
        self.controls.sync_viewport_menu()
        self.plotter.set_background('#273544')
        center = tuple(manager.current_part.center())
        camera = self.plotter.camera
        camera.SetFocalPoint(*center)
        camera.SetPosition(center[0] + 11., center[1] + 11., center[2] + 12.)
        camera.SetViewUp(0., 0., 1.)
        camera.SetParallelProjection(True)
        camera.SetParallelScale(6.)
        plotter.reset_camera_clipping_range()

    def close_viewports(self):
        self.scene.close()
        for overlay in self.controls.secondary_overlays.values():
            overlay.close()

    def display_pixel(self, renderer, point):
        renderer.SetWorldPoint(*point, 1.)
        renderer.WorldToDisplay()
        return renderer.GetDisplayPoint()[:2]

    def test_promoted_real_pane_uses_existing_cad_face_picking_pipeline(self):
        self.controls.viewport_actions['quad'].trigger()
        self.plotter.show(auto_close=False)
        canonical = self.plotter.renderer
        actor = self.plotter.actors['main_part']
        body_center = tuple(self.manager.current_part.center())
        for key, offset, normal in [('top', (0., 0., 1.5), (0., 0., 1.)),
                                    ('right', (3., 0., 0.), (1., 0., 0.)),
                                    ('front', (0., -2., 0.), (0., -1., 0.))]:
            self.assertTrue(self.scene.activate(key))
            point = tuple(np.asarray(body_center) + offset)
            target = self.manager.look_at_target_at_pixel(self.display_pixel(canonical, point))
            self.assertIsNotNone(target, key)
            np.testing.assert_allclose(target.normal, normal, atol=1e-8)
            self.assertIs(self.plotter.actors['main_part'], actor)
        self.assertEqual(self.scene.active, 'front')
        self.controls.viewport_actions['single'].trigger()
        self.assertEqual(canonical.GetViewport(), (0., 0., 1., 1.))

    def test_cad_edges_share_brep_curve_cache_and_use_per_pane_silhouettes(self):
        import UI.main.display_edge_overlay as module

        self.controls.set_viewport_layout('quad')
        with patch.object(module, 'build_display_curves', wraps=module.build_display_curves) as build:
            self.controls.set_display('wireframe_hidden')
            self.assertEqual(build.call_count, 1)
        self.plotter.show(auto_close=False)
        main = self.controls.edge_overlay
        for renderer, overlay in self.controls.secondary_overlays.items():
            self.assertTrue(overlay.installed and overlay.line_actor.GetVisibility())
            self.assertEqual(overlay.line_mapper.GetInput(), main.line_mapper.GetInput())
            self.assertEqual(overlay.silhouette.GetInput(), main.silhouette.GetInput())
            # The native vtkCamera and PyVista Camera wrappers have different
            # Python equality semantics. Compare the VTK object identity.
            camera_id = overlay.silhouette.GetCamera().GetAddressAsString('')
            self.assertEqual(camera_id, renderer.GetActiveCamera().GetAddressAsString(''))
            self.assertNotEqual(camera_id, main.silhouette.GetCamera().GetAddressAsString(''))
            self.assertIsNone(overlay._flagged)
        image = self.plotter.screenshot(return_img=True)
        background = image[4, 4, :3].astype(int)
        for subimage in (image[:220, :300], image[:220, 300:], image[220:, :300], image[220:, 300:]):
            self.assertGreater(np.count_nonzero(np.max(np.abs(subimage[..., :3].astype(int) - background), axis=2) > 24),
                               30)
        self.controls.set_display('shaded')
        self.assertFalse(any(o.installed for o in self.controls.secondary_overlays.values()))

    def test_history_preview_and_visibility_categories_reach_all_real_panes(self):
        self.manager.set_datum_plane_visible(self.datum, True)
        name = self.manager.datum_actor_name(self.datum)
        self.controls.set_viewport_layout('quad')
        self.assertTrue(all(pane.mirror.actor(name).GetVisibility() for pane in self.scene.secondary.values()))
        self.controls.set_object_category('construction', False)
        self.scene.sync()
        self.assertFalse(any(pane.mirror.actor(name).GetVisibility() for pane in self.scene.secondary.values()))
        preview = TimelinePreview(self.manager)
        self.addCleanup(preview.close)
        preview.show(len(self.graph.features))
        self.scene.sync()
        self.assertFalse(any(pane.mirror.actor('main_part').GetVisibility()
                             for pane in self.scene.secondary.values()))
        preview.close()
        self.scene.sync()
        self.assertTrue(all(pane.mirror.actor('main_part').GetVisibility()
                            for pane in self.scene.secondary.values()))

    def test_quad_document_round_trip_then_unrelated_document_returns_to_one_view(self):
        self.controls.set_viewport_layout('quad')
        self.scene.activate('right')
        self.scene.primary_camera.SetParallelScale(8.5)
        expected = self.controls.snapshot()['viewports']
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory).resolve() / 'multi-view.fcad'
            save_snapshot(path, self.manager.current_part, [], [], feature_graph=self.graph,
                          view=self.controls.snapshot())
            settings = load_snapshot(path, include_view=True)[-1]
        self.controls.restore({})
        self.assertEqual(self.scene.layout, 'single')
        self.assertFalse(self.scene.secondary)
        self.controls.restore(settings)
        self.assertEqual(self.controls.snapshot()['viewports'], expected)
        self.assertEqual(self.scene.active, 'right')


if __name__ == '__main__':
    unittest.main()
