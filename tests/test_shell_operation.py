"""Shell measures actual walls and preserves body lineage in multibody files."""

import math
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.body_visibility import solid_body_reference
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.shell_operation import shell_body
from UI.model.surface_operations import shell_faces


def cap_indices(shape):
    return [i for i, face in enumerate(shape.faces()) if face.normal_at().Z > .999]


class ShellGeometryTests(unittest.TestCase):
    def test_closed_shell_has_enclosed_cavity_inside_outside_and_both(self):
        original = cad.Box(10, 8, 6)
        for thickness, outside, expected, size in (
            (-1., 0., 480 - 8 * 6 * 4, (10, 8, 6)),
            (1., 0., 12 * 10 * 8 - 480, (12, 10, 8)),
            (-1., .5, 11 * 9 * 7 - 8 * 6 * 4, (11, 9, 7)),
        ):
            with self.subTest(thickness=thickness, outside=outside):
                result = shell_body(original, 0, [], thickness, outside).solids()[0]
                self.assertTrue(result.is_valid)
                self.assertEqual(len(result.shells()), 2)
                self.assertFalse(result.is_inside((0, 0, 0)))
                self.assertTrue(result.is_inside((0, 0, size[2] / 2 - .2)))
                self.assertAlmostEqual(result.volume, expected, places=6)
                for actual, want in zip(result.bounding_box().size, size):
                    self.assertAlmostEqual(actual, want)

    def test_open_shell_removes_only_selected_cap_at_expected_thickness(self):
        original = cad.Box(10, 8, 6)
        top, = cap_indices(original)
        result = shell_body(original, 0, [top], -1.).solids()[0]
        self.assertEqual(len(result.shells()), 1)
        self.assertAlmostEqual(result.volume, 240.)
        self.assertTrue(result.is_inside((0, 0, -2.5)))  # base
        self.assertFalse(result.is_inside((0, 0, 2.99)))  # opening
        self.assertTrue(result.is_inside((4.5, 0, 0)))
        self.assertFalse(result.is_inside((3.9, 0, 0)))

    def test_rounded_outside_is_an_actual_round_not_a_label(self):
        original = cad.Box(10, 8, 6)
        sharp = shell_body(original, 0, [], 1., join='sharp')
        rounded = shell_body(original, 0, [], 1., join='rounded')
        expected = 2 * (10*8 + 10*6 + 8*6) + math.pi * (10 + 8 + 6) + 4/3 * math.pi
        self.assertAlmostEqual(rounded.volume, expected, places=5)
        self.assertGreater(sharp.volume, rounded.volume)
        self.assertTrue(sharp.is_inside((5.85, 4.85, 0)))
        self.assertFalse(rounded.is_inside((5.85, 4.85, 0)))

    def test_multibody_preserves_untouched_solid_and_rejects_cross_body_faces(self):
        left = cad.Box(10, 8, 6).solids()[0]
        right = (cad.Pos(20, 0, 0) * cad.Box(4, 3, 2)).solids()[0]
        shape = cad.Part([left, right])
        caps = cap_indices(shape)
        right_cap = next(i for i in caps if shape.faces()[i].center().X >= 20)
        left_cap = next(i for i in caps if i != right_cap)
        result = shell_body(shape, 0, [left_cap], -1.)
        self.assertTrue(result.solids()[1].is_same(right))
        self.assertAlmostEqual(result.volume, 240 + 24)
        with self.assertRaisesRegex(ValueError, 'same body'):
            shell_body(shape, 0, [left_cap, right_cap], -1.)

    def test_lineage_and_old_feature_format_survive_reopening(self):
        first = Feature.create('A', 'primitive', {'type': 'box', 'dimensions': [10, 8, 6]})
        second = Feature.create('B', 'primitive', {'type': 'box', 'dimensions': [4, 3, 2],
                                                  'position': [20, 0, 0]}, first.id)
        prefix = FeatureGraph([first, second])
        shape, names = prefix.results[second.id], prefix.body_names[second.id]
        cap_a = next(i for i in cap_indices(shape) if shape.faces()[i].center().X < 10)
        target = solid_body_reference(shape.solids(), names, 0)
        self.assertIsInstance(target, str)
        closed = Feature.create('Closed shell', 'shell', {'target': target, 'faces': [],
                                'thickness': -1, 'outside': .5, 'join': 'sharp'}, second.id)
        graph = FeatureGraph.from_data(FeatureGraph([first, second, closed]).to_data())
        self.assertEqual(graph.body_names[closed.id], names)
        self.assertAlmostEqual(graph.results[closed.id].volume, 501 + 24)
        old_reference = make_reference(second.id, shape, 'face', cap_a, names)
        old = Feature.create('Legacy Shell', 'shell', {'face': old_reference, 'body_face': old_reference,
                                                       'thickness': 1}, second.id)
        legacy = FeatureGraph.from_data(FeatureGraph([first, second, old]).to_data())
        original = prefix.results[first.id]
        expected = shell_faces(original, cap_indices(original), 1)
        self.assertAlmostEqual(legacy.results[old.id].volume, expected.volume + 24)

    def test_reject_void_without_valid_walls(self):
        part = cad.Box(10, 8, 6)
        with self.assertRaisesRegex(ValueError, 'does not fit'):
            shell_body(part, 0, [], -5)


if __name__ == '__main__':
    unittest.main()
