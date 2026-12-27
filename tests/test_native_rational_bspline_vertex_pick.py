"""Drive a native solid-vertex pick onto both reviewed B-spline domains."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_round_vertex_projection import RATIONAL_BSPLINE_VERTEX_CLOSEST, ROUND_VERTEX_FAMILY
import test_native_spherical_patch_pair_pick as native
from test_rational_bspline_point_links import top
from test_rational_bspline_vertex_links import design, project
from test_sketch_bezier_vertex_projection_links import vertex_index


class NativeRationalBSplineVertexPickTest(TestCase):
    setUp = native.NativeSphericalPatchPairPickTest.setUp
    click_world = native.NativeSphericalPatchPairPickTest.click_world
    cleanup_sketch = native.NativeSphericalPatchPairPickTest.cleanup_sketch

    def test_exact_vertex_click_preserves_the_selected_whole_or_trimmed_boundary(self):
        original, surface, source, _, receiver, full, cut, _, vertex = design()
        ids = {source.id, source.input_id, receiver.id, receiver.input_id, full.id, cut.id}
        graph = FeatureGraph([step for step in original.features if step.id in ids])
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position = [(-23., -18., 24.), (0., 3., 0.), (0., 0., 1.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 8.5
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        baseline = self.manager.history_edit_graph.to_data()
        camera = self.plotter.camera_position
        self.assertTrue(self.owner.start_sketch_vertex_projection())
        panel = self.owner.sketch_modifier_panel
        session = panel.session
        panel.source.setCurrentIndex(panel.source.findData(source.id))
        QtTest.QTest.mouseClick(panel.pick_point, QtCore.Qt.LeftButton)
        self.assertEqual(session.point_pick.source, source.id)
        self.click_world(vertex)
        self.assertEqual(panel.point.currentData(), vertex_index(graph, source, vertex), panel.message.text())

        for body, family, label in (
            (full, 'rational-bspline-whole', 'на рациональной грани B-сплайна'),
            (cut, 'rational-bspline-subtrim', 'на обрезанной рациональной грани B-сплайна'),
        ):
            panel.target.setCurrentIndex(panel.target.findData(body.id))
            self.assertIsNone(panel.face.currentData())
            QtTest.QTest.mouseClick(panel.pick_face, QtCore.Qt.LeftButton)
            self.assertIsNotNone(session.face_pick.actor)
            self.click_world(surface.Value(4.4, 1.4).Coord())
            self.assertEqual(panel.face.currentData(), top(graph, body), panel.message.text())
            self.assertIn(label, panel.message.text())
            self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
            self.assertEqual(session.review[1]['direction_mode'], RATIONAL_BSPLINE_VERTEX_CLOSEST)
            self.assertEqual(session.review[1][ROUND_VERTEX_FAMILY], family)
            expected = project(graph, source, body, vertex, family)[1].points[0]
            self.assertLess((cad.Vector(session.review[3])-expected).length, 2.e-8)
            self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
            self.assertEqual(self.plotter.camera_position, camera)

        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('vector'))
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('вдоль вектора нужна плоская грань', panel.message.text())
        self.assertFalse(session.markers)
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('closest'))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        applied = self.manager.history_edit_graph
        (saved,) = applied.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['direction_mode'], RATIONAL_BSPLINE_VERTEX_CLOSEST)
        self.assertEqual(saved[ROUND_VERTEX_FAMILY], 'rational-bspline-subtrim')
        self.assertEqual(saved['target_face']['feature_id'], cut.id)
        self.assertTrue(self.manager._restore_constraint_change())
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(self.manager._restore_constraint_change())
