"""Explicit units, arithmetic grammar, and Qt spinbox model-unit round trips."""
import math
import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.model.document_units import length_expression
from UI.model.expressions import evaluate_expression, expression_dependencies
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError, resolve_parameters


class QuantityExpressionsTest(unittest.TestCase):
    def test_mixed_length_units_and_ratio(self):
        self.assertAlmostEqual(evaluate_expression('1 in + 2 mm + 1e-2 m'), 37.4)
        self.assertAlmostEqual(evaluate_expression('(2.54cm / 1 in) * 5', expected='scalar'), 5)
        self.assertAlmostEqual(evaluate_expression('2 mm * (1 in / 25.4 mm)', expected='length'), 2)
        self.assertAlmostEqual(evaluate_expression('1 ft - 3 in'), 228.6)

    def test_trig_angles_and_symbol_extraction(self):
        values = {'width': 10., 'theta': 60., 'sin': 3.}
        self.assertAlmostEqual(evaluate_expression('width * cos(theta * 1 deg) + sin', values), 8)
        self.assertEqual(expression_dependencies('sin(45°) * sin + width * cos(theta)'), {'sin', 'width', 'theta'})
        self.assertAlmostEqual(evaluate_expression('sin(1.5707963267948966 rad)'), 1)

    def test_invalid_units_bounds_and_syntax(self):
        for expression in ('1 mm + 2 deg', 'sin(1 mm)', 'tan(90°)', 'sin(45 deg, 90 deg)',
                           'sin(x=1)', 'cos.__call__(2)', '[sin(2)]', '__fcad_quantity_0 + 1 mm',
                           '1e999 mm', '9e99 m', '2 ** -25', '(2 mm) ** .5', '2 mm / 0',
                           '1 kg', '1mm3', '1' + '+1' * 35, '1' + ' ' * 256):
            with self.subTest(expression=expression), self.assertRaises(ValueError):
                evaluate_expression(expression)
        for expression, expected in [('2 mm', 'scalar'), ('2 deg', 'length'), ('2 mm * 2 mm', 'length')]:
            with self.subTest(expression=expression, expected=expected), self.assertRaises(ValueError):
                evaluate_expression(expression, expected=expected)

    def test_document_scaling_and_topological_dependencies(self):
        self.assertEqual(length_expression('1 in + 2 mm', 'ft'), '1 in + 2 mm')
        self.assertEqual(length_expression('depth / 2', 'in'), 'depth / 2')
        self.assertAlmostEqual(evaluate_expression(length_expression('1 / 2', 'in')), 12.7)
        result = resolve_parameters({'x': 'width * sin(theta)', 'width': '2 in', 'theta': '30 deg'})
        self.assertAlmostEqual(result['x'], 25.4)
        self.assertIs(type(result['x']), float)
        with self.assertRaisesRegex(RebuildError, 'must be angles'):
            resolve_parameters({'x': 'sin(width)', 'width': '1 in'})
        with self.assertRaisesRegex(RebuildError, 'Circular'):
            resolve_parameters({'x': 'sin(y)', 'y': 'x'})

    def test_graph_rebuild_validates_length_fields_and_whole_number_counts(self):
        box = Feature('box', 'Box', 'primitive', {
            'type': 'box', 'dimensions': ['width', '2 mm', '3 mm'], 'position': ['20 mm', 0, 0]})
        pattern = Feature('pattern', 'Radial array', 'circular_pattern',
                          {'count': 'copies', 'angle': '360 deg'}, 'box')
        args = {'width': '0.5 in', 'copies': '2 cm / 10 mm'}
        result = FeatureGraph((box, pattern), args)
        self.assertAlmostEqual(result.results['box'].volume, 12.7 * 2 * 3)
        self.assertEqual(len(result.latest_solid.solids()), 2)
        for params, message in [
            ({**args, 'copies': '2 mm'}, 'scalar units'),
            ({**args, 'copies': '5 mm / 2 mm'}, 'whole number'),
            ({**args, 'width': '10 deg'}, 'length units'),
        ]:
            with self.subTest(params=params), self.assertRaisesRegex(RebuildError, message):
                FeatureGraph((box, pattern), params)



class QuantitySpinBoxTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_explicit_unit_identical_to_display_suffix_is_preserved(self):
        field = ExpressionSpinBox()
        field.setDecimals(5)
        field.setRange(-9999., 9999.)
        field.set_length_unit('in')
        expr = '2 mm + 1 in'
        self.assertTrue(field.apply_input(expr))
        self.assertAlmostEqual(field.value(), 27.4)
        self.assertEqual(field.stored_expression(), expr)
        self.assertTrue(field.apply_input(field.lineEdit().text(), formatted=True))
        self.assertEqual(field.stored_expression(), expr)
        field.set_length_unit('cm')
        field.load_parameter(expr, {})
        self.assertAlmostEqual(field.value(), 27.4)
        self.assertEqual(field.stored_expression(), expr)
        self.assertFalse(field.apply_input('42 deg'))
        self.assertTrue(field.apply_input('5 / 2'))
        self.assertAlmostEqual(field.value(), 25)
        self.assertIsNone(field.stored_expression())

    def test_angle_locale_and_update_named_expression(self):
        field = ExpressionSpinBox()
        field.setLocale(QtCore.QLocale('ru_RU'))
        field.setRange(-360, 360)
        field.setSuffix('°')
        self.assertTrue(field.apply_input('1,5 rad'))
        self.assertAlmostEqual(field.value(), math.degrees(1.5), places=2)
        self.assertEqual(field.stored_expression(), '1.5 rad')
        field.load_parameter('turn / 2', {'turn': 180})
        field.variables = {'turn': 120}
        self.assertTrue(field.apply_input('turn / 2'))
        self.assertAlmostEqual(field.value(), 60)
        self.assertFalse(field.apply_input('2 mm'))
