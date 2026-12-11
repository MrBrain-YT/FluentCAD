from copy import deepcopy
import unittest

import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets
import test_sketch_scene_constraints as fixtures

from UI.main.sketch_tool_settings import SketchToolSettings
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_blend import add_line_blend


def design():
    plane = Feature.create('Plane', 'datum_plane', {})
    sketch = Feature.create('Lines', 'planar_sketch', {
        'points': {'a': [-6, -2], 'b': [-2, -2], 'c': [2, 2], 'd': [6, 2]},
        'entities': [{'type': 'line', 'points': ['a', 'b']},
                     {'type': 'line', 'points': ['c', 'd']}],
    }, plane.id)
    return sketch, FeatureGraph([plane, sketch])


class SketchBlendTest(unittest.TestCase):
    def assert_join(self, graph, sketch_id):
        sketch = graph.results[sketch_id]
        points = sketch.constraint_status.points
        controls = np.asarray(sketch.tools[-1].points)[:, :2]
        np.testing.assert_allclose(controls[0], points['b'])
        np.testing.assert_allclose(controls[-1], points['c'])
        for derivative, axis in ((controls[1] - controls[0], points['b'] - points['a']),
                                 (controls[-1] - controls[-2], points['d'] - points['c'])):
            self.assertAlmostEqual(derivative[0] * axis[1] - derivative[1] * axis[0], 0.)
            self.assertGreater(np.dot(derivative, axis), 0.)

    def test_exact_persisted_tangency_and_rebuild_after_source_edit(self):
        sketch, graph = design()
        result = add_line_blend(graph, sketch.id, [['b', 'a'], ['c', 'd']])
        self.assertEqual(result.features[1].parameters['entities'][:2], sketch.parameters['entities'])
        self.assertEqual(result.results[sketch.id].constraint_status.degrees_of_freedom,
                         graph.results[sketch.id].constraint_status.degrees_of_freedom)
        self.assert_join(result, sketch.id)
        name = result.results[sketch.id].projectable_curves[-1][0]
        reopened = FeatureGraph.from_data(result.to_data())
        self.assert_join(reopened, sketch.id)
        params = deepcopy(reopened.features[1].parameters)
        params['points']['a'] = [-6, -3]
        params['points']['c'] = [2, 3]
        reopened.edit(sketch.id, parameters=params)
        self.assert_join(reopened, sketch.id)
        self.assertEqual(reopened.results[sketch.id].projectable_curves[-1][0], name)
        before = reopened.to_data()
        params = deepcopy(reopened.features[1].parameters)
        params['entities'].pop(0)
        with self.assertRaisesRegex(ValueError, 'source line'):
            reopened.edit(sketch.id, parameters=params)
        self.assertEqual(reopened.to_data(), before)
        from UI.model.sketch_delete_curve import plan_curve_deletion
        with self.assertRaisesRegex(ValueError, 'breaking a dependency'):
            plan_curve_deletion(reopened, sketch.id, 0)
        self.assertEqual(reopened.to_data(), before)

    def test_wrong_ends_duplicate_and_missing_sources_are_atomic(self):
        sketch, graph = design()
        before = graph.to_data()
        for selection, error in (([['a', 'b'], ['c', 'd']], 'facing the gap'),
                                 ([['b', 'a'], ['a', 'b']], 'different straight'),
                                 ([['b', 'a'], ['c', 'x']], 'missing or ambiguous')):
            with self.subTest(selection=selection), self.assertRaisesRegex(ValueError, error):
                add_line_blend(graph, sketch.id, selection)
        self.assertEqual(graph.to_data(), before)
        new = add_line_blend(graph, sketch.id, [['b', 'a'], ['c', 'd']])
        with self.assertRaisesRegex(ValueError, 'already'):
            add_line_blend(new, sketch.id, [['c', 'd'], ['b', 'a']])

    def test_native_command_endpoint_hover_preview_cancel_commit_and_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        sketch, graph = design()
        manager, hover = fixtures.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        before = graph.to_data()

        class Owner:
            action_manager = manager
            window = QtWidgets.QWidget()

            def disable_active_tool(self):
                manager.stop_sketch_modifier()

            def show_sketch_modifier_panel(self, panel):
                panel.session = manager.sketch_modifier
                self.panel = panel

            def stop_sketch_modifier(self):
                manager.stop_sketch_modifier()

        owner = Owner()
        tools = SketchToolSettings(owner)
        button = QtWidgets.QPushButton('Blend Curve')
        button.clicked.connect(lambda: tools.start('blend'))
        QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
        session = manager.sketch_modifier
        hover(-5.5, -2)
        self.assertEqual(session.target, (0, ['a', 'b']))
        hover(-2.5, -2)
        self.assertEqual(session.target, (0, ['b', 'a']))
        manager._on_click()
        self.assertEqual(session.first, (0, ['b', 'a']))
        hover(5.5, 2)  # Nearest end on the second source faces the wrong way.
        self.assertIsNone(session.target)
        hover(2.5, 2)
        self.assertEqual(session.target, (1, ['c', 'd']))
        self.assertEqual(len(session.preview), 3)
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        QtTest.QTest.mouseClick(owner.panel.done_button, QtCore.Qt.LeftButton)
        self.assertIsNone(manager.sketch_modifier)
        self.assertEqual(session.preview, [])
        self.assertEqual(manager.history_edit_graph.to_data(), before)

        QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
        hover(-2.5, -2)
        manager._on_click()
        hover(2.5, 2)
        manager._on_click()
        self.assert_join(manager.history_edit_graph, sketch.id)
        self.assertEqual(len(manager.history_edit_graph.features[1].parameters['entities']), 3)
        QtTest.QTest.mouseClick(owner.panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        self.assert_join(manager.history_edit_graph, sketch.id)
