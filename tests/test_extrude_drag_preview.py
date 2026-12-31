"""Distance handles must not rebuild large solids while the mouse is held."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.extrude_dialog import ExtrudeDialog
from UI.main.extrude_drag_preview import ExtrudeDragPreview
from UI.main.extrude_handle import apply_handle_drag
from UI.model.ActionManager import ActionManager


class ExtrudeDragPreviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def viewport(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 400))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering = True
        plotter.camera_position = [(36, -42, 34), (0, 0, 3), (0, 0, 1)]
        return plotter

    def dialog(self, *, operation='cut'):
        plotter = self.viewport()
        manager = ActionManager(plotter)
        manager.current_part = cad.Pos(0, 0, 6) * cad.Box(10, 10, 12)
        manager.profiles = [{'face': cad.Face.make_rect(2, 2), 'name': 'rectangle'}]
        body = plotter.add_mesh(pv.Box(bounds=(-5, 5, -5, 5, 0, 12)), name='main_part', opacity=.84, render=False)
        dialog = ExtrudeDialog(manager, 0)
        self.addCleanup(dialog.reject)
        dialog.distance.setValue(10.)
        dialog.operation.setCurrentIndex(dialog.operation.findData(operation))
        dialog.flush_preview()
        self.assertIsNotNone(dialog.handle)
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        return dialog, body

    def test_new_distance_starts_at_zero_and_returning_to_zero_clears_the_cut(self):
        plotter = self.viewport()
        manager = ActionManager(plotter)
        manager.current_part = cad.Pos(0, 0, 6) * cad.Box(10, 10, 12)
        manager.profiles = [{'face': cad.Face.make_rect(2, 2), 'name': 'rectangle'}]
        body = plotter.add_mesh(pv.Box(bounds=(-5, 5, -5, 5, 0, 12)), name='main_part', render=False)
        with patch.object(manager, 'build_extrusion', wraps=manager.build_extrusion) as build:
            dialog = ExtrudeDialog(manager, 0)
            self.addCleanup(dialog.reject)
            ok = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
            self.assertEqual((dialog.distance.value(), dialog.second_distance.value()), (0., 0.))
            self.assertEqual(dialog.distance.text(), '0 mm')
            self.assertEqual(dialog.second_distance.text(), '0 mm')
            self.assertEqual(dialog.distance.textFromValue(4.5), '4' + dialog.distance.locale().decimalPoint() + '5')
            self.assertIsNotNone(dialog.handle)
            self.assertIn('extrude_arrow_primary', plotter.actors)
            self.assertFalse(ok.isEnabled())
            self.assertTrue(body.GetVisibility())
            self.assertEqual(dialog.message.text(), '')
            build.assert_not_called()
            dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
            self.assertTrue(dialog.distance.apply_input('4.537'))
            dialog.flush_preview()
            self.assertTrue(ok.isEnabled(), dialog.message.text())
            self.assertAlmostEqual(dialog.result_shape.volume, 1200. - 4. * 4.537)
            self.assertIn('extrude_preview', plotter.actors)
            dialog.distance.setValue(0.)
            dialog.accept()
            self.assertNotEqual(dialog.result(), QtWidgets.QDialog.Accepted)
            self.assertFalse(ok.isEnabled())
            self.assertIsNone(dialog.result_shape)
            self.assertNotIn('extrude_preview', plotter.actors)
            self.assertTrue(body.GetVisibility())
            self.assertIn('extrude_arrow_primary', plotter.actors)
            build.assert_called_once()

    def test_preview_checkbox_hides_result_and_material_overlay_without_stale_commit(self):
        dialog,body=self.dialog()
        manager=dialog.manager
        base=manager.current_part
        dialog.show_changes.setChecked(True)
        dialog.flush_preview()
        self.assertIn('operation_removed',manager.plotter.actors)
        dialog.show_result_preview.setChecked(False)
        self.assertTrue(body.GetVisibility())
        self.assertAlmostEqual(body.GetProperty().GetOpacity(),.84)
        self.assertFalse(dialog.show_changes.isEnabled())
        self.assertTrue(dialog.show_changes.isChecked())
        self.assertNotIn('operation_removed',manager.plotter.actors)
        self.assertNotIn('extrude_preview',manager.plotter.actors)
        self.assertIsNotNone(dialog.result_shape)
        dialog.distance.setValue(7.)
        self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        dialog.flush_preview()
        self.assertAlmostEqual(dialog.result_shape.volume,base.volume-28.,places=5)
        self.assertNotIn('extrude_preview',manager.plotter.actors)
        self.assertTrue(body.GetVisibility())
        dialog.show_result_preview.setChecked(True)
        self.assertTrue(dialog.show_changes.isEnabled())
        self.assertIn('operation_removed',manager.plotter.actors)
        dialog.show_changes.setChecked(False)
        dialog.flush_preview()
        self.assertIn('extrude_preview',manager.plotter.actors)
        dialog.show_result_preview.setChecked(False)
        dialog.accept()
        self.assertEqual(dialog.result(),QtWidgets.QDialog.Accepted)
        self.assertIs(manager.current_part,base)
        self.assertTrue(body.GetVisibility())

    def test_primitive_hidden_preview_skips_tessellation_and_refuses_invalid_size(self):
        from UI.main.extrude_dialog import PrimitiveDialog
        plotter=self.viewport()
        manager=ActionManager(plotter)
        with patch('UI.main.extrude_dialog.create_operation_handles',return_value=None):
            dialog=PrimitiveDialog(manager,'sphere')
        self.addCleanup(dialog.reject)
        self.assertIn('extrude_preview',plotter.actors)
        self.assertIsNotNone(dialog.result_shape)
        dialog.show_result_preview.setChecked(False)
        with patch.object(dialog,'preview_mesh',wraps=dialog.preview_mesh) as mesh:
            dialog.dimensions[0].setValue(4.)
            dialog.flush_preview()
            self.assertAlmostEqual(dialog.result_shape.volume,4./3.*np.pi*4.**3,places=5)
            self.assertNotIn('extrude_preview',plotter.actors)
            mesh.assert_not_called()
            dialog.dimensions[0].setValue(0.)
            dialog.flush_preview()
            self.assertIsNone(dialog.result_shape)
            self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
            dialog.dimensions[0].setValue(5.)
            dialog.flush_preview()
            self.assertIsNotNone(dialog.result_shape)
            mesh.assert_not_called()
            dialog.show_result_preview.setChecked(True)
            mesh.assert_called_once()
            self.assertIn('extrude_preview',plotter.actors)

    def test_hidden_preview_keeps_distance_handle_but_no_transient_guide(self):
        dialog,body=self.dialog()
        plotter=dialog.manager.plotter
        dialog.show_result_preview.setChecked(False)
        handle=dialog.handle
        base=dialog.manager.current_part
        handle.start_drag()
        apply_handle_drag(handle,dialog.distance,0.,4.)
        handle.sync(render=False)
        self.assertNotIn(ExtrudeDragPreview.name,plotter.actors)
        self.assertNotIn('extrude_preview',plotter.actors)
        self.assertTrue(body.GetVisibility())
        self.assertIsNone(dialog.result_shape)
        handle.end_drag()
        self.assertAlmostEqual(dialog.result_shape.volume,base.volume-16.,places=5)
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        self.assertTrue(body.GetVisibility())

    def test_drag_timer_only_updates_the_guide_and_release_builds_final_cut(self):
        dialog, body = self.dialog()
        manager, handle = dialog.manager, dialog.handle
        base = manager.current_part
        with patch.object(manager, 'build_extrusion', wraps=manager.build_extrusion) as exact:
            handle._pointer_position = (300., 200.)
            handle.start_drag()
            for distance in (3., 4., 7.):
                self.assertTrue(apply_handle_drag(handle, dialog.distance, 0., distance))
                # Deliver both the motion timer and the old exact-preview deadline.
                QtTest.QTest.qWait(65)
                guide = manager.plotter.actors[ExtrudeDragPreview.name]
                if distance == 3.:
                    first_guide = guide
                    mesh = guide.mapper.dataset
                self.assertIs(guide, first_guide)
                self.assertEqual(guide.mapper.dataset.GetAddressAsString(''), mesh.GetAddressAsString(''))
                self.assertAlmostEqual(guide.GetBounds()[5], distance)
                self.assertFalse(guide.GetPickable())
                self.assertTrue(body.GetVisibility())
                self.assertIsNone(dialog.result_shape)
            dialog.accept()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.Rejected)
            exact.assert_not_called()
            handle.end_drag()
            exact.assert_called_once()
            self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
            self.assertAlmostEqual(dialog.result_shape.volume, base.volume - 28, places=5)
            self.assertIs(manager.current_part, base)
            self.assertNotIn(ExtrudeDragPreview.name, manager.plotter.actors)
            self.assertIn('extrude_preview', manager.plotter.actors)
            self.assertFalse(body.GetVisibility())
            self.assertAlmostEqual(body.GetProperty().GetOpacity(), .84)

    def test_cancel_during_drag_does_not_replace_stock_or_leave_drag_actors(self):
        dialog, body = self.dialog()
        handle = dialog.handle
        with patch.object(dialog.manager, 'build_extrusion', wraps=dialog.manager.build_extrusion) as exact:
            handle.start_drag()
            apply_handle_drag(handle, dialog.distance, 0., 4.)
            handle.sync(render=False)
            self.assertIn(ExtrudeDragPreview.name, dialog.manager.plotter.actors)
            dialog.reject()
            QtTest.QTest.qWait(65)
            exact.assert_not_called()
        self.assertNotIn(ExtrudeDragPreview.name, dialog.manager.plotter.actors)
        self.assertNotIn('extrude_preview', dialog.manager.plotter.actors)
        self.assertTrue(body.GetVisibility())
        self.assertAlmostEqual(body.GetProperty().GetOpacity(), .84)

    def test_distance_gesture_suspends_only_active_idle_render_timer(self):
        dialog, _ = self.dialog()
        handle = dialog.handle
        timer = QtCore.QTimer(dialog)
        timer.setInterval(37)
        pv.set_new_attribute(dialog.manager.plotter, "render_timer", timer)
        timer.start()
        handle.start_drag()
        self.assertFalse(timer.isActive())
        handle.start_drag()  # A repeated start must not forget the original timer.
        self.assertFalse(timer.isActive())
        with patch.object(dialog.manager.plotter, 'render') as render:
            apply_handle_drag(handle, dialog.distance, 0., 4.)
            QtTest.QTest.qWait(70)
            self.assertTrue(render.called, 'Explicit handle redraw must still run')
            self.assertFalse(timer.isActive())
        handle.end_drag()
        self.assertTrue(timer.isActive())
        self.assertEqual(timer.interval(), 37)
        timer.stop()
        handle.start_drag()
        handle.end_drag()
        self.assertFalse(timer.isActive(), 'An opted-out idle renderer was started')

    def test_cancel_restores_idle_renderer_without_leaking_a_delayed_update(self):
        dialog, _ = self.dialog()
        handle = dialog.handle
        timer = QtCore.QTimer(dialog)
        timer.start(50)
        pv.set_new_attribute(dialog.manager.plotter, "render_timer", timer)
        handle.start_drag()
        self.assertFalse(timer.isActive())
        apply_handle_drag(handle, dialog.distance, 0., 3.)
        with patch.object(dialog.manager, 'build_extrusion', wraps=dialog.manager.build_extrusion) as builds:
            dialog.reject()
            self.assertTrue(timer.isActive())
            QtTest.QTest.qWait(60)
            builds.assert_not_called()
        self.assertNotIn(ExtrudeDragPreview.name, dialog.manager.plotter.actors)

    def test_guide_caps_follow_an_oblique_profile_without_reflection(self):
        plotter = self.viewport()
        plane = cad.Plane(origin=(40., -3., 8.), z_dir=(1., 1., 1.))
        face = plane.from_local_coords(cad.Face.make_rect(2, 3))
        normal, origin = np.asarray(tuple(plane.z_dir)), np.asarray(tuple(plane.origin))
        guide = ExtrudeDragPreview(plotter, (face,), normal, origin, 'join')
        self.addCleanup(guide.close)
        points = np.array(guide.actor.mapper.dataset.points)
        for limits in ((2., 12.), (-5., 0.), (-3., 4.)):
            self.assertTrue(guide.update(*limits))
            mapped = np.array([guide.transform.TransformPoint(point) for point in points])
            along = (mapped - origin) @ normal
            np.testing.assert_allclose((along.min(), along.max()), limits, atol=1e-5)
            np.testing.assert_allclose((mapped - origin - points) @ (np.eye(3) - np.outer(normal, normal)), 0., atol=1e-6)
        self.assertFalse(guide.update(0., 0.))
        self.assertFalse(guide.actor.GetVisibility())

    def test_symmetric_whole_and_opposite_handle_share_the_offset_origin(self):
        dialog, _ = self.dialog(operation='new_body')
        dialog.start.setCurrentIndex(dialog.start.findData('offset'))
        dialog.offset.setValue(2.)
        dialog.direction.setCurrentIndex(dialog.direction.findData('symmetric'))
        dialog.measurement.setCurrentIndex(dialog.measurement.findData('whole'))
        dialog.flush_preview()
        handle = dialog.handle
        handle.start_drag('opposite')
        apply_handle_drag(handle, dialog.distance, 0., 8.)
        handle.sync(render=False)
        guide = dialog.manager.plotter.actors[ExtrudeDragPreview.name]
        np.testing.assert_allclose(guide.GetBounds()[4:], (-2., 6.))
        handle.end_drag()
        dialog.direction.setCurrentIndex(dialog.direction.findData('two'))
        dialog.flush_preview()
        handle.start_drag('opposite')
        apply_handle_drag(handle, dialog.second_distance, 0., 3.)
        handle.sync(render=False)
        guide = dialog.manager.plotter.actors[ExtrudeDragPreview.name]
        np.testing.assert_allclose(guide.GetBounds()[4:], (-1., 10.))
        handle.end_drag()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())

    def test_non_prismatic_drag_leaves_arrow_active_and_defers_exact_preview(self):
        dialog, body = self.dialog(operation='new_body')
        dialog.taper.setValue(6.)
        dialog.flush_preview()
        handle = dialog.handle
        with patch.object(dialog.manager, 'build_extrusion', wraps=dialog.manager.build_extrusion) as exact:
            handle.start_drag()
            apply_handle_drag(handle, dialog.distance, 0., 4.)
            handle.sync(render=False)
            self.assertIn('Release', dialog.message.text())
            self.assertTrue(body.GetVisibility())
            self.assertNotIn(ExtrudeDragPreview.name, dialog.manager.plotter.actors)
            exact.assert_not_called()
            handle.end_drag()
            exact.assert_called_once()
            self.assertIsNotNone(dialog.result_shape, dialog.message.text())


if __name__ == '__main__':
    unittest.main()
