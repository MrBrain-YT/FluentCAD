"""Supplementary angle readouts keep the solver branch and edit in place."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import numpy as np
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_dimensions import (
    ANGULAR_ADJACENT_ARCHIVE, ANGULAR_LABEL_ADJACENT, ANGULAR_LABEL_RAYS,
    dimension_annotation, measure_dimension, supplementary_angle_input, supplementary_editor_text,
    validate_angular_label_placement,
)
from UI.model.snapshot import load_snapshot, save_snapshot
import test_native_sketch_dimension_edit as native_fixture


def sketch_model(sign=1):
    plane = Feature.create('Dimension plane', 'datum_plane', {})
    angle = {'kind': 'angle', 'entities': [['a', 'b'], ['c', 'd']],
             'angle_sector': True, 'centered_angle_label': True, 'value': 'opening' if sign > 0 else '-opening'}
    neighbor = {'kind': 'diameter', 'entities': [['e', '@circle:2']], 'value': 3., 'placement': [5., 5.]}
    sketch = Feature.create('Two independent dimensions', 'planar_sketch', {
        'points': {'a': [0., 0.], 'b': [7., 0.], 'c': [0., 0.],
                   'd': [3.5, sign * 3.5 * math.sqrt(3.)], 'e': [6., 2.]},
        'entities': [{'type': 'line', 'points': ['a', 'b']}, {'type': 'line', 'points': ['c', 'd']},
                     {'type': 'circle', 'center': 'e', 'radius': 1.5}],
        'constraints': [
            angle, neighbor,
            {'kind': 'fixed', 'entities': ['a'], 'value': [0., 0.]},
            {'kind': 'fixed', 'entities': ['b'], 'value': [7., 0.]},
            {'kind': 'fixed', 'entities': ['c'], 'value': [0., 0.]},
        ],
    }, plane.id)
    return FeatureGraph([plane, sketch], {'opening': 60., 'closing': 110.}), sketch


class AdjacentAngularDimensionTest(unittest.TestCase):
    def test_both_signed_solver_branches_and_readout_are_distinct(self):
        for sign in (1, -1):
            base, sketch = sketch_model(sign)
            result = base.results[sketch.id]
            graph = base.with_adjacent_angular_label(sketch.id, 0)
            row = graph.feature_step(sketch.id).parameters['constraints'][0]
            self.assertTrue(row[ANGULAR_LABEL_ADJACENT])
            self.assertEqual(row[ANGULAR_LABEL_RAYS], [1, -1])
            self.assertIs(graph.results[sketch.id], result)
            point, _, shown = dimension_annotation(row, result.constraint_status, graph.values_for(sketch.id))
            self.assertEqual(shown, '120°')
            self.assertAlmostEqual(math.atan2(point[1], point[0]), -sign * math.pi / 3.)
            other = graph.with_opposite_angular_label(sketch.id, 0)
            rotated = other.feature_step(sketch.id).parameters['constraints'][0]
            other_point, _, other_value = dimension_annotation(rotated, result.constraint_status, graph.values_for(sketch.id))
            np.testing.assert_allclose(other_point, -point, atol=1.e-9)
            self.assertEqual(other_value, shown)
            usual = other.with_adjacent_angular_label(sketch.id, 0)
            restored = usual.feature_step(sketch.id).parameters['constraints'][0]
            self.assertNotIn(ANGULAR_LABEL_ADJACENT, restored)
            self.assertEqual(restored['value'], row['value'])
            self.assertEqual(restored['entities'], row['entities'])
            self.assertEqual(supplementary_angle_input('120', {}, row['value'], signed_value=sign * 60.,
                                                      initial='120'), row['value'])
            self.assertEqual(float(supplementary_angle_input('100', {}, row['value'], signed_value=sign * 60.,
                                                           initial='120')), sign * 80.)
            exp = supplementary_angle_input('closing', {'closing': 110.}, row['value'],
                                            signed_value=sign * 60., initial='120')
            self.assertIn('closing', exp)
            for invalid in ('0', '180', '-5'):
                with self.assertRaisesRegex(ValueError, 'supplementary angle'):
                    supplementary_angle_input(invalid, {}, row['value'], signed_value=60., initial='120')
            with self.assertRaises(ValueError):
                validate_angular_label_placement({**row, ANGULAR_LABEL_RAYS: [1, 1]})

    def test_editor_recovers_user_formula_in_the_shown_basis_for_both_signs(self):
        variables = {'closing': 100., 'opening': 75.}
        for sign, expression, expected in (
                (1, '180 - (closing + 5deg)', 'closing + 5deg'),
                (-1, '-(180 - (closing + 5deg))', 'closing + 5deg'),
                (1, 'opening', '180 - (opening)'),
                (-1, '-opening', '180 + (-opening)')):
            with self.subTest(sign=sign, expression=expression):
                shown = supplementary_editor_text(expression, variables, sign * 75.)
                self.assertEqual(shown, expected)
                self.assertEqual(supplementary_angle_input(shown, variables, expression,
                                                          signed_value=sign * 75., initial=shown), expression)
        for original in (75., '75.0', 'closing + 30', '0+' * 130 + '75'):
            self.assertEqual(supplementary_editor_text(original, variables, 75.), '105')

    def test_archive_saves_display_rays_without_rewriting_expression(self):
        graph, sketch = sketch_model()
        presented = graph.with_adjacent_angular_label(sketch.id, 0)
        with TemporaryDirectory() as temp:
            name = Path(temp, 'Supplementary angle.fcad')
            save_snapshot(name, None, [], [], feature_graph=presented)
            opened = load_snapshot(name, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), presented.to_data())
            self.assertAlmostEqual(measure_dimension(opened.feature_step(sketch.id).parameters['constraints'][0],
                                                     opened.results[sketch.id].constraint_status), 60.)
            with ZipFile(name) as file:
                entries = {key: file.read(key) for key in file.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], ANGULAR_ADJACENT_ARCHIVE)
            with ZipFile(name, 'w') as file:
                for key, value in entries.items():
                    file.writestr(key, json.dumps({**meta, 'version': 613}) if key == 'manifest.json' else value)
            with self.assertRaisesRegex(ValueError, 'supplementary angular label archive'):
                load_snapshot(name, include_feature_graph=True)

    def test_native_label_is_stable_and_inline_expression_edits_the_original_angle(self):
        setup = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(setup.doCleanups)
        setup.setUp()
        setup.finish_test()
        graph, sketch = sketch_model()
        setup.load_sketch(graph, sketch)
        manager, view, plotter = setup.manager, setup.view, setup.plotter
        project = manager.history_dimension_projection
        original = manager.history_edit_graph.results[sketch.id]
        actor = project.dimensions[0][0]
        untouched = manager.history_dimension_text[1]
        manager.set_history_selection([('constraint', 0)])
        menu = QtWidgets.QMenu(setup.window)
        self.addCleanup(menu.deleteLater)
        view.add_sketch_context_items(menu)
        item = next(action for action in menu.actions()
                    if action.text() == view.shell_language.text('Show Supplementary Sector'))
        item.trigger()
        active = manager.history_edit_graph
        self.assertIs(active.results[sketch.id], original)
        self.assertIs(project.dimensions[0][0], actor)
        self.assertIs(manager.history_dimension_text[1], untouched)
        self.assertEqual(project.dimensions[0][1][2], '120°')
        setup.open_value()
        self.assertEqual(setup.editor.field.text(), '180 - (opening)')
        self.assertEqual(setup.editor.field.accessibleName(), 'Смежный угол')
        QtTest.QTest.keyClick(setup.editor.field, QtCore.Qt.Key_Return)
        self.assertIs(manager.history_edit_graph, active)
        setup.open_value()
        QtTest.QTest.keyClick(setup.editor.field, QtCore.Qt.Key_A, QtCore.Qt.ControlModifier)
        QtTest.QTest.keyClicks(setup.editor.field, 'closing')
        QtTest.QTest.keyClick(setup.editor.field, QtCore.Qt.Key_Return)
        self.assertFalse(setup.editor.active)
        row = setup.current()[0]
        self.assertTrue(row[ANGULAR_LABEL_ADJACENT])
        self.assertEqual(row['value'], '180 - (closing)')
        state = manager.history_edit_graph.results[sketch.id].constraint_status
        self.assertAlmostEqual(measure_dimension(row, state), 70.)
        self.assertEqual(manager.history_dimension_projection.dimensions[0][1][2], '110°')
        updated = manager.history_edit_graph
        setup.open_value()
        self.assertEqual(setup.editor.field.text(), 'closing')
        QtTest.QTest.keyClick(setup.editor.field, QtCore.Qt.Key_Return)
        self.assertIs(manager.history_edit_graph, updated)
        plotter.setFocus()
        QtTest.QTest.keySequence(plotter, QtGui.QKeySequence('Ctrl+Z'))
        self.assertEqual(manager.history_edit_graph.to_data(), active.to_data())
        QtTest.QTest.keySequence(plotter, QtGui.QKeySequence('Ctrl+Z'))
        self.assertEqual(manager.history_edit_graph.to_data(), setup.before)
