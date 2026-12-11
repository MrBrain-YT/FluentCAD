"""Shift requests a persistent midpoint on the finite straight segment under the cursor."""
import os
from pathlib import Path
import sys
import unittest

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.scene_selection import SceneSelectionGesture
from UI.main.sketch_line_gesture import SketchLineGesture
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_line_snap import collect_line_snaps, resolve_line_placement
from UI.model.sketch_pointer_input import SketchPointerInput


class ShiftMidpointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setup_line(self, graph=None, sketch_id=None):
        self.plotter = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(self.plotter.close)
        self.manager = ActionManager(self.plotter)
        if graph is None:
            self.manager._start_sketch(np.array([0., 0., 1.]), np.zeros(3))
            self.manager.u_axis = np.array([1., 0., 0.])
            self.manager.v_axis = np.array([0., 1., 0.])
        else:
            self.manager.start_history_sketch(sketch_id, draft_graph=graph)
        self.manager.activate_line_mode()
        self.plotter.view_xy()
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 14
        self.plotter.show(auto_close=False)
        self.widget = QtWidgets.QWidget()
        self.addCleanup(self.widget.close)
        self.widget.resize(640, 480)
        self.widget.ren_win = self.plotter.ren_win
        self.widget.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.widget.show()
        self.widget.activateWindow()
        self.app.processEvents()
        selection = SceneSelectionGesture(self.widget, self.manager)
        self.gesture = SketchLineGesture(self.widget, self.manager, selection._display_point)
        return self.manager.active_tool

    def pixel(self, xy):
        renderer = self.plotter.renderer
        renderer.SetWorldPoint(*xy, 0., 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        return QtCore.QPoint(round(x), round(self.widget.height() - 1 - y))

    def click(self, xy, buttons=QtCore.Qt.NoModifier):
        QtTest.QTest.mouseClick(self.widget, QtCore.Qt.LeftButton, buttons, self.pixel(xy))

    def move_held(self, xy, modifier):
        point = self.pixel(xy)
        event = QtGui.QMouseEvent(QtCore.QEvent.MouseMove, QtCore.QPointF(point),
            QtCore.QPointF(self.widget.mapToGlobal(point)), QtCore.Qt.NoButton, QtCore.Qt.LeftButton, modifier)
        QtCore.QCoreApplication.sendEvent(self.widget, event)

    def test_finite_picker_only_and_explicit_precision_wins(self):
        source = (np.array([0., 0., 0.]), np.array([12., 0., 0.]), ('a', 'b'))
        _, references = collect_line_snaps([source], history=True)
        over = np.array([1., .1, 0.])
        target = resolve_line_placement(over, over, (), references, .25, None, {}, prefer_midpoint=True)
        np.testing.assert_array_equal(target.point, [6, 0, 0])
        self.assertEqual((target.kind, target.reference, target.history), ('midpoint', ('a', 'b'), True))
        self.assertIs(target.guide[0], source[0])
        past_end = np.array([-1., .1, 0.])
        self.assertIsNone(resolve_line_placement(past_end, past_end, (), references, .25, None, {},
                                                prefer_midpoint=True).kind)
        frame = SketchPointerInput(np.array([0., 6., 0.]), np.array([1., 0., 0.]), np.array([0., 1., 0.]),
                                   ('Length', 'Angle'))
        exact = resolve_line_placement(over, over, (), references, .25, frame, {'Length': 3},
                                       prefer_midpoint=True)
        self.assertNotEqual(exact.kind, 'midpoint')
        self.assertAlmostEqual(np.linalg.norm(exact.point - frame.origin), 3.)

    def test_history_native_click_commits_midpoint_and_follows_source_parameter(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [0., 0.], 'b': ['width', 0.]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
            'constraints': [{'kind': 'fixed', 'entities': ['a'], 'value': [0, 0]},
                            {'kind': 'fixed', 'entities': ['b'], 'value': ['width', 0]}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch], {'width': 12})
        line = self.setup_line(graph, sketch.id)
        self.click((1, .13), QtCore.Qt.ShiftModifier)
        np.testing.assert_allclose(line.points[0], [6, 0, 0])
        self.assertEqual(line.point_snaps[0].kind, 'midpoint')
        self.assertTrue(line.point_snaps[0].history)
        self.click((6, 5))
        candidate = self.manager.merged_history_graph()
        midpoint, = [item for item in candidate.features[-1].parameters['constraints'] if item['kind'] == 'midpoint']
        attached, support = midpoint['entities']
        self.assertEqual(support, ['a', 'b'])
        candidate.set_parameters({'width': 16})
        state = candidate.results[sketch.id].constraint_status
        np.testing.assert_allclose(state.points[attached], [8., 0.], atol=1e-8)

    def test_draft_shift_plus_drag_stays_line_and_control_bypasses_midpoint(self):
        source = self.setup_line()
        self.click((0, 0))
        self.click((12, 0))
        source.stop_drawing()
        self.manager.activate_line_mode()
        line = self.manager.active_tool
        self.click((2, 5))
        shift = QtCore.Qt.ShiftModifier
        QtTest.QTest.mousePress(self.widget, QtCore.Qt.LeftButton, shift, self.pixel((1, .1)))
        self.move_held((7, -3), shift)
        QtTest.QTest.mouseRelease(self.widget, QtCore.Qt.LeftButton, shift, self.pixel((7, -3)))
        self.assertIs(self.manager.active_tool, line)
        self.assertFalse(line.arc_preview.visible)
        self.assertEqual(line.point_snaps[1].reference, ('L1.P1', 'L1.P2'))
        np.testing.assert_allclose(line.points[1], [6, 0, 0])
        self.click((8, .15), shift | QtCore.Qt.ControlModifier)
        self.assertNotIn(2, line.point_snaps)
        np.testing.assert_allclose(line.points[2], [8, .15, 0], atol=.07)
        graph, sketch_id = self.manager.new_sketch_candidate()
        definition = graph.features[-1].parameters
        midpoint, = [item for item in definition['constraints'] if item['kind'] == 'midpoint']
        point, (a, b) = midpoint['entities']
        solved = graph.results[sketch_id].constraint_status.points
        np.testing.assert_allclose(solved[point], (solved[a] + solved[b]) / 2)


if __name__ == '__main__':
    unittest.main()
