"""Exercise the weighted solid-vertex projection through actual X11 picks."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_round_vertex_projection import RATIONAL_BEZIER_VERTEX_CLOSEST, ROUND_VERTEX_FAMILY
import test_native_spherical_patch_pair_pick as native
from test_rational_bezier_vertex_links import design, normal_source, vertex_project
from test_rectangular_bezier_point_links import top_cap
from test_sketch_bezier_vertex_projection_links import vertex_index


class NativeRationalBezierVertexPickTest(TestCase):
    setUp = native.NativeSphericalPatchPairPickTest.setUp
    click_world = native.NativeSphericalPatchPairPickTest.click_world
    cleanup_sketch = native.NativeSphericalPatchPairPickTest.cleanup_sketch

    def test_mouse_selects_vertex_and_both_weighted_face_families_then_undoes(self):
        complete, _, source, _, trim, whole, _, receiver, vertex, edge_foot = design()
        ids = {source.id, source.input_id, trim.id, trim.input_id,
               whole.id, receiver.id, receiver.input_id}
        graph = FeatureGraph([step for step in complete.features if step.id in ids])
        expected_whole = vertex_project(graph, source, whole, vertex, 'rational-bezier-whole')[1].points[0]
        self.assertGreater((expected_whole-edge_foot).length, .5)
        self.manager.install_parametric_graph(graph, reset_history=True, allow_empty=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position = [(-22., -19., 27.), (5., 4., 0.), (0., 0., 1.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 10.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        camera = self.plotter.camera_position
        baseline = self.manager.history_edit_graph.to_data()
        self.assertTrue(self.owner.start_sketch_vertex_projection())
        panel = self.owner.sketch_modifier_panel
        session = panel.session
        panel.source.setCurrentIndex(panel.source.findData(source.id))
        QtTest.QTest.mouseClick(panel.pick_point, QtCore.Qt.LeftButton)
        self.assertEqual(session.point_pick.source, source.id)
        self.click_world(vertex)
        self.assertEqual(panel.point.currentData(), vertex_index(graph, source, vertex), panel.message.text())
        for target, family, label, expected in (
            (whole, 'rational-bezier-whole', 'на рациональной грани Безье', expected_whole),
            (trim, 'rational-bezier-subtrim', 'на обрезанной рациональной грани Безье', edge_foot),
        ):
            panel.target.setCurrentIndex(panel.target.findData(target.id))
            self.assertIsNone(panel.face.currentData())
            self.assertFalse(panel.apply_button.isEnabled())
            QtTest.QTest.mouseClick(panel.pick_face, QtCore.Qt.LeftButton)
            self.assertIsNotNone(session.face_pick.actor)
            self.click_world(normal_source((.55, .46), height=0.)[0])
            self.assertEqual(panel.face.currentData(), top_cap(graph, target), panel.message.text())
            self.assertIn(label, panel.message.text())
            self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
            self.assertEqual(session.review[1]['direction_mode'], RATIONAL_BEZIER_VERTEX_CLOSEST)
            self.assertEqual(session.review[1][ROUND_VERTEX_FAMILY], family)
            self.assertLess((cad.Vector(session.review[3])-expected).length, 2.e-8)
            self.assertEqual(self.plotter.camera_position, camera)
            self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)

        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('vector'))
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertFalse(session.markers)
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('closest'))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        applied = self.manager.history_edit_graph
        (saved,) = applied.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['direction_mode'], RATIONAL_BEZIER_VERTEX_CLOSEST)
        self.assertEqual(saved[ROUND_VERTEX_FAMILY], 'rational-bezier-subtrim')
        self.assertLess((applied.results[receiver.id].linked_points[0]-edge_foot).length, 2.e-8)
        self.assertTrue(self.manager._restore_constraint_change())
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(self.manager._restore_constraint_change())
