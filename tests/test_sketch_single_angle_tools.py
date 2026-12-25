"""Explicit signed arc and line angles can be authored with the sketch tools."""
from math import atan2, degrees
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np
from PySide6 import QtCore, QtGui, QtTest

from UI.main.sketch_dimension_editor import viewport_position
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_dimensions import (
    ANGULAR_LABEL_RADIUS, dimension_annotation, dimension_from_selection, measure_dimension, place_dimension,
    update_sketch_dimension,
)
from UI.model.snapshot import load_snapshot, save_snapshot
import test_native_sketch_dimension_edit as native


def example(*, clockwise=False):
    plane = Feature.create('Original sketch coordinates', 'datum_plane', {})
    turn = -1. if clockwise else 1.
    points = {'start': [4., 0.], 'end': [0., -4. * turn], 'through': [-4., 0.],
              'a': [-6., -4.], 'b': [-3., -2.]}
    sketch = Feature.create('Arc and directed line', 'planar_sketch', {
        'points': points, 'entities': [{'type': 'arc', 'points': ['start', 'end', 'through']},
                                      {'type': 'line', 'points': ['a', 'b']}],
    }, plane.id)
    return FeatureGraph([plane, sketch]), sketch


class SingleAngleModelTest(TestCase):
    def test_explicit_arc_sweep_is_signed_and_does_not_change_default_radial_dimension(self):
        for clockwise in (False, True):
            with self.subTest(clockwise=clockwise):
                graph, sketch = example(clockwise=clockwise)
                state = graph.results[sketch.id].constraint_status
                selected = [('arc', ('start', 'end', 'through'))]
                self.assertEqual(dimension_from_selection('auto', selected, state)['kind'], 'arc_radius')
                sweep = dimension_from_selection('arc_sweep', selected, state)
                self.assertAlmostEqual(sweep['value'], -270. if clockwise else 270.)
                placed = place_dimension(sweep, state, [6., 1.])
                anchor, paths, _ = dimension_annotation(placed, state, {})
                np.testing.assert_allclose(anchor, paths[1][16], atol=1.e-9)
                np.testing.assert_allclose(paths[0][0], state.points['start'], atol=1.e-9)
                np.testing.assert_allclose(paths[2][0], state.points['end'], atol=1.e-9)
                self.assertAlmostEqual(placed[ANGULAR_LABEL_RADIUS], np.hypot(6., 1.))
                original = graph.to_data()
                candidate = update_sketch_dimension(graph, sketch.id, placed, '-250' if clockwise else '250')
                actual = candidate.results[sketch.id].constraint_status
                saved, = candidate.feature_step(sketch.id).parameters['constraints']
                self.assertAlmostEqual(measure_dimension(saved, actual), -250. if clockwise else 250., places=6)
                self.assertEqual(graph.to_data(), original)

    def test_line_direction_measures_from_local_x_and_not_from_another_line(self):
        graph, sketch = example()
        state = graph.results[sketch.id].constraint_status
        picked = ('line', ('a', 'b'))
        direction = dimension_from_selection('line_angle', [picked], state)
        self.assertAlmostEqual(direction['value'], degrees(atan2(2., 3.)), places=9)
        reverse = dimension_from_selection('line_angle', [('line', ('b', 'a'))], state)
        self.assertAlmostEqual(reverse['value'], direction['value'] - 180., places=9)
        self.assertIsNone(dimension_from_selection('line_angle', [picked, ('line', ('b', 'a'))], state))
        self.assertIsNone(dimension_from_selection('arc_sweep', [('circle', ('a', 'r'))], state))
        self.assertIsNone(dimension_from_selection('arc_sweep', [picked], state))
        candidate = update_sketch_dimension(graph, sketch.id, direction, '-25')
        solved = candidate.results[sketch.id].constraint_status
        self.assertAlmostEqual(measure_dimension(direction, solved), -25., places=6)

    def test_arc_radius_and_sweep_can_coexist_without_rewriting_one_another(self):
        graph, sketch = example()
        state = graph.results[sketch.id].constraint_status
        source = [('arc', ('start', 'end', 'through'))]
        radius = dimension_from_selection('radius', source, state)
        first = update_sketch_dimension(graph, sketch.id, radius, '4')
        state = first.results[sketch.id].constraint_status
        sweep = place_dimension(dimension_from_selection('arc_sweep', source, state), state, [6., 3.])
        second = update_sketch_dimension(first, sketch.id, sweep, '245')
        with TemporaryDirectory() as loc:
            path = Path(loc, 'Measured sweep and radius.fcad')
            save_snapshot(path, None, [], [], feature_graph=second)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        rows = reopened.feature_step(sketch.id).parameters['constraints']
        self.assertEqual([row['kind'] for row in rows], ['arc_radius', 'arc_sweep'])
        self.assertEqual([row['value'] for row in rows], [4., 245.])
        solved = reopened.results[sketch.id].constraint_status
        self.assertAlmostEqual(measure_dimension(rows[0], solved), 4., places=6)
        self.assertAlmostEqual(measure_dimension(rows[1], solved), 245., places=6)


class SingleAngleNativeTest(TestCase):
    def setUp(self):
        self.fixture = native.NativeSketchDimensionTest()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.fixture.finish_test()
        graph, sketch = example()
        self.fixture.load_sketch(graph, sketch)
        self.manager = self.fixture.manager
        self.view = self.fixture.view
        self.editor = self.fixture.editor
        self.sketch = sketch

    def click_sketch(self, point):
        world = self.manager.get_global_pos_in_sketch(point)
        x, y = viewport_position(self.fixture.plotter, world)
        self.fixture.move_mouse(QtCore.QPoint(x, y))
        self.fixture.pointer.button(True)
        QtTest.QTest.qWait(30)
        self.fixture.pointer.button(False)
        QtTest.QTest.qWait(55)

    def command(self, key, title):
        action = self.view.command_actions[key]
        self.assertEqual(action.text().replace('&', ''), title)
        self.assertTrue(action.isEnabled())
        action.trigger()
        return self.manager.sketch_modifier

    def enter(self, text):
        self.assertTrue(self.editor.active)
        QtTest.QTest.keyClick(self.editor.field, QtCore.Qt.Key_A, QtCore.Qt.ControlModifier)
        QtTest.QTest.keyClicks(self.editor.field, text)
        QtTest.QTest.keyClick(self.editor.field, QtCore.Qt.Key_Return)
        QtTest.QTest.qWait(55)
        self.assertFalse(self.editor.active)

    def test_ribbon_arc_sweep_select_place_and_reopen_existing_from_the_same_arc(self):
        session = self.command('dimension_arc_sweep', 'Угловой размер дуги')
        self.assertIsNone(session.pending)
        self.click_sketch((-4., 0.))
        self.assertEqual(session.pending['kind'], 'arc_sweep')
        self.click_sketch((6., 3.))
        self.assertTrue(self.editor.active)
        self.assertEqual(self.editor.field.text(), '270')
        self.enter('245')
        row, = self.fixture.current()
        self.assertEqual((row['kind'], row['value']), ('arc_sweep', 245.))
        self.assertIn(ANGULAR_LABEL_RADIUS, row)
        actual = self.manager.history_edit_graph.results[self.sketch.id].constraint_status
        midpoint = actual.points['through']
        self.click_sketch(midpoint)
        self.assertTrue(self.editor.active)
        self.assertEqual(self.editor.field.text(), '245')
        self.enter('230')
        row, = self.fixture.current()
        self.assertEqual(row['value'], 230.)
        self.view.stop_sketch_modifier()
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.fixture.current()[0]['value'], 245.)

    def test_ribbon_preselected_line_direction_and_context_command_address_one_constraint(self):
        self.manager.set_history_selection([('entity', 1)], segments=[(1, 0)])
        session = self.command('dimension_line_angle', 'Угловой размер линии')
        self.assertEqual(session.pending['entities'], [['a', 'b']])
        self.click_sketch((-1., -1.5))
        self.enter('-25')
        row, = self.fixture.current()
        self.assertEqual((row['kind'], row['value']), ('line_angle', -25.))
        self.view.stop_sketch_modifier()
        self.manager.set_history_selection([('entity', 1)], segments=[(1, 0)])
        self.assertTrue(self.view.dimension_selected_sketch_entity('line_angle', 1))
        self.assertEqual(self.editor.field.text(), '-25')
        self.enter('30')
        row, = self.fixture.current()
        self.assertEqual(row['value'], 30.)
        baseline = self.manager.history_edit_graph.to_data()
        self.manager.set_history_selection([('entity', 1)], segments=[(1, 0)])
        self.command('dimension_line_angle', 'Угловой размер линии')
        self.assertTrue(self.editor.active)
        self.assertEqual(self.editor.field.text(), '30')
        QtTest.QTest.keyClick(self.editor.field, QtCore.Qt.Key_Escape)
        self.assertFalse(self.editor.active)
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
