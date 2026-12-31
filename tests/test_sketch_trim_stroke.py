"""Real Qt held Trim strokes, native crossings and transaction boundaries."""
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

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

    def fixture(self, *, constrained=False, protected_profile=False, preselect=False, parameters=None, support=None):
        plane = Feature.create('Plane', 'datum_plane', support or {})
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
        sketch = Feature.create('Sketch', 'planar_sketch', parameters or {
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
        self.plane = graph.results[sketch.id].plane
        if preselect:
            self.manager.set_history_selection([('entity', 0)])
        self.manager.start_sketch_modifier('trim', None)
        self.plotter.camera_position = [tuple(self.plane.origin + self.plane.z_dir * 50),
                                        tuple(self.plane.origin), tuple(self.plane.y_dir)]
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
        renderer.SetWorldPoint(*self.plane.from_local_coords((*xy, 0.)), 1.)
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
        self.move((8, 0))  # one Qt move across all three finite regions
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

    def test_sweep_one_pixel_below_boundary_leaves_boundary_and_upper_pieces(self):
        self.fixture(constrained=True)
        self.press((-9, 1.95))
        self.move((9, 1.95))
        self.assertEqual(self.session.stroke_changes, 2)
        self.release((9, 1.95))
        edges = [item[2] for item in self.manager.history_segment_actors.values()]
        self.assertEqual(sorted(round(edge.length, 5) for edge in edges), [1., 1., 6., 16.])
        for edge in edges:
            if edge.length < 2:
                self.assertAlmostEqual(edge.position_at(.5).Y, 2.5)

    def test_long_reverse_move_visits_dense_visible_curves_in_travel_order(self):
        self.fixture(parameters={
            'points': {'a': [0, -1], 'b': [0, 1], 'c': [.05, -1], 'd': [.05, 1],
                       'e': [.1, -1], 'f': [.1, 1], 'g': [-2, -1], 'h': [-2, 1],
                       'i': [-40, -1], 'j': [-40, 1]},
            'entities': [{'type': 'line', 'points': list(pair), 'construction': pair == 'gh'}
                         for pair in ('ab', 'cd', 'ef', 'gh', 'ij')],
        })
        self.manager.sketch_display['construction'] = False
        self.manager.render_history_sketch()
        seen = []
        render = self.manager.render_history_sketch

        def capture():
            render()
            entities = self.manager.history_edit_graph.features[1].parameters['entities']
            seen.append(''.join(entity['points'][0] for entity in entities))

        self.assertTrue(self.widget.rect().contains(self.pixel((4, 0))))
        self.assertFalse(self.widget.rect().contains(self.pixel((-40, 0))))
        self.press((4, 0))
        with patch.object(self.manager, 'render_history_sketch', capture):
            self.move((-1200, 0))  # The pointer left the viewport between events.
        self.release((-1200, 0))
        self.assertEqual(seen, ['acgi', 'agi', 'gi'])

    def test_slow_stroke_also_reaches_independent_lines_one_pixel_apart(self):
        self.fixture(parameters={
            'points': {'a': [0, -1], 'b': [0, 1], 'c': [.05, -1], 'd': [.05, 1]},
            'entities': [{'type': 'line', 'points': list(pair)} for pair in ('ab', 'cd')],
        })
        self.press((-2, 0))
        self.move((0, 0))
        self.assertEqual(self.session.stroke_changes, 1)
        self.release((.05, 0))
        self.assertEqual(self.session.stroke_changes, 2)

    def test_vertical_sketch_only_trims_the_drawn_half_of_an_ellipse(self):
        self.fixture(support={'origin': [7., 8., 9.], 'normal': [0., 1., 0.]}, parameters={
            'points': {'o': [0, 0]},
            'entities': [{'type': 'ellipse', 'center': 'o', 'radius_x': 5., 'radius_y': 3.,
                          'is_closed': False, 'start_angle': 0, 'end_angle': 180}],
        })
        self.press((-6, -1))
        self.move((6, -1))
        self.assertEqual(self.session.stroke_changes, 0)
        self.move((6, 1))
        self.release((-6, 1))
        self.assertEqual(self.session.stroke_changes, 1)
        self.assertFalse(self.manager.history_segment_actors)

    def test_following_a_line_passes_through_all_three_bounded_intervals(self):
        self.fixture(parameters={
            'points': {'a': [-6, 0], 'b': [6, 0], 'c': [-2, -3], 'd': [-2, 3],
                       'e': [2, -3], 'f': [2, 3]},
            'entities': [{'type': 'line', 'points': list(pair)} for pair in ('ab', 'cd', 'ef')],
            'constraints': [{'kind': 'distance', 'entities': list(pair), 'value': 6.}
                            for pair in ('cd', 'ef')],
        })
        self.press((8, 0))
        self.release((-8, 0))
        self.assertEqual(self.session.stroke_changes, 3)
        entities = self.manager.history_edit_graph.features[1].parameters['entities']
        self.assertEqual([item['points'] for item in entities], [['c', 'd'], ['e', 'f']])

    def test_release_alone_crosses_both_halves_of_circle_with_blocked_diameter(self):
        self.fixture(parameters={
            'points': {'o': [0, 0], 'a': [0, -5], 'b': [0, 5]},
            'entities': [{'type': 'circle', 'center': 'o', 'radius': 3},
                         {'type': 'line', 'points': ['a', 'b']}],
            'constraints': [{'kind': 'distance', 'entities': ['a', 'b'], 'value': 10.}],
        })
        self.press((6, 0))
        self.release((-6, 0))
        self.assertEqual(self.session.stroke_changes, 2)
        self.assertTrue(self.session.stroke_blocked)
        self.assertEqual(self.manager.history_edit_graph.features[1].parameters['entities'],
                         [{'type': 'line', 'points': ['a', 'b']}])

    def test_shared_intersection_and_pointer_jitter_do_not_trim_neighbours(self):
        self.fixture(constrained=True)
        self.press((-7, 1))
        self.move((-6, 2))
        self.assertEqual(self.session.stroke_changes, 1)
        for point in [(-6.05, 2.05), (-5.95, 1.95), (-6, 2)] * 2:
            self.move(point)
        self.assertEqual(self.session.stroke_changes, 1)
        self.move((-5, 1))
        self.release((7, 1))
        self.assertEqual(self.session.stroke_changes, 2)

    def test_group_closes_once_on_release_cancel_lost_grab_and_tool_close(self):
        self.fixture()
        calls = Mock()
        for name in ('begin_sketch_undo_group', 'end_sketch_undo_group'):
            method = patch.object(self.manager, name, create=True, wraps=getattr(self.manager, name, None))
            calls.attach_mock(method.start(), name)
            self.addCleanup(method.stop)
        self.press((-6, 0))
        self.release((-6, 0))
        after_click = self.manager.history_edit_graph
        self.press((6, 0))
        self.assertTrue(self.gesture.cancel())
        self.release((6, 0))
        self.press((6, 0))
        QtCore.QCoreApplication.sendEvent(self.widget, QtCore.QEvent(QtCore.QEvent.UngrabMouse))
        self.press((6, 0))
        self.manager.stop_sketch_modifier()
        self.release((6, 0))
        self.assertIs(self.manager.history_edit_graph, after_click)
        self.assertEqual([call[0] for call in calls.mock_calls],
                         ['begin_sketch_undo_group', 'end_sketch_undo_group'] * 4)


if __name__ == '__main__':
    unittest.main()
