"""Native viewport selects the vertex, independent guide, and mixed-trim support."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtTest

import test_native_spherical_patch_pair_pick as native
from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_planar_native_ray import PLANAR_NATIVE_RAY_REGION
from UI.model.sketch_planar_point_projection import PLANAR_VERTEX_GEOMETRY_VECTOR
from test_native_vertex_geometry_direction import pick_vertex, scene
from test_planar_native_ray_links import support_args


class NativeVertexGuideViewportTest(TestCase):
    setUp = native.NativeSphericalPatchPairPickTest.setUp
    cleanup_sketch = native.NativeSphericalPatchPairPickTest.cleanup_sketch
    click_world = native.NativeSphericalPatchPairPickTest.click_world

    def test_three_native_picks_keep_vertex_and_separate_guide_even_when_ray_is_reversed(self):
        full, receiver, target, source, guide, _ = scene()
        retained = {receiver.id, receiver.input_id, target.id, target.input_id,
                    source.id, source.input_id, guide.id, guide.input_id}
        graph = FeatureGraph([item for item in full.features if item.id in retained])
        self.manager.install_parametric_graph(graph, reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position = [(18., 11., 35.), (6., 3., 2.), (0., 1., 0.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 12.5
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        baseline = self.manager.history_edit_graph.to_data()
        camera = self.plotter.camera_position

        self.assertTrue(self.owner.start_sketch_vertex_projection())
        panel = self.owner.sketch_modifier_panel
        panel.source.setCurrentIndex(panel.source.findData(source.id))
        panel.target.setCurrentIndex(panel.target.findData(target.id))
        panel.pick_point.click()
        self.assertEqual(panel.session.point_pick.source, source.id)
        self.click_world((-.6, 0., 6.))
        self.assertEqual(panel.point.currentData(), pick_vertex(graph, source))
        self.assertIsNone(panel.session.point_pick.source)
        self.assertFalse(panel.apply_button.isEnabled())

        widget = panel.direction
        widget.mode.setCurrentIndex(widget.mode.findData('guide'))
        selector = widget.geometry_source
        selector.feature.setCurrentIndex(selector.feature.findData(guide.id))
        face_idx, top = next((i, f) for i, f in enumerate(graph.results[guide.id].faces()) if f.normal_at().Z > .99)
        selector.axis.setCurrentIndex(next(i for i in range(selector.axis.count())
                                           if tuple(selector.axis.itemData(i))[0] == 'model_face'))
        selector.pick.click()
        self.assertTrue(selector.pick_active)
        self.click_world(tuple(top.center()))
        self.assertFalse(selector.pick_active)
        self.assertEqual(tuple(selector.axis.currentData()), ('model_face', face_idx))
        ref_up = selector.reference()
        self.assertEqual(ref_up['sense'], 1)
        panel.pick_face.click()
        self.click_world((-4., 1., 0.))
        self.assertEqual(panel.face.currentData(), support_args(graph, target)[2])
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('луч', panel.message.text().lower())

        selector.reverse.setChecked(True)
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertEqual(panel.session.review[1]['direction_mode'], PLANAR_VERTEX_GEOMETRY_VECTOR)
        self.assertLess((cad.Vector(panel.session.review[3])-cad.Vector(-.6, 0., 0.)).length, 2.e-8)
        self.assertEqual(self.plotter.camera_position, camera)
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        panel.apply_button.click()
        result, = self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(result['direction_reference'], {**ref_up, 'sense': -1})
        self.assertEqual(result['source_id'], source.id)
        self.assertEqual(result['target_face']['feature_id'], target.id)
        self.assertIn(PLANAR_NATIVE_RAY_REGION, result)
        panel.done_button.click()
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
