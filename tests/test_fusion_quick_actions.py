"""Drive quick commands with Qt events and a real overlapping CAD scene."""
from dataclasses import replace
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtGui, QtTest, QtWidgets
import pyvista as pv

from UI.main.content import LayoutManager
from UI.main.mouse_navigation import MouseNavigation
from UI.main.preferences import preference_values
from UI.main.scene_context_menu import show_select_other
from UI.main.scene_selection import SceneSelectionGesture
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph


class FusionQuickActionsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def viewport(self):
        window = QtWidgets.QWidget()
        self.addCleanup(window.close)
        layout = QtWidgets.QVBoxLayout(window)
        viewport = QtWidgets.QWidget(window)
        viewport.setFocusPolicy(QtCore.Qt.StrongFocus)
        layout.addWidget(viewport)
        editor = QtWidgets.QLineEdit(window)
        layout.addWidget(editor)
        window.resize(620, 480)
        window.show()
        viewport.setFocus()
        self.app.processEvents()
        return window, viewport, editor

    def test_middle_double_click_fits_but_single_or_modified_click_does_not(self):
        _, viewport, _ = self.viewport()
        fit = Mock()
        navigation = MouseNavigation(viewport, SimpleNamespace(sketch_editing=False), fit_view=fit)
        middle = QtCore.Qt.MiddleButton
        anchor = QtCore.QPoint(100, 100)
        QtTest.QTest.mouseClick(viewport, middle, pos=anchor)
        QtTest.QTest.mouseDClick(viewport, middle, QtCore.Qt.ShiftModifier, anchor)
        QtTest.QTest.mouseRelease(viewport, middle, QtCore.Qt.ShiftModifier, anchor)
        fit.assert_not_called()
        QtTest.QTest.mouseDClick(viewport, middle, pos=anchor)
        QtTest.QTest.mouseRelease(viewport, middle, pos=anchor)
        fit.assert_called_once_with()
        self.assertIsNone(navigation.previous)
        self.assertIsNone(navigation.active_button)

    def test_space_repeats_only_with_opt_in_and_when_canvas_is_idle(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window, owner.plotter, editor = self.viewport()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        owner.settings = QtCore.QSettings(str(Path(directory.name) / 'prefs.ini'), QtCore.QSettings.IniFormat)
        owner.preferences = preference_values(owner.settings)
        owner.shortcut_registry = {}
        owner.action_manager = SimpleNamespace(sketch_editing=False, sketch_modifier=None, active_tool=None,
                                               profile_selection_callback=None, selecting_sketch_plane=False,
                                               interaction_locked=False)
        owner.register_repeat_shortcut()
        action = QtGui.QAction('Test modeling command', owner.window)
        run = Mock()
        action.triggered.connect(run)
        owner.last_ribbon_action, owner.last_ribbon_sketch = action, False

        def space(widget):
            widget.setFocus()
            self.app.processEvents()
            QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Space)
        space(owner.plotter)
        run.assert_not_called()
        owner.settings.setValue('preferences/space_repeats_command', True)
        owner.preferences = preference_values(owner.settings)
        owner.refresh_repeat_shortcut()
        space(owner.plotter)
        run.assert_called_once()
        space(editor)
        self.assertEqual(editor.text(), ' ')
        owner.action_manager.interaction_locked = True
        space(owner.plotter)
        owner.action_manager.interaction_locked = False
        owner.action_manager.active_tool = object()
        space(owner.plotter)
        owner.action_manager.active_tool = None
        owner.action_manager.sketch_editing = True
        space(owner.plotter)
        run.assert_called_once()

    def test_hold_lists_overlapping_bodies_and_does_not_preselect_the_front(self):
        native = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(native.close)
        _, viewport, _ = self.viewport()
        viewport.ren_win, viewport.iren = native.ren_win, native.iren
        manager = ActionManager(native)
        features = [Feature.create(name, 'primitive', {'type': 'box', 'dimensions': [6, 4, 2],
                                                       'position': [0, 0, depth]})
                    for name, depth in [('Front', 3), ('Back', -3)]]
        features[1] = replace(features[1], input_id=features[0].id)
        manager.install_parametric_graph(FeatureGraph(features))
        self.assertEqual(len(manager.current_part.solids()), 2)
        manager.scene_priority = 'body'
        native.camera_position = [(0., 0., 24.), (0., 0., 0.), (0., 1., 0.)]
        native.reset_camera_clipping_range()
        native.show(auto_close=False)
        owner = SimpleNamespace(plotter=viewport, action_manager=manager,
                                shell_language=SimpleNamespace(text=lambda t: t))
        owner.scene_selection = gesture = SceneSelectionGesture(
            viewport, manager, select_other=lambda point: show_select_other(owner, point))
        anchor = QtCore.QPointF(viewport.rect().center())
        press = QtGui.QMouseEvent(QtCore.QEvent.MouseButtonPress, anchor, anchor,
                                  QtCore.Qt.LeftButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
        self.app.sendEvent(viewport, press)
        self.assertTrue(gesture.hold_timer.isActive())
        # Exercise the native Qt signal and real VTK selection, not the
        # compositor's cursor-enter timing or a short sleep in the full suite.
        gesture.hold_timer.timeout.emit()
        menu = viewport.findChild(QtWidgets.QMenu, 'selectOtherMenu')
        self.assertIsNotNone(menu)
        self.assertEqual(len(menu.actions()), 2)
        self.assertFalse(manager.selected_face_ids)
        before = native.screenshot(return_img=True).copy()
        menu.actions()[-1].hover()
        self.assertIsNotNone(manager.hover_actor)
        overlay = manager._through_hover_renderer
        self.assertTrue(overlay.HasViewProp(manager.hover_actor))
        after = native.screenshot(return_img=True)
        y, x = after.shape[0] // 2, after.shape[1] // 2
        self.assertNotEqual(tuple(before[y, x]), tuple(after[y, x]))
        menu.actions()[-1].trigger()
        self.assertEqual(manager.selected_body_index(), 1)
        menu.close()
        self.assertIsNone(manager.hover_actor)

    def test_selection_hold_cancels_on_drag_and_does_not_delay_click_release(self):
        _, viewport, _ = self.viewport()
        viewport.ren_win = SimpleNamespace(GetSize=lambda: (viewport.width(), viewport.height()))
        manager = SimpleNamespace(scene_selection_enabled=lambda: True, selection_shape='window',
                                  clear_scene_hover=Mock(), sketch_point_drag_at=lambda point: False,
                                  select_scene_rectangle=Mock())
        callback = Mock(return_value=False)
        gesture = SceneSelectionGesture(viewport, manager, select_other=callback)
        gesture.hold_timer.setInterval(20)
        start, end = QtCore.QPoint(40, 35), QtCore.QPoint(210, 160)
        QtTest.QTest.mouseClick(viewport, QtCore.Qt.LeftButton, pos=start)
        self.assertIsNone(gesture.press)
        QtTest.QTest.mousePress(viewport, QtCore.Qt.LeftButton, pos=start)
        QtTest.QTest.mouseMove(viewport, end)
        QtTest.QTest.qWait(35)
        QtTest.QTest.mouseRelease(viewport, QtCore.Qt.LeftButton, pos=end)
        callback.assert_not_called()
        manager.select_scene_rectangle.assert_called_once()
