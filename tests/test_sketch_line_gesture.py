"""Native Qt press/drag/release drafting with exact line/arc solver results."""
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.content import LayoutManager
from UI.main.scene_selection import SceneSelectionGesture
from UI.main.sketch_line_gesture import SketchLineGesture
from UI.model.ActionManager import ActionManager
from UI.model.constraints import arc_center_radius


class SketchLineGestureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setup_line(self):
        plotter = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager._start_sketch(np.array([0., 0., 1.]), np.zeros(3))
        manager.u_axis = np.array([1., 0., 0.])
        manager.v_axis = np.array([0., 1., 0.])
        manager.activate_line_mode()
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 12
        plotter.show(auto_close=False)
        widget = QtWidgets.QWidget()
        self.addCleanup(widget.close)
        widget.ren_win = plotter.ren_win
        widget.setFocusPolicy(QtCore.Qt.StrongFocus)
        widget.resize(640, 480)
        widget.show()
        widget.activateWindow()
        widget.setFocus()
        self.app.processEvents()
        selection = SceneSelectionGesture(widget, manager)
        gesture = SketchLineGesture(widget, manager, selection._display_point)
        self.manager, self.widget, self.gesture = manager, widget, gesture
        self.plotter = plotter
        return manager.active_tool

    def pixel(self, xy):
        renderer = self.plotter.renderer
        renderer.SetWorldPoint(*xy, 0., 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        return QtCore.QPoint(round(x), round(self.widget.height() - 1 - y))

    def press(self, xy, modifier=QtCore.Qt.NoModifier):
        QtTest.QTest.mousePress(self.widget, QtCore.Qt.LeftButton, modifier, self.pixel(xy))

    def move(self, xy, modifier=QtCore.Qt.NoModifier):
        point = self.pixel(xy)
        event = QtGui.QMouseEvent(QtCore.QEvent.MouseMove, QtCore.QPointF(point),
            QtCore.QPointF(self.widget.mapToGlobal(point)), QtCore.Qt.NoButton, QtCore.Qt.LeftButton, modifier)
        QtCore.QCoreApplication.sendEvent(self.widget, event)

    def release(self, xy, modifier=QtCore.Qt.NoModifier):
        QtTest.QTest.mouseRelease(self.widget, QtCore.Qt.LeftButton, modifier, self.pixel(xy))

    def click(self, xy):
        self.press(xy)
        self.release(xy)

    def sketch_candidate(self):
        graph, id_ = self.manager.new_sketch_candidate()
        return graph.features[-1].parameters, graph.results[id_].constraint_status

    def test_drag_from_new_endpoint_then_continue_with_exact_dynamic_line(self):
        line = self.setup_line()
        self.click((0, 0))
        self.press((4, 0))
        self.move((5.5, 1.5))
        actor = line.arc_preview.actor
        self.assertIsNotNone(actor)
        self.assertEqual(len(line.points), 1)
        self.move((6, 2))
        self.assertIs(line.arc_preview.actor, actor)
        self.release((6, 2))
        self.assertFalse(line.is_drawing)
        next_line = self.manager.active_tool
        self.assertIsNot(next_line, line)
        self.assertTrue(next_line.is_drawing)
        np.testing.assert_allclose(next_line.points[0], [6, 2, 0], atol=.06)
        next_line.precision_values = {'Length': 3., 'Angle': 90.}
        self.click((5, 6))
        definition, state = self.sketch_candidate()
        self.assertEqual([item['type'] for item in definition['entities']], ['line', 'arc', 'line'])
        kinds = [c['kind'] for c in definition['constraints']]
        self.assertIn('tangent_line_arc', kinds)
        self.assertIn('line_angle', kinds)
        self.assertGreaterEqual(kinds.count('coincident'), 2)
        arc = definition['entities'][1]
        center, radius = arc_center_radius(*(state.points[name] for name in arc['points']))
        np.testing.assert_allclose(center, [4, 2], atol=.08)
        self.assertAlmostEqual(radius, 2., delta=.08)
        end = state.points[definition['entities'][-1]['points'][-1]]
        np.testing.assert_allclose(end, [6, 5], atol=.08)

    def test_escape_cancels_only_drag_and_ctrl_suppresses_tangent_inference(self):
        line = self.setup_line()
        self.click((-2, 0))
        self.click((2, 0))
        self.press((2, 0))
        self.move((4, 2))
        self.assertTrue(line.arc_preview.visible)
        layout = SimpleNamespace(sketch_line_gesture=self.gesture, action_manager=self.manager)
        escape = QtGui.QShortcut(QtGui.QKeySequence('Escape'), self.widget)
        escape.activated.connect(lambda: LayoutManager.cancel_selection(layout))
        QtTest.QTest.keyClick(self.widget, QtCore.Qt.Key_Escape)
        self.release((4, 2))
        self.assertIs(self.manager.active_tool, line)
        self.assertFalse(line.arc_preview.visible)
        self.assertEqual(len(line.points), 2)

        self.press((4, .15), QtCore.Qt.ControlModifier)
        self.move((6, 2), QtCore.Qt.ControlModifier)
        self.release((6, 2), QtCore.Qt.ControlModifier)
        definition, state = self.sketch_candidate()
        self.assertEqual([item['type'] for item in definition['entities']], ['line'])
        endpoint = definition['entities'][0]['points'][-1]
        np.testing.assert_allclose(state.points[endpoint], [4, .15], atol=.06)
        self.assertNotIn('tangent_line_arc', [item['kind'] for item in definition['constraints']])
        self.assertNotEqual(state.points[endpoint][1], 0.)

    def test_invalid_arc_does_not_commit_prospective_line(self):
        line = self.setup_line()
        self.click((0, 0))
        self.press((4, 0))
        self.move((7, 0))
        self.assertFalse(line.arc_preview.visible)
        self.release((7, 0))
        self.assertEqual(len(line.points), 1)
        self.assertIs(self.manager.active_tool, line)
        self.click((4, 0))
        self.assertEqual(len(line.points), 2)

    def test_existing_endpoint_and_arc_to_arc_keep_one_continuous_chain(self):
        self.setup_line()
        self.click((0, 0))
        self.click((4, 0))
        self.press((4, 0))
        self.move((6, 2))
        self.release((6, 2))
        self.press((6, 2))
        self.move((8, 4))
        self.release((8, 4))
        definition, state = self.sketch_candidate()
        self.assertEqual([item['type'] for item in definition['entities']], ['line', 'arc', 'arc'])
        self.assertIn('tangent_arc_arc', [item['kind'] for item in definition['constraints']])
        first, second = definition['entities'][1:]
        np.testing.assert_allclose(state.points[first['points'][1]], state.points[second['points'][0]], atol=1e-8)


if __name__ == '__main__':
    unittest.main()
