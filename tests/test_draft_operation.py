"""Measure actual sectional draft angles, including a nonzero starting angle."""

import math
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.draft_operation import draft_datums, draft_operation
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.geometry_references import make_reference
from UI.model.solid_details import draft_faces


def wall_index(shape):
    return next(i for i, f in enumerate(shape.faces()) if f.normal_at().X > .8)


def wall_angles(shape):
    return [math.degrees(math.asin(f.normal_at().Z))
            for f in sorted(shape.faces(), key=lambda face: face.center().Z)
            if f.geom_type == cad.GeomType.PLANE and f.normal_at().X > .8]


class DraftOperationTest(unittest.TestCase):
    def test_absolute_and_relative_have_different_section_slopes(self):
        cube = cad.Box(10, 8, 6)
        base = cad.Plane((0, 0, -3))
        before = draft_faces(cube, [cube.faces()[wall_index(cube)]], base, 7)
        for mode, value, desired in (('relative', 5, 12), ('absolute', 5, 5), ('absolute', .5, .5)):
            with self.subTest(mode=mode, value=value):
                after = draft_operation(before, [wall_index(before)], base, value, angle_mode=mode)
                self.assertAlmostEqual(wall_angles(after)[0], desired, places=7)
                edge = 5 - 4 * math.tan(math.radians(desired))
                self.assertTrue(after.is_inside((edge - .01, 0, 1)))
                self.assertFalse(after.is_inside((edge + .01, 0, 1)))

    def test_zero_target_is_not_silently_applied_to_an_existing_draft(self):
        cube = cad.Box(10, 8, 6)
        base = cad.Plane((0, 0, -3))
        before = draft_faces(cube, [cube.faces()[wall_index(cube)]], base, 7)
        with self.assertRaisesRegex(ValueError, 'exactly 0'):
            draft_operation(before, [wall_index(before)], base, 0, angle_mode='absolute')

    def test_two_sides_and_flip_at_neutral_plane(self):
        cube = cad.Box(10, 8, 6)
        i = wall_index(cube)
        for flip, expected in ((False, (-6, 10)), (True, (-10, 6))):
            with self.subTest(flip=flip):
                solid = draft_operation(cube, [i], cad.Plane.XY, 10, other=6, sides='two', flip=flip)
                self.assertTrue(solid.is_valid)
                self.assertEqual(len(solid.solids()), 1)
                for actual, wanted in zip(wall_angles(solid), expected, strict=True):
                    self.assertAlmostEqual(actual, wanted, places=7)
                self.assertTrue(solid.is_inside((4.999, 0, 0)))
                self.assertFalse(solid.is_inside((5.001, 0, 0)))

    def test_one_side_parting_keeps_far_wall_and_symmetric_changes_both(self):
        cube = cad.Box(10, 8, 6)
        right = wall_index(cube)
        one = draft_operation(cube, [right], cad.Plane.XY, 10, sides='one', mode='parting')
        self.assertEqual(list(map(round, wall_angles(one))), [0, 10])
        self.assertTrue(one.is_inside((4.99, 0, -2)))
        self.assertFalse(one.is_inside((4.99, 0, 2)))
        symmetric = draft_operation(cube, [right], cad.Plane.XY, 10, sides='symmetric')
        self.assertEqual(list(map(round, wall_angles(symmetric))), [-10, 10])

    def test_pull_and_parting_are_independent_and_must_be_orthogonal(self):
        cube = cad.Box(10, 8, 6)
        pull = {'kind': 'plane', 'origin': [0, 0, 3], 'normal': [0, 0, 1]}
        horizontal = next(i for i, e in enumerate(cube.edges()) if abs(e.tangent_at(.5).Z) < 1.e-9)
        _, datum = draft_datums(cube, pull, {'kind': 'edge', 'index': horizontal})
        self.assertAlmostEqual(datum.origin.Z, cube.edges()[horizontal].center().Z)
        vertical = next(i for i, e in enumerate(cube.edges()) if abs(e.tangent_at(.5).Z) > .999)
        with self.assertRaisesRegex(ValueError, 'perpendicular'):
            draft_datums(cube, pull, {'kind': 'edge', 'index': vertical})
        with self.assertRaisesRegex(ValueError, 'cross'):
            draft_operation(cube, [wall_index(cube)], cad.Plane((0, 0, 3)), 10, mode='parting')

    def test_roundtrip_dependencies_and_other_body_stability(self):
        source = Feature.create('Block', 'primitive', {'type': 'box', 'dimensions': [10, 8, 6]})
        neighbor = Feature.create('Other', 'primitive', {'type': 'box', 'dimensions': [2, 2, 2],
                                                          'position': [18, 0, 0]}, source.id)
        datum = Feature.create('Parting Plane', 'datum_plane', {'origin': [0, 0, 0]})
        prefix = FeatureGraph([source, neighbor, datum])
        shape = prefix.results[neighbor.id]
        names = prefix.body_names[neighbor.id]
        face = {'kind': 'face', 'reference': make_reference(neighbor.id, shape, 'face', wall_index(shape),
                                                              names, body_frame=True)}
        step = Feature.create('Draft', 'draft', {'faces': [face], 'draft_type': 'parting', 'sides': 'two',
            'pull': {'kind': 'plane', 'origin': [0, 0, 3], 'normal': [0, 0, 1]},
            'parting_tool': {'kind': 'plane', 'feature_id': datum.id}, 'angle': 10, 'second_angle': 6}, neighbor.id)
        graph = FeatureGraph.from_data(FeatureGraph([source, neighbor, datum, step]).to_data())
        self.assertEqual(graph.body_names[step.id], names)
        self.assertTrue(graph.results[step.id].solids()[1].is_same(graph.results[neighbor.id].solids()[1]))
        with self.assertRaises(RebuildError):
            FeatureGraph([source, neighbor, step, datum])

    def test_legacy_feature_uses_original_angle_behavior(self):
        first = Feature.create('Block', 'primitive', {'type': 'box', 'dimensions': [10, 8, 6]})
        graph = FeatureGraph([first])
        shape = graph.results[first.id]
        i = wall_index(shape)
        face = {'kind': 'face', 'reference': make_reference(first.id, shape, 'face', i, graph.body_names[first.id])}
        neutral = {'kind': 'plane', 'origin': [0, 0, 0], 'normal': [0, 0, 1]}
        step = Feature.create('Legacy Draft', 'draft', {'faces': [face], 'neutral': neutral, 'angle': 10}, first.id)
        full = FeatureGraph.from_data(FeatureGraph([first, step]).to_data())
        self.assertAlmostEqual(full.results[step.id].volume, 480)
        self.assertEqual(list(map(round, wall_angles(full.results[step.id]))), [10])


if __name__ == '__main__':
    unittest.main()
