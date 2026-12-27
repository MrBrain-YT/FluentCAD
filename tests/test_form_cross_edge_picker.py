"""The crossing selector owns only an armed, unmodified viewport click."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.form_cross_edge_picker import FormCrossEdgePicker


class FormCrossEdgePickerTest(TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.view = QtWidgets.QWidget()
        self.view.resize(240, 180)
        self.addCleanup(self.view.deleteLater)
        self.armed = False
        self.reserved = False
        self.navigation = SimpleNamespace(mode=None, reserves_mouse_press=lambda _event: self.reserved)
        self.selected = []
        self.picker = FormCrossEdgePicker(self.view, self.navigation, lambda: self.armed, self.selected.append)
        self.addCleanup(self.picker.close)
        self.pose = (1, 2, 3)
        self.enterContext(patch('UI.main.form_cross_edge_picker.camera_pose', side_effect=lambda _: self.pose))

    def event(self, kind, point=(30, 40), *, button=QtCore.Qt.LeftButton, modifiers=QtCore.Qt.NoModifier):
        buttons = QtCore.Qt.NoButton if kind == QtCore.QEvent.MouseButtonRelease else button
        p = QtCore.QPointF(*point)
        return QtGui.QMouseEvent(kind, p, p, button, buttons, modifiers)

    def test_only_plain_left_is_owned_and_double_click_does_not_drop_a_valid_hit(self):
        press, release = QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease
        self.assertFalse(self.picker.eventFilter(self.view, self.event(press)))
        self.armed = True
        self.assertFalse(self.picker.eventFilter(self.view, self.event(press, button=QtCore.Qt.MiddleButton)))
        self.assertFalse(self.picker.eventFilter(self.view, self.event(press, modifiers=QtCore.Qt.ControlModifier)))
        self.reserved = True
        self.assertFalse(self.picker.eventFilter(self.view, self.event(press)))
        self.reserved = False
        self.navigation.mode = 'orbit'
        self.assertFalse(self.picker.eventFilter(self.view, self.event(press)))
        self.navigation.mode = None
        self.assertTrue(self.picker.eventFilter(self.view, self.event(QtCore.QEvent.MouseButtonDblClick)))
        self.assertTrue(self.picker.eventFilter(self.view, self.event(release)))
        self.assertEqual(self.selected, [QtCore.QPointF(30, 40)])

    def test_motion_or_camera_change_keeps_ownership_without_selecting_an_edge(self):
        press, release = QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease
        self.armed = True
        self.assertTrue(self.picker.eventFilter(self.view, self.event(press)))
        self.assertTrue(self.picker.eventFilter(self.view, self.event(QtCore.QEvent.MouseMove, (180, 90))))
        self.assertTrue(self.picker.eventFilter(self.view, self.event(release, (180, 90))))
        self.assertEqual(self.selected, [])
        self.assertTrue(self.picker.eventFilter(self.view, self.event(press)))
        self.pose = (4, 5, 6)
        self.assertTrue(self.picker.eventFilter(self.view, self.event(release)))
        self.assertEqual(self.selected, [])
