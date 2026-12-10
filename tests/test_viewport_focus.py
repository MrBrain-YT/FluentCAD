"""A pane is promoted before the next original press or scroll is dispatched."""
from pathlib import Path
import os
import sys
import unittest
from unittest.mock import Mock

from PySide6 import QtCore, QtGui, QtWidgets
import vtk

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.viewport_focus import ViewportFocus, logical_pane_rect
from UI.model.multi_view_scene import MultiViewScene


class ViewportFocusTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        widget = self.widget = QtWidgets.QWidget()
        self.widget.resize(600, 400)
        window = vtk.vtkRenderWindow()
        window.SetSize(750, 500)
        primary = vtk.vtkRenderer()
        window.AddRenderer(primary)
        plotter = Mock(spec=['ren_win', 'renderer', 'actors'])
        plotter.ren_win, plotter.renderer, plotter.actors = window, primary, {}
        self.scene = MultiViewScene(plotter)
        self.addCleanup(self.scene.close)
        self.addCleanup(widget.close)
        self.available = True
        self.focus = ViewportFocus(widget, self.scene, lambda: self.available)
        self.scene.set_layout('quad')

    def test_promotes_another_pane_without_eating_the_existing_click(self):
        seen = []

        class EarlierFilter(QtCore.QObject):
            def eventFilter(_, watched, event):
                if event.type() == QtCore.QEvent.MouseButtonPress:
                    seen.append(self.scene.active)
                return False

        first = EarlierFilter(self.widget)
        self.widget.removeEventFilter(self.focus)
        self.widget.installEventFilter(first)
        self.widget.installEventFilter(self.focus)
        self.press(175, 70)
        self.assertEqual(seen, ['top'])
        self.assertEqual(self.scene.active, 'top')
        self.assertEqual(self.focus.viewport_rect(), QtCore.QRect(0, 0, 300, 200))

    def test_protects_active_operations_from_clicks_in_another_pane(self):
        self.available = False
        self.assertTrue(self.focus.eventFilter(self.widget, self.mouse_press(175, 70)))
        self.assertEqual(self.scene.active, 'model')
        self.assertFalse(self.focus.eventFilter(self.widget, self.mouse_press(415, 70)))

    def test_layout_rectangles_cover_odd_canvas_without_gaps(self):
        size = QtCore.QSize(57, 57)
        top = logical_pane_rect((0., .5, .5, 1.), size)
        model = logical_pane_rect((.5, .5, 1., 1.), size)
        front = logical_pane_rect((0., 0., .5, .5), size)
        self.assertEqual(top.right() + 1, model.left())
        self.assertEqual(top.bottom() + 1, front.top())
        self.assertEqual(model.right(), 56)
        self.assertEqual(front.bottom(), 56)

    @staticmethod
    def mouse_press(x, y):
        point = QtCore.QPointF(x, y)
        return QtGui.QMouseEvent(QtCore.QEvent.MouseButtonPress, point, point,
                                 QtCore.Qt.LeftButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)

    def press(self, x, y):
        self.app.sendEvent(self.widget, self.mouse_press(x, y))


if __name__ == '__main__':
    unittest.main()
