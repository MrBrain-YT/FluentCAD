"""Native mouse selection of complete and rectangular weighted Bézier caps."""
from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtCore, QtTest

from UI.model.sketch_rational_bezier_point_projection import (
    RATIONAL_BEZIER_DATUM_POINT_CLOSEST, RECTANGULAR_RATIONAL_BEZIER_DATUM_POINT_CLOSEST,
)
from test_rational_bezier_point_links import design, normal_source
from test_rectangular_bezier_point_links import top_cap
import test_native_spherical_patch_pair_pick as native


class NativeRationalBezierPointPickTest(TestCase):
    setUp = native.NativeSphericalPatchPairPickTest.setUp
    click_world = native.NativeSphericalPatchPairPickTest.click_world
    cleanup_sketch = native.NativeSphericalPatchPairPickTest.cleanup_sketch

    def test_native_mouse_switches_between_weighted_whole_and_trimmed_caps_and_undoes(self):
        graph, _, _, datum, _, receiver, full, trimmed, _, expected = design()
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position = [(5.7, 4.6, 39.), (5.7, 4.6, 0.), (0., 1., 0.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 11.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        baseline = self.manager.history_edit_graph.to_data()
        camera = self.plotter.camera_position
        with patch.object(self.owner.panel_inputs, 'getItem',
                          side_effect=lambda _host, _title, _label, entries, *_: (entries[1], True)):
            self.assertTrue(self.owner.start_sketch_surface_projection())
        panel = self.owner.sketch_modifier_panel
        session = self.manager.sketch_modifier
        panel.source.setCurrentIndex(panel.source.findData(datum.id))

        for support, mode, label in ((full, RATIONAL_BEZIER_DATUM_POINT_CLOSEST, 'на рациональной грани Безье'),
                                     (trimmed, RECTANGULAR_RATIONAL_BEZIER_DATUM_POINT_CLOSEST,
                                      'на обрезанной рациональной грани Безье')):
            panel.target.setCurrentIndex(panel.target.findData(support.id))
            self.assertIsNone(panel.face.currentData())
            QtTest.QTest.mouseClick(panel.pick_face, QtCore.Qt.LeftButton)
            self.assertIsNotNone(session.face_pick.actor)
            if support == trimmed:
                outside = normal_source((.08, .11), 0.)[0]
                self.click_world(outside)
                self.assertIsNone(panel.face.currentData())
                self.assertIsNotNone(session.face_pick.actor)
                self.assertFalse(panel.apply_button.isEnabled())
                self.assertFalse(session.markers)

            self.click_world(expected)
            self.assertEqual(panel.face.currentData(), top_cap(graph, support), panel.message.text())
            self.assertIsNone(session.face_pick.actor)
            self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
            self.assertIn(label, panel.message.text())
            self.assertEqual(session.review[1]['direction_mode'], mode)
            self.assertTrue(all(not actor.GetPickable() for actor in session.markers))
            for actual, wanted in zip(session.review[3], expected, strict=True):
                self.assertAlmostEqual(actual, wanted, places=7)
            self.assertEqual(self.plotter.camera_position, camera)
            self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)

        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        graph_after = self.manager.history_edit_graph
        (saved,) = graph_after.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['direction_mode'], RECTANGULAR_RATIONAL_BEZIER_DATUM_POINT_CLOSEST)
        for actual, wanted in zip(graph_after.results[receiver.id].linked_points[0], expected, strict=True):
            self.assertAlmostEqual(actual, wanted, places=7)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(self.manager.undo_solid())
