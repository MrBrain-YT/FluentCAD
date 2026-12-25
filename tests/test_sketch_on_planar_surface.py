"""Create Sketch on an independent planar surface with persistent provenance."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import numpy as np

from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_construction_axis import SURFACE_SKETCH_ARCHIVE, SURFACE_SKETCH_PLANE
import test_inline_spatial_surface_orientation as spatial_fixture
import test_native_sketch_dimension_edit as native_fixture


class NativeSketchOnSurfaceTest(unittest.TestCase):
    def setUp(self):
        native = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(native.doCleanups)
        native.setUp()
        native.finish_test()
        graph, receiving, self.patch, _, _ = spatial_fixture.project()
        self.graph = graph.before(receiving.id)
        self.manager, self.view, self.scene = native.manager, native.view, native.plotter
        self.manager.install_parametric_graph(self.graph, allow_empty=True, reset_history=True)
        for identity in tuple(self.manager.visible_datum_planes):
            self.manager.set_datum_plane_visible(identity, False)
        self.manager.auto_look_at_sketch = False
        self.manager.snap_to_grid = self.manager.snap_to_points = False
        self.scene.camera_position = [(7., -4., 40.), (7., -4., 4.), (0., 1., 0.)]
        self.scene.camera.parallel_projection = True
        self.scene.camera.parallel_scale = 16.
        self.scene.reset_camera_clipping_range()
        self.scene.render()
        self.face = self.graph.results[self.patch.id].face

    def aim(self, point):
        renderer = self.scene.renderer
        renderer.SetWorldPoint(*tuple(point), 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        self.scene.iren.interactor.SetEventPosition(round(x), round(y))

    def test_ribbon_picks_surface_in_viewport_and_keeps_native_frame_through_finish_undo_and_save(self):
        manager, graph = self.manager, self.graph
        before = graph.to_data()
        self.assertIsNone(manager.current_part)
        self.view.open_sketch_command()
        self.assertTrue(manager.selecting_sketch_plane)
        actor = self.view.surface_body_scene.actors[self.patch.id]
        self.assertFalse(actor.GetPickable())
        self.aim(self.face.center())
        active_camera = self.scene.camera.position, self.scene.camera.focal_point, self.scene.camera.up
        target, _ = manager._pick_sketch_support()
        self.assertEqual(target, ('surface_plane', self.patch.id))
        self.assertFalse(actor.GetPickable())
        manager._on_click()
        self.assertTrue(manager.sketch_editing)
        self.assertIs(manager.parametric_graph, graph)
        self.assertEqual((self.scene.camera.position, self.scene.camera.focal_point, self.scene.camera.up), active_camera)
        self.assertFalse(actor.GetPickable())
        # Native drawing inputs expressed exactly in the chosen work plane.
        manager.activate_circle_mode()
        tool = manager.active_tool
        origin, u, v = manager.active_center, manager.u_axis, manager.v_axis
        tool.on_click(origin + .8 * u + .5 * v)
        tool.on_click(origin + 2.8 * u + .5 * v)
        self.assertFalse(tool.is_drawing)
        draft, sketch_id = manager.new_sketch_candidate()
        step = draft.feature_step(sketch_id)
        datum = draft.feature_step(step.input_id)
        self.assertEqual(datum.parameters['method'], SURFACE_SKETCH_PLANE)
        self.assertEqual(datum.input_id, self.patch.id)
        self.assertEqual(feature_dependencies(datum), {self.patch.id})
        np.testing.assert_allclose(tuple(draft.results[sketch_id].plane.x_dir), u, atol=1.e-9)
        np.testing.assert_allclose(tuple(draft.results[sketch_id].plane.origin), origin, atol=1.e-9)
        manager.exit_sketch_mode()
        after = manager.parametric_graph
        sketch = after.features[-1]
        plane = after.feature_step(sketch.input_id)
        self.assertEqual(plane.parameters['method'], SURFACE_SKETCH_PLANE)
        self.assertEqual(len(after.results[sketch.id].profiles), 1)
        self.assertFalse(sketch.parameters.get('links'))
        with TemporaryDirectory() as root:
            baseline_file = Path(root, 'Patch without the new sketch.fcad')
            save_snapshot(baseline_file, None, [], [], feature_graph=graph)
            with ZipFile(baseline_file) as saved:
                older_version = json.loads(saved.read('manifest.json'))['version']
            filename = Path(root, 'Sketch on live patch.fcad')
            save_snapshot(filename, None, [], [], feature_graph=after)
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), after.to_data())
            with ZipFile(filename) as saved:
                entries = {name: saved.read(name) for name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], SURFACE_SKETCH_ARCHIVE)
            entries['manifest.json'] = json.dumps({**meta, 'version': older_version})
            with ZipFile(filename, 'w') as saved:
                for name, data in entries.items():
                    saved.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'construction archive'):
                load_snapshot(filename, include_feature_graph=True)
        original_center = tuple(reopened.results[sketch.id].profiles[0].center())
        rim = reopened.feature_step(reopened.feature_step(self.patch.id).input_id)
        support = reopened.feature_step(rim.input_id)
        reopened.edit(support.id, parameters={**support.parameters, 'origin': [7., -4., 8.]})
        np.testing.assert_allclose(tuple(reopened.results[sketch.id].profiles[0].center()),
                                   np.array(original_center) + [0., 0., 3.], atol=1.e-7)
        reopened.edit(support.id, parameters={**support.parameters, 'normal': [.6, 0., .8]})
        expected_center = reopened.results[plane.id].from_local_coords((.8, .5, 0.))
        np.testing.assert_allclose(tuple(reopened.results[sketch.id].profiles[0].center()),
                                   tuple(expected_center), atol=1.e-7)
        reopened.edit(self.patch.id, suppressed=True)
        self.assertIn(plane.id, reopened.blocked)
        self.assertIn(sketch.id, reopened.blocked)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), before)

    def test_browser_preselection_can_start_and_cancel_without_publishing_a_plane(self):
        manager = self.manager
        before = self.graph.to_data()
        self.assertTrue(manager.project_selection.select((('surface_body', self.patch.id),)))
        self.view.open_sketch_command()
        self.assertTrue(manager.sketch_editing)
        self.assertFalse(manager.selecting_sketch_plane)
        proposed, sketch = manager.new_sketch_candidate(allow_empty=True)
        self.assertEqual(proposed.feature_step(proposed.feature_step(sketch).input_id).input_id, self.patch.id)
        self.assertEqual(manager.parametric_graph.to_data(), before)
        self.assertTrue(manager.cancel_history_sketch())
        self.assertIsNone(manager.sketch_plane_surface_witness)
        self.assertEqual(manager.parametric_graph.to_data(), before)

    def test_hidden_and_changed_surface_cannot_commit_a_stale_placement(self):
        manager = self.manager
        self.assertTrue(self.view.set_surface_body_visibility(self.patch.id, False))
        self.view.open_sketch_command()
        self.aim(self.face.center())
        target, _ = manager._pick_sketch_support()
        self.assertTrue(target is None or target[0] != 'surface_plane')
        self.assertFalse(manager.sketch_editing)
        self.assertTrue(self.view.set_surface_body_visibility(self.patch.id, True))
        self.aim(self.face.center())
        manager._on_click()
        self.assertTrue(manager.sketch_editing)
        graph = manager.parametric_graph
        rim = graph.feature_step(graph.feature_step(self.patch.id).input_id)
        support = graph.feature_step(rim.input_id)
        graph.edit(support.id, parameters={**support.parameters, 'origin': [7., -4., 9.]})
        with self.assertRaisesRegex(ValueError, 'support surface changed'):
            manager.new_sketch_candidate(allow_empty=True)
        self.assertFalse(any(step.parameters.get('method') == SURFACE_SKETCH_PLANE for step in graph.features))
