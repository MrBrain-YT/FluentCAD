"""A native cap drag is one exact transactional edit, not a rigid face mesh move."""
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.axial_cap_handle import ARROW
from UI.main.face_edit_dialog import FaceEditDialog
from UI.main.shell_language import ShellLanguage
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import FeatureGraph
from UI.model.move_axial_caps import CAP_NORMAL_DISTANCE, MOVE_AXIAL_CAPS
from UI.model.snapshot import load_snapshot, save_snapshot
from test_free_move_screen_grip import Viewport
from test_move_native_axial_caps import cap_index
from test_round_face_modifications import _frozen


class AxialCapViewportHandleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def viewport(self, *, inward=False, parallel=True, select=True, hidden=False, second_body=False, units='mm'):
        view = Viewport()
        view.resize(620, 480)
        view.setMouseTracking(True)
        ratio = view.devicePixelRatioF()
        plotter = view.scene = pv.Plotter(off_screen=True, window_size=(round(620 * ratio), round(480 * ratio)))
        self.addCleanup(plotter.close)
        self.addCleanup(view.close)
        view.show()
        self.app.processEvents()
        manager = ActionManager(view)
        manager.document_units = units
        box = cad.Solid.make_box(17., 12., 10.)
        bore = cad.Solid.make_cylinder(2., 10., cad.Plane((6., 6., 0.)))
        stock = box.cut(bore)
        if second_body:
            stock = cad.Part([stock, cad.Solid.make_box(6., 6., 8., cad.Plane((26., 0., 0.)))])
        graph = FeatureGraph([_frozen(stock)], {'Travel': 1.25})
        manager.install_parametric_graph(graph, reset_history=True)
        shape = manager.current_part
        normal = cad.Vector(0, 0, -1 if inward else 1)
        cap = next(index for index, face in enumerate(shape.faces())
                   if face.geom_type == cad.GeomType.PLANE and face.normal_at().dot(normal) > .999
                   and (not second_body or face.center().X < 17.))
        if select:
            manager.selected_face_ids = {cap}
        anchor = np.array(tuple(shape.faces()[cap].center()))
        view.camera_position = [tuple(anchor + [22., -33., -26. if inward else 26.]), tuple(anchor), (0., 0., 1.)]
        view.camera.SetParallelProjection(parallel)
        view.camera.SetParallelScale(15.)
        manager.refresh_camera_clipping()
        language = ShellLanguage(SimpleNamespace(window=view))
        language.locale = 'Russian'
        hidden_ids = graph.body_names[graph.latest_solid_id] if hidden else ()
        dialog = FaceEditDialog(manager, 'move_planar_faces', translate=language.text, hidden_body_ids=hidden_ids)
        self.addCleanup(dialog.reject)
        dialog.axial_caps.setChecked(True)
        dialog.cap_local.setChecked(True)
        plotter.show(auto_close=False)
        return view, manager, dialog, cap

    def press(self, view, handle):
        head = np.mean(handle.hit_filter.segments['normal'], axis=0)
        start = view.qt_point(head)
        QtTest.QTest.mousePress(view, QtCore.Qt.LeftButton, pos=start)
        self.assertEqual(handle.hit_filter.active, 'normal')
        self.assertIsNotNone(handle.gesture)
        return head

    def test_outward_drag_guides_then_rebuilds_hole_and_saves_in_one_undo(self):
        view, manager, dialog, cap = self.viewport(parallel=False)
        original = manager.parametric_graph.to_data()
        self.assertFalse(dialog.ok.isEnabled())  # Zero displacement doesn't produce a result.
        handle = dialog.cap_handle
        self.assertEqual(handle.index, cap)
        self.assertIn('внешней нормали', dialog.hint.text())
        actor = view._fluent_arrow_actors[ARROW][-1]
        self.assertTrue(view._fluent_overlay_renderer.HasViewProp(actor))
        head = self.press(view, handle)
        end = view.qt_point(head + 2. * handle.normal)
        with patch.object(dialog, 'refresh', wraps=dialog.refresh) as refresh:
            QtTest.QTest.mouseMove(view, end)
            self.assertAlmostEqual(handle.gesture.pending, 2., delta=.12)
            self.assertEqual(dialog.cap_distance.value(), 0.)
            self.assertFalse(dialog.ok.isEnabled())
            self.assertIsNone(dialog.candidate)
            self.assertEqual(manager.parametric_graph.to_data(), original)
            refresh.assert_not_called()
            QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=end)
            refresh.assert_called_once_with()
        self.assertIsNone(handle.gesture)
        self.assertIsNone(handle.hit_filter.active)
        self.assertIs(dialog.cap_handle, handle)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        step = dialog.candidate.features[-1]
        travel = step.parameters[CAP_NORMAL_DISTANCE]
        self.assertAlmostEqual(travel, 2., delta=.12)
        self.assertIs(step.parameters[MOVE_AXIAL_CAPS], True)
        reference, = step.parameters['target_faces']
        self.assertTrue(reference['body_frame'])
        self.assertFalse(reference['track_survivors'])
        self.assertEqual(reference, handle.reference)
        self.assertAlmostEqual(dialog.result_shape.volume, (17. * 12. - 4. * pi) * (10. + travel), places=5)
        new_face = dialog.result_shape.faces()[cap_index(dialog.result_shape, cad.Vector(0, 0, 1))]
        hole, = new_face.inner_wires()
        self.assertAlmostEqual(hole.edges()[0].radius, 2.)
        dialog.accept()
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
        self.assertNotIn(ARROW, view._fluent_arrow_actors)
        manager.install_parametric_graph(dialog.candidate)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Moved axial cap.fcad')
            save_snapshot(snapshot, manager.current_part, [], [], feature_graph=manager.parametric_graph)
            read = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(read.to_data(), manager.parametric_graph.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original)

    def test_negative_travel_on_the_bottom_keeps_normal_sign_and_cancels(self):
        view, manager, dialog, _ = self.viewport(inward=True)
        manager.move_increments = {'enabled': True, 'distance_mm': 1., 'angle_deg': 5.}
        shape = manager.current_part
        handle = dialog.cap_handle
        np.testing.assert_array_equal(handle.normal, [0., 0., -1.])
        head = self.press(view, handle)
        end = view.qt_point(head - 2.3 * handle.normal)
        QtTest.QTest.mouseMove(view, end)
        QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=end)
        self.assertEqual(dialog.cap_distance.value(), -2.)
        self.assertAlmostEqual(dialog.result_shape.bounding_box().min.Z, 2.)
        self.assertAlmostEqual(dialog.result_shape.bounding_box().max.Z, 10.)
        moved_bottom = dialog.result_shape.faces()[cap_index(dialog.result_shape, cad.Vector(0, 0, -1))]
        hole, = moved_bottom.inner_wires()
        np.testing.assert_allclose(tuple(hole.edges()[0].arc_center), (6., 6., 2.), atol=1e-8)
        dialog.reject()
        self.assertIs(manager.current_part, shape)
        self.assertTrue(view.actors['main_part'].GetVisibility())
        self.assertNotIn(ARROW, view._fluent_arrow_actors)

    def test_expression_picking_and_multiple_caps_suppress_only_the_handle(self):
        view, manager, dialog, cap = self.viewport(select=False)
        self.assertIsNone(dialog.cap_handle)
        dialog.seeds.add(cap)
        dialog.toggle_targets()
        self.assertIsNotNone(dialog.cap_handle)
        self.assertTrue(dialog.cap_distance.apply_input('Travel'))
        dialog.refresh()
        self.assertIsNone(dialog.cap_handle)
        self.assertTrue(dialog.ok.isEnabled())
        self.assertEqual(dialog.candidate.features[-1].parameters[CAP_NORMAL_DISTANCE], 'Travel')
        self.assertTrue(dialog.cap_distance.apply_input('1.25'))
        dialog.refresh()
        self.assertIsNotNone(dialog.cap_handle)
        bottom = cap_index(manager.current_part, cad.Vector(0, 0, -1))
        dialog.seeds.add(bottom)
        dialog.refresh()
        self.assertIsNone(dialog.cap_handle)
        self.assertNotIn(ARROW, view._fluent_arrow_actors)
        self.assertTrue(dialog.ok.isEnabled())

    def test_hidden_and_invalid_geometry_cannot_gain_an_arrow(self):
        view, manager, dialog, cap = self.viewport(hidden=True)
        self.assertIsNone(dialog.cap_handle)
        self.assertFalse(dialog._cap_witnesses)
        # A hole wall isn't a valid planar cap even if assigned indirectly.
        bore = next(i for i, face in enumerate(manager.current_part.faces()) if face.geom_type == cad.GeomType.CYLINDER)
        dialog.hidden.clear()
        dialog.seeds.clear()
        dialog.seeds.add(bore)
        dialog.refresh()
        self.assertIsNone(dialog.cap_handle)
        self.assertIsNone(dialog._cap_witnesses[bore])
        self.assertFalse(dialog.ok.isEnabled())

    def test_delivered_hover_changes_only_arrow_and_escape_discards_gesture(self):
        view, manager, dialog, _ = self.viewport()
        baseline = manager.parametric_graph.to_data()
        handle = dialog.cap_handle
        actor = view._fluent_arrow_actors[ARROW][-1]
        default = actor.GetProperty().GetColor()
        head = np.mean(handle.hit_filter.segments['normal'], axis=0)

        def move(point):
            # Send the actual Qt event through the viewport's filters, so
            # assertion timing doesn't depend on X11 cursor warping.
            pos = QtCore.QPointF(point)
            event = QtGui.QMouseEvent(QtCore.QEvent.MouseMove, pos, pos, QtCore.Qt.NoButton,
                                      QtCore.Qt.NoButton, QtCore.Qt.NoModifier)
            self.app.sendEvent(view, event)

        move(view.qt_point(head))
        self.assertTrue(handle.hovered)
        self.assertNotEqual(actor.GetProperty().GetColor(), default)
        self.assertIs(actor, view._fluent_arrow_actors[ARROW][-1])
        move(QtCore.QPoint(3, 3))
        self.assertFalse(handle.hovered)
        self.assertEqual(actor.GetProperty().GetColor(), default)
        self.press(view, handle)
        end = view.qt_point(head + handle.normal * 2.)
        QtTest.QTest.mouseMove(view, end)
        self.assertGreater(handle.gesture.pending, 1.5)
        QtTest.QTest.keyClick(dialog, QtCore.Qt.Key_Escape)
        QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=end)
        self.assertIsNone(dialog.cap_handle)
        self.assertIsNone(handle.hit_filter.active)
        self.assertNotIn(ARROW, view._fluent_arrow_actors)
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertFalse(manager.graph_undo)

    def test_view_changes_and_invalid_release_never_apply_a_stale_shape(self):
        view, manager, dialog, _ = self.viewport()
        original = manager.parametric_graph.to_data()
        handle = dialog.cap_handle
        head = self.press(view, handle)
        target = view.qt_point(head + 3. * handle.normal)
        QtTest.QTest.mouseMove(view, target)
        view.camera.SetParallelScale(16.)
        QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=target)
        self.assertEqual(dialog.cap_distance.value(), 0.)
        self.assertFalse(dialog.ok.isEnabled())
        self.assertIsNone(dialog.candidate)
        self.assertEqual(manager.parametric_graph.to_data(), original)
        head = self.press(view, handle)
        invalid = view.qt_point(head - 11. * handle.normal)
        QtTest.QTest.mouseMove(view, invalid)
        QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=invalid)
        self.assertLess(dialog.cap_distance.value(), -10.)
        self.assertIsNone(dialog.candidate)
        self.assertFalse(dialog.ok.isEnabled())
        self.assertEqual(manager.parametric_graph.to_data(), original)


if __name__ == '__main__':
    unittest.main()
