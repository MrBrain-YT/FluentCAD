"""Real Qt held Trim strokes with fresh VTK picks and transaction boundaries."""
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

import pyvista as pv
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.content import LayoutManager
from UI.main.scene_selection import SceneSelectionGesture
from UI.main.sketch_trim_gesture import SketchTrimGesture
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph


class TrimStrokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def fixture(self, *, constrained=False, protected_profile=False, preselect=False):
        plane = Feature.create('Plane', 'datum_plane', {})
        points = {'a': [-6, -3], 'b': [-6, 3], 'c': [6, -3], 'd': [6, 3]}
        left, right = [{'type': 'line', 'points': pair} for pair in (['a', 'b'], ['c', 'd'])]
        entities, restrictions = [left, right], []
        if constrained:
            points.update({'e': [0, -3], 'f': [0, 3], 'g': [-8, 2], 'h': [8, 2]})
            entities += [{'type': 'line', 'points': pair} for pair in (['e', 'f'], ['g', 'h'])]
            restrictions.append({'kind': 'distance', 'entities': ['e', 'f'], 'value': 6.})
        if protected_profile:
            points.update({'p': [-2, -2], 'q': [2, -2], 'r': [2, 2], 's': [-2, 2]})
            entities.insert(1, {'type': 'line', 'points': ['p', 'q', 'r', 's', 'p']})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': points, 'entities': entities, 'constraints': restrictions,
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        if protected_profile:
            key, = graph.results[sketch.id].profile_keys
            solid = Feature.create('Extrude', 'extrude', {'distance': 3., 'profile_key': key}, sketch.id)
            graph = FeatureGraph([plane, sketch, solid])
        self.plotter = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(self.plotter.close)
        self.manager = ActionManager(self.plotter)
        self.manager.start_history_sketch(sketch.id, draft_graph=graph)
        if preselect:
            self.manager.set_history_selection([('entity', 0)])
        self.manager.start_sketch_modifier('trim', None)
        self.plotter.view_xy()
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 12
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
        self.gesture = SketchTrimGesture(self.widget, self.manager, selection._display_point)
        self.session = self.manager.sketch_modifier
        return graph

    def pixel(self, xy):
        renderer = self.plotter.renderer
        renderer.SetWorldPoint(*xy, 0., 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        return QtCore.QPoint(round(x), round(self.widget.height() - 1 - y))

    def press(self, xy):
        QtTest.QTest.mousePress(self.widget, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, self.pixel(xy))

    def move(self, xy):
        point = self.pixel(xy)
        event = QtGui.QMouseEvent(QtCore.QEvent.MouseMove, QtCore.QPointF(point),
            QtCore.QPointF(self.widget.mapToGlobal(point)), QtCore.Qt.NoButton, QtCore.Qt.LeftButton,
            QtCore.Qt.NoModifier)
        QtCore.QCoreApplication.sendEvent(self.widget, event)

    def release(self, xy):
        QtTest.QTest.mouseRelease(self.widget, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, self.pixel(xy))

    def test_fast_sweep_trims_two_regions_skips_blocked_constraint_and_undoes_once(self):
        graph = self.fixture(constrained=True)
        self.press((-8, 0))
        self.move((8, 0))  # one Qt move, all three finite crossing regions sampled
        self.assertEqual(self.session.stroke_changes, 2)
        self.assertEqual(len(self.manager._constraint_changes), 0)
        self.release((8, 0))
        self.assertEqual(len(self.manager._constraint_changes), 1)
        edited = self.manager.history_edit_graph
        entities = edited.features[1].parameters['entities']
        self.assertEqual(len(entities), 4)
        self.assertIn({'type': 'line', 'points': ['e', 'f']}, entities)
        self.assertEqual(edited.features[1].parameters['constraints'], graph.features[1].parameters['constraints'])
        self.manager.stop_sketch_modifier()
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), graph.to_data())
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), edited.to_data())

    def test_bad_downstream_trim_is_atomic_without_discarding_other_regions(self):
        graph = self.fixture(protected_profile=True)
        self.press((-8, 0))
        self.move((8, 0))
        self.assertEqual(self.session.stroke_changes, 2)
        self.release((8, 0))
        edited = self.manager.history_edit_graph
        self.assertEqual(len(edited.features[1].parameters['entities']), 1)
        self.assertEqual(edited.features[1].parameters['entities'][0]['points'], ['p', 'q', 'r', 's', 'p'])
        self.assertAlmostEqual(edited.latest_solid.volume, graph.latest_solid.volume)

    def test_escape_aborts_stroke_and_release_cannot_commit_or_stop_tool(self):
        graph = self.fixture()
        escape = QtGui.QShortcut(QtGui.QKeySequence('Escape'), self.widget)
        owner = SimpleNamespace(sketch_trim_gesture=self.gesture)
        escape.activated.connect(lambda: LayoutManager.cancel_selection(owner))
        self.press((-6, 0))
        self.move((6, 0))
        self.assertEqual(self.session.stroke_changes, 2)
        QtTest.QTest.keyClick(self.widget, QtCore.Qt.Key_Escape)
        self.release((6, 0))
        self.assertIs(self.manager.sketch_modifier, self.session)
        self.assertEqual(self.manager.history_edit_graph.to_data(), graph.to_data())
        self.assertEqual(len(self.manager._constraint_changes), 0)

    def test_preselection_never_trims_at_a_distance_and_click_remains_undoable(self):
        graph = self.fixture(preselect=True)
        self.press((-8, 6))
        self.move((8, 6))
        self.release((8, 6))
        self.assertEqual(self.manager.history_edit_graph.to_data(), graph.to_data())
        self.press((-6, 0))
        self.release((-6, 0))
        self.assertEqual(len(self.manager._constraint_changes), 1)
        self.assertEqual(len(self.manager.history_edit_graph.features[1].parameters['entities']), 1)


if __name__ == '__main__':
    unittest.main()
