"""A native pointer can choose the exact multi-span B-spline cap, not an off-face hit."""
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_rational_bspline_point_projection import RATIONAL_BSPLINE_DATUM_POINT_CLOSEST
import test_native_spherical_patch_pair_pick as native
from test_rational_bspline_point_links import design, top


class NativeRationalBSplinePointPickTest(TestCase):
    setUp = native.NativeSphericalPatchPairPickTest.setUp
    click_world = native.NativeSphericalPatchPairPickTest.click_world
    cleanup_sketch = native.NativeSphericalPatchPairPickTest.cleanup_sketch

    def test_selects_weighted_cap_by_mouse_and_rebuilds_across_a_native_knot(self):
        full_graph, surface, _, _, datum, _, receiver, cap, *_ = design()
        included = {datum.id, cap.id, receiver.id, receiver.input_id}
        graph = FeatureGraph([step for step in full_graph.features if step.id in included])
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position = [(0., 3., 27.), (0., 3., 0.), (0., 1., 0.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 7.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        baseline = self.manager.history_edit_graph.to_data()
        camera = self.plotter.camera_position
        with patch.object(self.owner.panel_inputs, 'getItem',
                          side_effect=lambda _host, _title, _label, entries, *_: (entries[1], True)):
            self.assertTrue(self.owner.start_sketch_surface_projection())
        panel = self.owner.sketch_modifier_panel
        session = panel.session
        panel.source.setCurrentIndex(panel.source.findData(datum.id))
        panel.target.setCurrentIndex(panel.target.findData(cap.id))
        self.assertIsNone(panel.face.currentData())
        QtTest.QTest.mouseClick(panel.pick_face, QtCore.Qt.LeftButton)
        self.assertIsNotNone(session.face_pick.actor)
        self.click_world((5.2, 3., 0.))
        self.assertIsNone(panel.face.currentData())
        self.assertIsNotNone(session.face_pick.actor)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertFalse(session.markers)
        # Pick the other side of the knot from where the source lands.
        # The projected result is bounded by the full face, not the hit cell.
        self.click_world(surface.Value(4.4, 1.4).Coord())
        self.assertEqual(panel.face.currentData(), top(graph, cap), panel.message.text())
        self.assertIsNone(session.face_pick.actor)
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertIn('на рациональной грани B-сплайна', panel.message.text())
        self.assertTrue(all(not actor.GetPickable() for actor in session.markers))
        expected = cad.Vector(surface.Value(2.7, -.3).Coord())
        self.assertLess((cad.Vector(session.review[3])-expected).length, 2.e-8)
        self.assertEqual(self.plotter.camera_position, camera)
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)

        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        applied = self.manager.history_edit_graph
        (link,) = applied.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_mode'], RATIONAL_BSPLINE_DATUM_POINT_CLOSEST)
        self.assertEqual(link['target_face']['feature_id'], cap.id)
        self.assertLess((applied.results[receiver.id].linked_points[0]-expected).length, 2.e-8)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(self.manager.undo_solid())
