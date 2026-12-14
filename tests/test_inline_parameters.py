"""A preview plan validates named assignments without mutating the live parameters."""
import unittest

from UI.model.inline_parameters import InlineField, prepare_inline_parameters
from UI.model.parameter_annotations import ParameterExpressions


class InlineParameterPlanTest(unittest.TestCase):
    def test_draft_plan_can_link_new_and_existing_parameters(self):
        original = ParameterExpressions({'old': '2 mm'}, {'old': {'comment': 'Legacy input'}})
        plan = prepare_inline_parameters(original, [InlineField('width = height + old', 'length', 'in'),
                                                   InlineField('height = 1 in', 'length', 'in'),
                                                   InlineField('width / 2', 'length', 'in')])
        self.assertEqual(plan.created, ('width', 'height'))
        self.assertEqual(plan.arguments, ('width', 'height', 'width / 2'))
        self.assertEqual(tuple(round(n, 4) for n in plan.values), (27.4, 25.4, 13.7))
        self.assertEqual(plan.parameters.annotations, {
            'old': {'comment': 'Legacy input'}, 'width': {'favorite': True}, 'height': {'favorite': True}})
        self.assertEqual(original, {'old': '2 mm'})
        self.assertEqual(original.annotations, {'old': {'comment': 'Legacy input'}})

    def test_bare_lengths_use_display_units_exactly_once(self):
        plan = prepare_inline_parameters({}, [InlineField('width = 2 + .5', 'length', 'in'),
                                               InlineField('1 / 2', 'length', 'in')])
        self.assertEqual(plan.arguments, ('width', 12.7))
        self.assertAlmostEqual(plan.values[0], 63.5)
        self.assertEqual(plan.parameters['width'], '(2 + .5) * 1 in')
        with self.assertRaisesRegex(ValueError, 'angle units'):
            prepare_inline_parameters(plan.parameters, [InlineField('width', 'angle')])
        self.assertAlmostEqual(plan.values[1], 12.7)

    def test_invalid_definitions_reject_the_entire_plan(self):
        examples = [
            (['old = 1'], 'already in use'), (['foo = 1', 'foo = 2'], 'already in use'),
            (['cos = 1'], 'parameter name'), (['class = 1'], 'parameter name'),
            (['foo = foo'], 'Circular'), (['foo = bar', 'bar = foo'], 'Circular'),
            (['foo = 1 = 2'], 'one assignment'), (['foo ='], 'one assignment'),
            (['foo = mystery'], 'Unknown parameter'), (['foo = 30 deg'], 'length units'),
            (['future = 2'], 'already in use'), (['foo = before'], 'Unknown parameter'),
        ]
        base = ParameterExpressions({'old': 3})
        for inputs, diagnostic in examples:
            with self.subTest(inputs=inputs), self.assertRaisesRegex(ValueError, diagnostic):
                prepare_inline_parameters(base, [InlineField(text, 'length', 'mm') for text in inputs],
                                          scoped_values={'before': 4}, reserved_names={'future'})
        self.assertEqual(base, {'old': 3})
        result = prepare_inline_parameters(base, [InlineField('before + old', 'length', 'in')],
                                           scoped_values={'before': 4})
        self.assertEqual(result.arguments, ('before + old',))
        self.assertEqual(result.values, (7,))
