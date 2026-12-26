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
from UI.main.layout_grid import LayoutGridOverlay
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
            after_activate=self.controls.refresh_viewport_layout,
            after_mirror_sync=self.controls._sync_mirror_surface,
            extra_geometry=self.manager.shared_selection_geometry,
            datum_labels=self.manager.shared_datum_labels,
            after_camera_sync=self.controls._sync_secondary_grid,
            excluded_geometry=[part[0] for part in LayoutGridOverlay.PARTS])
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
        self.controls.close_viewport_layout()

    def display_pixel(self, renderer, point):
        renderer.SetWorldPoint(*point, 1.)
        renderer.WorldToDisplay()
        return renderer.GetDisplayPoint()[:2]

    def test_named_datums_rename_and_hide_labels_in_each_pane_without_removing_planes(self):
        manager, scene = self.manager, self.scene
        manager.set_datum_plane_visible(self.datum, True)
        renderer, primary, source = manager.datum_plane_labels.entries[self.datum]
        key = manager.datum_actor_name(self.datum)
        self.controls.set_viewport_layout('quad')
        self.plotter.show(auto_close=False)
        self.plotter.render()
        copies = {}
        for name, pane in scene.secondary.items():
            entry = pane.datum_names.entries[key]
            copies[name] = entry.actor
            self.assertIs(entry.source, primary)
            self.assertIsNot(entry.actor, primary)
            self.assertTrue(pane.renderer.HasViewProp(entry.actor))
            self.assertFalse(entry.actor.GetPickable() or entry.actor.GetUseBounds())
            self.assertTrue(pane.mirror.actor(key).GetPickable())
            self.assertEqual(entry.actor.GetPosition(), primary.GetPosition())
            self.assertEqual(entry.actor.GetInput(), 'Offset')
        self.assertEqual(len(set(copies.values())), 3)
        manager.rename_parametric_feature(self.datum, 'Общая плоскость')
        self.plotter.render()
        self.assertEqual(primary.GetInput(), 'Общая плоскость')
        self.assertTrue(all(actor.GetInput() == 'Общая плоскость' for actor in copies.values()))
        graph = manager.parametric_graph
        before = graph.to_data()
        self.assertTrue(self.controls.set_plane_labels_visible(False))
        self.assertTrue(source.GetVisibility())
        self.assertFalse(primary.GetVisibility())
        self.assertTrue(all(not actor.GetVisibility() for actor in copies.values()))
        self.assertTrue(all(pane.mirror.actor(key).GetVisibility() for pane in scene.secondary.values()))
        self.assertTrue(self.controls.set_plane_labels_visible(True))
        self.assertTrue(all(actor.GetVisibility() for actor in copies.values()))
        former = scene.secondary['right']
        self.assertTrue(scene.activate('right'))
        self.assertFalse(former.renderer.HasViewProp(copies['right']))
        self.assertTrue(renderer.HasViewProp(primary))
        new_panes = tuple(scene.secondary.values())
        new_copies = [pane.datum_names.entries[key].actor for pane in new_panes]
        manager.set_datum_plane_visible(self.datum, False)
        self.plotter.render()
        self.assertFalse(renderer.HasViewProp(primary))
        for pane, actor in zip(new_panes, new_copies, strict=True):
            self.assertFalse(pane.renderer.HasViewProp(actor))
            self.assertIsNone(pane.mirror.actor(key))
        self.assertIs(manager.parametric_graph, graph)
        self.assertEqual(graph.to_data(), before)

    def test_extended_named_datum_anchor_tracks_each_own_camera_clipping_bounds(self):
        from dataclasses import replace
        from UI.main.content import LayoutManager
        from UI.model.construction_display import extended_datum_frame, extended_datum_label_anchor, extended_datum_points
        from UI.model.datum_plane_labels import _label_margins

        manager, scene = self.manager, self.scene
        manager.set_datum_plane_visible(self.datum, True)
        step = manager.parametric_graph.feature_step(self.datum)
        shifted = replace(step, parameters={'origin': [0., 0., 1.5]})
        manager.install_parametric_graph(manager.parametric_graph.replacing(shifted),
                                         allow_empty=True, preserve_camera=True)
        layout = LayoutManager.__new__(LayoutManager)
        layout.action_manager = manager
        self.assertTrue(layout.change_datum_display(self.datum, 'extended'))
        self.controls.set_viewport_layout('quad')
        self.plotter.show(auto_close=False)
        self.plotter.render()
        key = manager.datum_actor_name(self.datum)
        pane = scene.secondary['top']
        label = pane.datum_names.entries[key].actor
        camera = pane.renderer.GetActiveCamera()
        primary_camera = scene.primary_camera
        primary_state = primary_camera.GetPosition(), primary_camera.GetFocalPoint(), primary_camera.GetParallelScale()
        frame = extended_datum_frame(pane.mirror.actor(key))
        self.assertIsNotNone(frame)
        def assert_anchor():
            points = extended_datum_points(pane.renderer, frame)
            center = np.mean(points, axis=0)
            expected = extended_datum_label_anchor(pane.renderer, frame, center + .65 * (points[-1] - center),
                                                   _label_margins(label, self.plotter.ren_win.GetDPI()))
            self.assertIsNotNone(expected)
            np.testing.assert_allclose(label.GetPosition(), expected, atol=1e-8)
        assert_anchor()
        old = label.GetPosition()
        graph_before_zoom = manager.parametric_graph.to_data()
        camera.SetParallelScale(camera.GetParallelScale() * .62)
        self.plotter.render()
        self.assertFalse(np.allclose(old, label.GetPosition()))
        self.assertIs(pane.datum_names.entries[key].actor, label)
        assert_anchor()
        self.assertEqual((primary_camera.GetPosition(), primary_camera.GetFocalPoint(),
                          primary_camera.GetParallelScale()), primary_state)
        self.assertEqual(manager.parametric_graph.to_data(), graph_before_zoom)
        old_labels = [(side.renderer, side.datum_names.entries[key].actor) for side in scene.secondary.values()]
        self.assertTrue(scene.set_layout('single'))
        for renderer, actor in old_labels:
            self.assertFalse(renderer.HasViewProp(actor))

    def test_pane_chrome_keeps_scene_pixels_and_follows_focus_and_resize(self):
        source = self.scene
        source.close()
        self.controls.viewport_scene = self.scene = MultiViewScene(self.plotter, show_chrome=True)
        self.controls.set_viewport_layout('quad')
        self.plotter.show(auto_close=False)
        self.assertEqual(len(self.scene.chrome), 4)

        def verify(active_number):
            for renderer, chrome in self.scene.chrome.items():
                self.assertTrue(renderer.HasViewProp(chrome.border))
                self.assertTrue(renderer.HasViewProp(chrome.label))
                self.assertFalse(chrome.border.GetPickable() or chrome.label.GetPickable())
                self.assertFalse(chrome.border.GetUseBounds() or chrome.label.GetUseBounds())
                x1, y1, _ = chrome.corners.GetPoint(2)
                self.assertGreater(x1, renderer.GetSize()[0] - 8)
                self.assertGreater(y1, renderer.GetSize()[1] - 8)
                if renderer is self.scene.primary:
                    self.assertEqual(chrome.label.GetInput().strip(), str(active_number))
                    self.assertGreater(chrome.border.GetProperty().GetColor()[2], .9)
                else:
                    self.assertLess(chrome.border.GetProperty().GetColor()[2], .6)
            # Ignore borders and labels: each pane must actually contain
            # non-background model pixels in its interior, not just chrome.
            image = self.plotter.screenshot(return_img=True)[..., :3].astype(int)
            half_y, half_x = (value // 2 for value in image.shape[:2])
            for y in (0, half_y):
                for x in (0, half_x):
                    interior = image[y + 35:y + half_y - 35, x + 35:x + half_x - 35]
                    color_variation = np.max(np.abs(interior - image[y + 14, x + 35]), axis=2)
                    self.assertGreater(np.count_nonzero(color_variation > 24), 200)

        verify(2)
        former = self.scene.secondary['right'].renderer
        former_chrome = self.scene.chrome[former]
        self.assertTrue(self.scene.activate('right'))
        self.assertFalse(former.HasViewProp(former_chrome.border))
        self.plotter.window_size = (621, 461)
        self.plotter.render()
        verify(4)
        decorations = tuple(self.scene.chrome.items())
        self.scene.set_layout('single')
        self.assertFalse(self.scene.chrome)
        for renderer, chrome in decorations:
            self.assertFalse(renderer.HasViewProp(chrome.border) or renderer.HasViewProp(chrome.label))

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
            self.controls.copy_active_style()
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
        self.controls.copy_active_style()
        self.assertFalse(any(o.installed for o in self.controls.secondary_overlays.values()))

    def test_environment_clones_lights_and_applies_effects_across_panes(self):
        self.controls.set_viewport_layout('quad')
        self.controls.environment.actions['photo_booth'].trigger()
        self.scene.sync()
        primary = self.plotter.renderer
        source = tuple(primary.GetLights())
        self.assertGreater(len(source), 1)
        for pane in self.scene.secondary.values():
            copies = tuple(pane.renderer.GetLights())
            self.assertEqual(len(copies), len(source))
            np.testing.assert_allclose(pane.renderer.GetBackground(), primary.GetBackground())
            for light, copy in zip(source, copies):
                self.assertNotEqual(light.GetAddressAsString(''), copy.GetAddressAsString(''))
                self.assertEqual(light.GetLightType(), copy.GetLightType())
                self.assertAlmostEqual(light.GetIntensity(), copy.GetIntensity())
                np.testing.assert_allclose(light.GetDiffuseColor(), copy.GetDiffuseColor())
            previous_copies = [copy.GetAddressAsString('') for copy in copies]
            source[0].SetIntensity(source[0].GetIntensity() + 0.125)
            self.scene.sync()
            self.assertEqual(previous_copies, [copy.GetAddressAsString('') for copy in pane.renderer.GetLights()])
            self.assertAlmostEqual(source[0].GetIntensity(), pane.lights[0].GetIntensity())
        self.owner.preferences = {}
        self.owner.settings = Mock()
        self.controls.graphics.presets['Performance'].trigger()
        self.scene.sync()
        self.assertFalse(primary.GetUseFXAA() or primary.GetUseDepthPeeling())
        for pane in self.scene.secondary.values():
            self.assertFalse(pane.renderer.GetUseFXAA() or pane.renderer.GetUseDepthPeeling())
            self.assertEqual(pane.renderer.GetMaximumNumberOfPeels(), 4)
        self.controls.environment.actions['theme'].trigger()
        self.scene.sync()
        self.assertEqual(primary.GetLights().GetNumberOfItems(),
                         self.scene.secondary['top'].renderer.GetLights().GetNumberOfItems())

    def test_active_style_and_projection_are_local_and_shared_depth_mask_survives_focus(self):
        from UI.main.display_edge_overlay import NO_TRIANGLE_WIRE
        self.controls.set_viewport_layout('quad')
        self.controls.set_display('edges')
        self.controls.enable_hybrid_projection()
        self.scene.activate('top')
        self.assertEqual(self.controls.display, 'shaded')
        self.assertFalse(self.controls.hybrid_projection.enabled)
        self.controls.style_actions['wireframe_hidden'].trigger()
        self.controls.set_projection(False)
        top_camera = self.scene.primary_camera
        self.assertFalse(top_camera.GetParallelProjection())
        self.scene.activate('right')
        self.controls.style_actions['xray'].trigger()
        self.scene.activate('model')
        self.assertEqual(self.controls.display, 'edges')
        self.assertTrue(self.controls.hybrid_projection.enabled)
        self.assertTrue(self.controls.style_actions['edges'].isChecked())
        root = self.plotter.actors['main_part']
        top = self.scene.secondary['top']
        right = self.scene.secondary['right']
        a, b = top.mirror.actor('main_part'), right.mirror.actor('main_part')
        self.assertEqual(a.GetMapper().GetInput(), root.GetMapper().GetInput())
        self.assertNotEqual(a.GetMapper().GetAddressAsString(''), root.GetMapper().GetAddressAsString(''))
        self.assertTrue(top.renderer.GetUseHiddenLineRemoval())
        self.assertFalse(self.plotter.renderer.GetUseHiddenLineRemoval())
        self.assertFalse(right.renderer.GetUseHiddenLineRemoval())
        self.assertAlmostEqual(b.GetProperty().GetOpacity(), .28)
        self.assertIsNotNone(root.GetMapper().GetInput().GetPointData().GetArray(NO_TRIANGLE_WIRE))
        self.assertFalse(top.renderer.GetActiveCamera().GetParallelProjection())
        self.plotter.show(auto_close=False)
        self.scene.activate('top')
        self.assertEqual(self.controls.display, 'wireframe_hidden')
        self.assertFalse(self.controls.hybrid_projection.enabled)
        self.controls.set_display('shaded')
        self.assertIsNone(root.GetMapper().GetInput().GetPointData().GetArray(NO_TRIANGLE_WIRE))

    def test_surface_finish_preserves_picker_ids_and_independent_shaded_panes(self):
        browser = self.owner.model_browser
        self.controls.set_viewport_layout('quad')
        self.plotter.show(auto_close=False)
        root = self.plotter.actors['main_part']
        canonical = self.manager._canonical_body_mesh
        baseline = np.asarray(canonical.cell_data['original_cell_ids']).copy()
        volume = self.manager.current_part.volume
        name = browser._current_body_ids()[0]
        index = browser.face_appearance_index()
        face_id = next(i for i in range(len(index.owners)) if index.key(i) is not None)
        faces = index.edit([], {face_id}, '#bd8551', finish={'roughness': 18, 'metalness': 85})
        browser.finish_appearance_preview(faces=faces)
        self.controls.refresh_display()
        root_mesh = root.mapper.dataset
        self.assertIsNone(canonical.active_texture_coordinates)
        np.testing.assert_array_equal(root_mesh.cell_data['original_cell_ids'], baseline)
        texture = root.GetProperty().GetTexture('materialTex')
        self.assertIsNotNone(texture)
        for pane in self.scene.secondary.values():
            mirrored = pane.mirror.actor('main_part')
            self.assertEqual(mirrored.GetProperty().GetTexture('materialTex'), texture)
            np.testing.assert_array_equal(pv.wrap(mirrored.GetMapper().GetInput()).cell_data['original_cell_ids'],
                                          baseline)
        self.scene.activate('top')
        self.controls.set_display('wireframe')
        self.scene.activate('model')
        self.assertEqual(self.controls.display, 'shaded')
        self.assertIsNone(self.scene.secondary['top'].mirror.actor('main_part').GetProperty().GetTexture('materialTex'))
        self.assertIsNotNone(self.scene.secondary['right'].mirror.actor('main_part').GetProperty().GetTexture('materialTex'))
        self.assertEqual(self.manager.current_part.volume, volume)
        self.assertEqual(browser._current_body_ids()[0], name)
        browser.finish_appearance_preview(faces=[])
        self.controls.refresh_display()
        self.assertIsNone(root.GetProperty().GetTexture('materialTex'))
        self.assertEqual(root.GetMapper().GetInput(), canonical)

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

    def test_actual_selection_and_origin_outlines_follow_visibility_in_all_panes(self):
        manager = self.manager
        self.controls.set_viewport_layout('quad')
        manager.selected_face_ids.add(0)
        manager._highlight_selected_faces(0, render=False)
        manager.show_origin_planes(render=False)
        self.controls.refresh_model_style()
        self.scene.sync()
        for pane in self.scene.secondary.values():
            face = pane.mirror.actor(('selection', 'face'))
            self.assertIsNotNone(face)
            self.assertTrue(face.GetVisibility())
            self.assertFalse(face.GetPickable())
            self.assertTrue(pane.renderer.HasViewProp(self.owner.model_origin_axes))
            outline = self.controls.secondary_origins[pane.renderer].entries['helper_XY'].outline
            self.assertTrue(outline.GetVisibility())
            self.assertFalse(outline.GetPickable())
        self.controls.set_object_category('origin', False)
        manager.clear_scene_selection(render=False)
        self.scene.sync()
        for pane in self.scene.secondary.values():
            self.assertIsNone(pane.mirror.actor(('selection', 'face')))
            outline = self.controls.secondary_origins[pane.renderer].entries['helper_XY'].outline
            self.assertFalse(outline.GetVisibility())

    def test_adaptive_grids_use_each_panes_camera_and_never_enter_model_picking(self):
        self.controls.set_viewport_layout('quad')
        self.controls.set_grid(True)
        self.scene.activate('top')
        self.scene.primary_camera.SetParallelScale(20.)
        self.scene.activate('model')
        self.controls.refresh_grid()
        self.scene.sync()
        zoomed = self.scene.secondary['top']
        other = self.scene.secondary['front']
        a = self.controls.secondary_grids[zoomed.renderer]
        b = self.controls.secondary_grids[other.renderer]
        self.assertNotEqual(a.last, b.last)
        for name in ('model_layout_grid', 'model_layout_grid_minor'):
            self.assertIsNone(zoomed.mirror.actor(name))
        major = a.actors['model_layout_grid']
        self.assertTrue(major.GetVisibility())
        self.assertFalse(major.GetPickable())
        self.controls.set_grid(False)
        self.scene.sync()
        self.assertFalse(major.GetVisibility())

    def test_quad_document_round_trip_then_unrelated_document_returns_to_one_view(self):
        self.controls.set_viewport_layout('quad')
        self.scene.activate('right')
        self.controls.set_display('xray')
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
