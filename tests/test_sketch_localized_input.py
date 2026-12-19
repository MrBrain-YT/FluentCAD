"""Russian dimension entry is normalized only at the two sketch input surfaces."""
import math
import unittest

from UI.model.document_units import canonical_sketch_input, length_expression
from UI.model.expressions import evaluate_expression


class SketchLocalizedInputTest(unittest.TestCase):
    def test_explicit_mixed_length_units_never_get_scaled_by_document_unit(self):
        value = canonical_sketch_input('0,5\u00a0см + 1,25\u202fММ')
        self.assertEqual(value, '0.5 cm + 1.25 mm')
        self.assertEqual(length_expression(value, 'in'), value)
        self.assertAlmostEqual(evaluate_expression(value, expected='length'), 6.25)
        plain = canonical_sketch_input(',5')
        self.assertAlmostEqual(evaluate_expression(length_expression(plain, 'in'), expected='length'), 12.7)

    def test_angles_scientific_notation_and_names(self):
        angle = canonical_sketch_input('2,5e1 град + 0,5 рад')
        self.assertEqual(angle, '2.5e1 deg + 0.5 rad')
        self.assertAlmostEqual(evaluate_expression(angle, expected='angle'), 25. + 90. / math.pi)
        self.assertEqual(canonical_sketch_input('радиус_мм * 1,5'), 'радиус_мм * 1.5')
        self.assertEqual(canonical_sketch_input('sin(30°) * 2mm'), 'sin(30°) * 2mm')
        with self.assertRaises(ValueError):
            evaluate_expression(canonical_sketch_input('1,2,3'))
