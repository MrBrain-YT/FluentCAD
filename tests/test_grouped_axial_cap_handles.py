"""One arrow edits the active signed cap group, never its neighbors."""
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.axial_cap_handle import ARROW
from UI.main.face_edit_dialog import FaceEditDialog
from UI.model.move_axial_caps import CAP_NORMAL_DISTANCE
from UI.model.move_face_groups import MOVE_FACE_GROUPS
from UI.model.snapshot import load_snapshot, save_snapshot
import test_axial_cap_viewport_handle as native_fixture


class GroupedAxialCapHandlesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def viewport(self, **options):
        return native_fixture.AxialCapViewportHandleTest.viewport(self, **options)

    def press(self, view, control):
        return native_fixture.AxialCapViewportHandleTest.press(self, view, control)

    def opposite(self, shape, *, second=False):
        return next(index for index, face in enumerate(shape.faces())
                    if face.geom_type == cad.GeomType.PLANE and face.normal_at().Z < -.999
                    and (face.center().X > 20.) == second)

    def append_group(self, dialog, index, initial):
        dialog.set_list.add_button.click()
        self.assertEqual(dialog.role, 'targets')
        dialog.seeds.add(index)
        dialog.toggle_targets()
        dialog.cap_local.setChecked(True)
        self.assertTrue(dialog.cap_distance.apply_input(initial))
        dialog.refresh()
        self.assertEqual(dialog.indices(), (index,))

    def select(self, dialog, row):
        table = dialog.set_list.table
        table.setCurrentItem(table.topLevelItem(row))
        self.assertEqual(dialog.active_set, row)

    def drag(self, view, handle, delta):
        head = self.press(view, handle)
        end = view.qt_point(head + handle.normal * delta)
        QtTest.QTest.mouseMove(view, end)
        QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=end)

    def rendered_gesture_owner(self, view, dialog, index):
        handle = dialog.cap_handle
        self.assertIsNotNone(handle)
        self.assertEqual(handle.index, index)
        self.assertIs(handle.group, dialog.face_sets[dialog.active_set])
        # Only the active arrow has native props, not one per group.
        actors = view._fluent_arrow_actors[ARROW]
        self.assertEqual(len(actors), 2)
        return handle

    def test_pierced_opposed_caps_drag_independent_signed_values_and_one_undo(self):
        view, manager, dialog, top = self.viewport()
        baseline = manager.parametric_graph.to_data()
        manager.move_increments = {'enabled': True, 'distance_mm': 1., 'angle_deg': 5.}
        bottom = self.opposite(manager.current_part)
        self.assertTrue(dialog.cap_distance.apply_input('1'))
        dialog.refresh()
        old_handle = dialog.cap_handle
        self.append_group(dialog, bottom, '-1')
        self.assertIsNone(old_handle.hit_filter.handle)
        active = self.rendered_gesture_owner(view, dialog, bottom)
        self.drag(view, active, -1.8)
        self.assertEqual(dialog.cap_distance.value(), -3.)
        self.assertEqual(dialog.face_sets[0]['motion'][CAP_NORMAL_DISTANCE], 1.)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.select(dialog, 0)
        self.assertIsNone(active.hit_filter.handle)
        new = self.rendered_gesture_owner(view, dialog, top)
        np.testing.assert_array_equal(new.normal, [0., 0., 1.])
        self.assertEqual(dialog.cap_distance.value(), 1.)
        self.drag(view, new, 1.1)
        self.assertEqual(dialog.cap_distance.value(), 2.)
        table = dialog.set_list.table
        self.assertEqual(table.topLevelItem(0).text(1), 'Вдоль нормали')
        self.assertEqual(table.topLevelItem(0).text(2), '+2 mm')
        self.assertEqual(table.topLevelItem(1).text(2), '-3 mm')
        record = dialog.candidate.features[-1]
        rows = record.parameters[MOVE_FACE_GROUPS]
        self.assertEqual([x[CAP_NORMAL_DISTANCE] for x in rows], [2., -3.])
        for row in rows:
            ref, = row['target_faces']
            self.assertTrue(ref['body_frame'])
            self.assertFalse(ref['track_survivors'])
        edited = dialog.result_shape
        self.assertAlmostEqual(edited.bounding_box().min.Z, 3.)
        self.assertAlmostEqual(edited.bounding_box().max.Z, 12.)
        self.assertAlmostEqual(edited.volume, (17.*12. - 4. * pi) * 9., places=6)
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertFalse(manager.graph_undo)
        dialog.accept()
        manager.install_parametric_graph(dialog.candidate)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertNotIn(ARROW, view._fluent_arrow_actors)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Opposed active groups.fcad')
            save_snapshot(snapshot, manager.current_part, [], [], feature_graph=manager.parametric_graph)
            read = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(read.to_data(), manager.parametric_graph.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)

    def test_switch_during_drag_cannot_deposit_distance_into_formula_or_neighbor(self):
        view, manager, dialog, top = self.viewport()
        original = manager.parametric_graph.to_data()
        self.assertTrue(dialog.cap_distance.apply_input('Travel'))
        dialog.refresh()
        self.assertIsNone(dialog.cap_handle)
        bottom = self.opposite(manager.current_part)
        self.append_group(dialog, bottom, '-1')
        old = self.rendered_gesture_owner(view, dialog, bottom)
        head = self.press(view, old)
        end = view.qt_point(head + old.normal * 2.)
        QtTest.QTest.mouseMove(view, end)
        self.assertGreater(old.gesture.pending, .75)
        self.select(dialog, 0)
        self.assertIsNone(old.gesture)
        self.assertIsNone(old.hit_filter.active)
        self.assertIsNone(dialog.cap_handle)
        self.assertNotIn(ARROW, view._fluent_arrow_actors)
        QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=end)
        self.assertEqual(dialog.indices(), (top,))
        self.assertEqual(dialog.cap_distance.stored_expression(), 'Travel')
        self.assertEqual(dialog.cap_distance.value(), 1.25)
        self.assertEqual(dialog.set_list.table.topLevelItem(0).text(2), 'Travel')
        self.select(dialog, 1)
        self.assertEqual(dialog.cap_distance.value(), -1.)
        self.assertIsNot(dialog.cap_handle, old)
        self.assertEqual(manager.parametric_graph.to_data(), original)
        dialog.reject()
        self.assertNotIn(ARROW, view._fluent_arrow_actors)

    def test_review_uses_document_units_and_keeps_a_long_expression_in_the_tooltip(self):
        view, manager, dialog, top = self.viewport(units='cm')
        dialog.cap_distance.setLocale(QtCore.QLocale(QtCore.QLocale.Language.Russian, QtCore.QLocale.Country.Russia))
        bottom = self.opposite(manager.current_part)
        self.assertTrue(dialog.cap_distance.apply_input('0,2'))
        dialog.refresh()
        self.assertEqual(dialog.cap_distance.value(), 2.)
        expression = 'Travel + 0 mm + 0 mm + 0 mm + 0 mm'
        self.append_group(dialog, bottom, expression)
        table = dialog.set_list.table
        self.assertEqual(table.topLevelItem(0).text(2), '+0,2 cm')
        self.assertEqual(table.topLevelItem(1).toolTip(2), expression)
        self.assertLessEqual(len(table.topLevelItem(1).text(2)), 24)
        self.assertEqual(dialog.cap_distance.stored_expression(), expression)
        self.assertIsNone(dialog.cap_handle)
        self.select(dialog, 0)
        self.rendered_gesture_owner(view, dialog, top)
        self.assertAlmostEqual(dialog.candidate.features[-1].parameters[MOVE_FACE_GROUPS][0][CAP_NORMAL_DISTANCE], 2.)

    def test_groups_across_two_bodies_reopen_and_ambiguous_duplicates_hide_arrow(self):
        view, manager, dialog, top = self.viewport(second_body=True)
        graph = manager.parametric_graph
        second = self.opposite(manager.current_part, second=True)
        self.assertTrue(dialog.cap_distance.apply_input('1.5'))
        dialog.refresh()
        self.append_group(dialog, second, '2')
        active = self.rendered_gesture_owner(view, dialog, second)
        self.assertNotEqual(dialog.candidate.features[-1].parameters[MOVE_FACE_GROUPS][0]['target_faces'][0]['body_id'],
                            active.reference['body_id'])
        preview = dialog.result_shape
        untouched_side, moved_side = sorted(preview.solids(), key=lambda solid: solid.center().X)
        self.assertAlmostEqual(untouched_side.bounding_box().max.Z, 11.5)
        self.assertAlmostEqual(moved_side.bounding_box().min.Z, -2.)
        self.assertAlmostEqual(moved_side.bounding_box().max.Z, 8.)
        feature = dialog.candidate.features[-1]
        dialog.accept()
        manager.install_parametric_graph(dialog.candidate)
        edited = FaceEditDialog(manager, 'move_planar_faces', editing=feature)
        self.addCleanup(edited.reject)
        self.rendered_gesture_owner(view, edited, top)
        self.select(edited, 1)
        self.rendered_gesture_owner(view, edited, second)
        self.assertEqual(edited.cap_distance.value(), 2.)
        self.assertTrue(edited.ok.isEnabled(), edited.message.text())
        edited.seeds.clear()
        edited.seeds.add(top)
        edited.refresh()
        self.assertIsNone(edited.cap_handle)
        self.assertFalse(edited.ok.isEnabled())
        self.select(edited, 0)
        self.assertIsNone(edited.cap_handle)
        edited.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())


if __name__ == '__main__':
    unittest.main()
