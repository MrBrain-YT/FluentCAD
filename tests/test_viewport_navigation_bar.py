"""Navigation toolbar controls fit narrow views without becoming inaccessible."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

import numpy as np
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
import vtk

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.content import LayoutManager
from UI.main.mouse_navigation import MouseNavigation
from UI.main.selection_summary import SelectionSummary
from UI.main.theme import apply_theme
from UI.model.ActionManager import ActionManager


class ViewportNavigationBarTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.owner = owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        viewport = owner.viewport = owner.plotter = QtWidgets.QWidget(owner.window)
        viewport.setFocusPolicy(QtCore.Qt.StrongFocus)
        owner.window.setCentralWidget(viewport)
        owner.window.resize(760, 420)
        owner.report_status = Mock()
        owner.settings = Mock()
        owner.preferences = {}
        owner.tool_tabs = None
        owner.timeline_preview = None
        owner.action_manager = ActionManager(viewport)
        owner.action_manager.status_callback = Mock()
        owner.view_menu = QtWidgets.QMenu()
        self.fit = Mock()
        fit = QtGui.QAction('Fit', owner.window)
        fit.triggered.connect(self.fit)
        owner.command_actions = {'fit': fit}
        renderer = viewport.renderer = vtk.vtkRenderer()
        render_window = viewport.ren_win = vtk.vtkGenericOpenGLRenderWindow()
        render_window.AddRenderer(renderer)
        render_window.SetSize(760, 420)
        camera = viewport.camera = renderer.GetActiveCamera()
        camera.ParallelProjectionOn()
        camera.SetParallelScale(3)
        camera.SetPosition(0, 0, 10)
        camera.SetFocalPoint(0, 0, 0)
        camera.SetClippingRange(.1, 100)
        viewport.actors = {}
        viewport.render = Mock()
        owner.mouse_navigation = MouseNavigation(viewport, owner.action_manager)
        owner.add_viewport_navigation()
        owner.mouse_navigation.mode_changed.connect(owner.sync_navigation_mode)
        owner.window.show()
        self.app.processEvents()

    def send(self, kind, xy, *, buttons=QtCore.Qt.LeftButton):
        button = QtCore.Qt.NoButton if kind == QtCore.QEvent.MouseMove else QtCore.Qt.LeftButton
        point = QtCore.QPointF(*xy)
        event = QtGui.QMouseEvent(kind, point, point, button, buttons, QtCore.Qt.NoModifier)
        self.app.sendEvent(self.owner.plotter, event)

    def test_selection_summary_stays_bottom_right_and_clear_of_navigation(self):
        owner = self.owner
        manager = owner.action_manager
        summary = SelectionSummary(owner.viewport, manager, Mock())
        manager.selected_face_ids = {0}
        manager.current_part = Mock()
        manager.current_part.faces.return_value = [Mock(area=2524.)]
        summary.refresh()
        self.app.processEvents()
        self.assertTrue(summary.isVisible())
        self.assertIn('2524', summary.label.text())
        for width, height in ((1300, 700), (440, 300), (960, 450)):
            owner.window.resize(width, height)
            self.app.processEvents()
            bounds = owner.viewport.rect()
            self.assertEqual(summary.geometry().right(), bounds.right() - 12)
            self.assertFalse(summary.geometry().intersects(owner.navigation.geometry()))
            if width > 440:
                self.assertEqual(summary.geometry().bottom(), bounds.bottom() - 12)
        manager.selected_face_ids = {0, 1}
        summary.refresh()
        self.app.processEvents()
        self.assertEqual(summary.geometry().right(), owner.viewport.rect().right() - 12)
        manager.selected_face_ids.clear()
        summary.refresh()
        self.assertTrue(summary.isHidden())

    def test_control_order_centering_themes_and_narrow_overflow(self):
        owner = self.owner
        bar = owner.navigation
        self.assertEqual(list(bar.controls), ['orbit', 'look_at', 'pan', 'zoom', 'fit', 'display', 'grid', 'viewports'])
        self.assertTrue(all(control.button.isVisible() for control in bar.controls.values()))
        self.assertTrue(bar.overflow.isHidden())
        self.assertLessEqual(abs(bar.geometry().center().x() - owner.viewport.rect().center().x()), 1)
        for dark in (True, False):
            with self.subTest(dark=dark):
                apply_theme(owner.window, dark)
                owner.window.resize(145, 275)
                self.app.processEvents()
                self.assertTrue(bar.overflow.isVisible())
                self.assertLessEqual(bar.width(), owner.viewport.width())
                for submenu in (bar.controls['display'].menu, bar.controls['grid'].menu):
                    self.assertIn(submenu.menuAction(), bar.overflow_menu.actions())
                fit = bar.controls['fit'].action
                self.assertIn(fit, bar.overflow_menu.actions())
                fit.trigger()
                owner.window.resize(760, 420)
                self.app.processEvents()
                self.assertTrue(bar.overflow.isHidden())
                self.assertTrue(all(control.button.isVisible() for control in bar.controls.values()))
        self.assertEqual(self.fit.call_count, 2)

    def test_display_menu_opens_above_button_on_click_and_keyboard(self):
        owner = self.owner
        menu = owner.view_menu
        menu.addAction('Visual Style')
        menu.addAction('Camera')
        button = owner.navigation.controls['display'].button
        top = button.mapToGlobal(QtCore.QPoint()).y()
        QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
        self.app.processEvents()
        self.assertTrue(menu.isVisible())
        self.assertLess(menu.geometry().bottom(), top)
        menu.close()
        self.assertFalse(button.isDown())
        QtTest.QTest.keyClick(button, QtCore.Qt.Key_Space)
        self.app.processEvents()
        self.assertTrue(menu.isVisible())
        self.assertLess(menu.geometry().bottom(), top)
        menu.close()

    def test_overflow_indicates_hidden_active_command_and_clears_on_escape(self):
        owner = self.owner
        bar = owner.navigation
        owner.window.resize(145, 275)
        self.app.processEvents()
        owner.fit_options['zoom_window'].trigger()
        self.assertTrue(bar.controls['fit'].button.isHidden())
        self.assertTrue(bar.overflow.property('navigationActive'))
        self.assertIn('Zoom Window', bar.overflow.accessibleName())
        owner.window.resize(760, 420)
        self.app.processEvents()
        self.assertTrue(bar.controls['fit'].button.property('navigationActive'))
        self.assertFalse(bar.overflow.property('navigationActive'))
        owner.window.resize(145, 275)
        self.app.processEvents()
        owner.cancel_selection()
        self.assertFalse(bar.overflow.property('navigationActive'))

    def test_mode_switch_orbit_style_snap_menu_and_escape(self):
        owner = self.owner
        mouse = owner.mouse_navigation
        modes = owner.navigation_modes
        modes['pan'].click()
        self.assertEqual(mouse.mode, 'pan')
        modes['zoom'].click()
        self.assertEqual(mouse.mode, 'zoom')
        self.assertFalse(modes['pan'].isChecked())
        owner.cancel_selection()
        self.assertIsNone(mouse.mode)
        self.assertFalse(modes['zoom'].isChecked())

        owner.action_manager.sketch_editing = True
        owner.set_navigation_mode('orbit')
        self.assertFalse(modes['orbit'].isChecked())
        self.assertIsNone(mouse.mode)
        owner.action_manager.sketch_editing = False
        owner.refresh_orbit_menu()
        self.assertTrue(owner.orbit_options[False].isChecked())
        owner.orbit_options[True].trigger()
        self.assertTrue(mouse.constrain_orbit)
        self.assertEqual(modes['orbit'].defaultAction().text(), 'Constrained Orbit')
        owner.settings.setValue.assert_called_once_with('preferences/constrain_orbit', True)

        owner.update_tool_state = Mock()
        owner.add_navigation_snap_actions()
        owner.navigation_grid_menu.aboutToShow.emit()
        snap = next(a for a in owner.navigation_grid_menu.actions() if a.text() == 'Snap to Grid')
        self.assertEqual(snap.isChecked(), owner.action_manager.snap_to_grid)
        snap.trigger()
        self.assertEqual(snap.isChecked(), owner.action_manager.snap_to_grid)
        owner.update_tool_state.assert_called_once_with()

    def test_zoom_window_centers_and_scales_without_selecting_in_the_scene(self):
        owner = self.owner
        mouse = owner.mouse_navigation
        camera = owner.plotter.camera
        before = camera.GetParallelScale()
        midpoint = QtCore.QPointF(QtCore.QRect(QtCore.QPoint(100, 75), QtCore.QPoint(300, 225)).center())
        target = mouse._unproject(mouse._pixel(midpoint), mouse._focal_depth())
        owner.fit_options['zoom_window'].trigger()
        self.send(QtCore.QEvent.MouseButtonPress, (100, 75))
        self.send(QtCore.QEvent.MouseMove, (300, 225))
        self.assertTrue(mouse.window_band.isVisible())
        self.assertAlmostEqual(camera.GetParallelScale(), before)
        self.send(QtCore.QEvent.MouseButtonRelease, (300, 225), buttons=QtCore.Qt.NoButton)
        self.assertFalse(mouse.window_band.isVisible())
        self.assertIsNone(mouse.mode)
        self.assertFalse(owner.fit_button.property('navigationActive'))
        self.assertEqual(owner.fit_button.defaultAction().text(), 'Zoom Window')
        owner.fit_button.click()
        self.assertEqual(mouse.mode, 'zoom_window')
        owner.fit_options['fit'].trigger()
        self.assertEqual(owner.fit_button.defaultAction().text(), 'Fit')
        self.assertIsNone(mouse.mode)
        self.fit.assert_called_once_with()
        np.testing.assert_allclose(camera.GetFocalPoint(), target, atol=1e-10)
        self.assertLess(camera.GetParallelScale(), before / 2.)
        self.assertEqual(owner.action_manager.selected_face_id, -1)

    def test_tiny_window_keeps_mode_and_cancel_discards_drag(self):
        owner = self.owner
        mouse = owner.mouse_navigation
        owner.set_navigation_mode('zoom_window')
        camera = owner.plotter.camera
        before = camera.GetPosition(), camera.GetFocalPoint(), camera.GetParallelScale()
        self.send(QtCore.QEvent.MouseButtonPress, (120, 110))
        self.send(QtCore.QEvent.MouseButtonRelease, (123, 112), buttons=QtCore.Qt.NoButton)
        self.assertEqual(mouse.mode, 'zoom_window')
        self.send(QtCore.QEvent.MouseButtonPress, (55, 60))
        self.send(QtCore.QEvent.MouseMove, (200, 190))
        self.assertTrue(mouse.window_band.isVisible())
        owner.cancel_selection()
        self.assertFalse(mouse.window_band.isVisible())
        self.assertIsNone(mouse.mode)
        self.assertEqual((camera.GetPosition(), camera.GetFocalPoint(), camera.GetParallelScale()), before)

    def test_look_at_can_wait_for_a_click_and_esc_releases_the_canvas(self):
        owner = self.owner
        mouse = owner.mouse_navigation
        picker = Mock(side_effect=[False, True])
        owner.look_at_canvas = picker
        button = owner.navigation_modes['look_at']
        button.click()
        self.assertEqual(mouse.mode, 'look_at')
        self.assertTrue(button.isChecked())
        self.send(QtCore.QEvent.MouseButtonPress, (100, 145))
        self.send(QtCore.QEvent.MouseButtonRelease, (130, 170), buttons=QtCore.Qt.NoButton)
        picker.assert_not_called()
        self.send(QtCore.QEvent.MouseButtonPress, (100, 145))
        self.send(QtCore.QEvent.MouseButtonRelease, (100, 145), buttons=QtCore.Qt.NoButton)
        self.assertEqual(mouse.mode, 'look_at')
        self.send(QtCore.QEvent.MouseButtonPress, (100, 145))
        self.send(QtCore.QEvent.MouseButtonRelease, (100, 145), buttons=QtCore.Qt.NoButton)
        self.assertIsNone(mouse.mode)
        self.assertFalse(button.isChecked())
        button.click()
        owner.cancel_selection()
        self.assertIsNone(mouse.mode)
        self.assertFalse(button.isChecked())
        self.assertEqual(picker.call_count, 2)

    def test_perspective_zoom_window_preserves_projection_and_view_direction(self):
        owner = self.owner
        mouse = owner.mouse_navigation
        camera = owner.plotter.camera
        camera.ParallelProjectionOff()
        direction, angle = camera.GetDirectionOfProjection(), camera.GetViewAngle()
        area = QtCore.QRect(100, 75, 200, 150)
        target = mouse._unproject(mouse._pixel(QtCore.QPointF(area.center())), mouse._focal_depth())
        self.assertTrue(mouse.zoom_to_window(area))
        self.assertFalse(camera.GetParallelProjection())
        self.assertEqual(camera.GetViewAngle(), angle)
        np.testing.assert_allclose(camera.GetDirectionOfProjection(), direction, atol=1e-10)
        np.testing.assert_allclose(camera.GetFocalPoint(), target, atol=1e-10)
        self.assertLess(camera.GetDistance(), 5.)


if __name__ == '__main__':
    unittest.main()
