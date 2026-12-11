"""Numeric arc-length and rejection coverage for the bounded body path pattern."""
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.path_pattern import build_path_pattern, eligible_sketch_paths, open_path, path_pattern_translations


class PathPatternTest(unittest.TestCase):
    def test_open_chain_exact_spacing_and_extent_with_reverse(self):
        plane = Feature.create('XY', 'datum_plane', {})
        path = Feature.create('Corner', 'planar_sketch', {
            'points': {'a': [10, 0], 'b': [20, 0], 'c': [20, 20]},
            'entities': [{'type': 'line', 'points': ['a', 'b', 'c']}],
        }, plane.id)
        graph = FeatureGraph([plane, path])
        (_, refs, wire), = eligible_sketch_paths(graph.features, graph.results)
        self.assertAlmostEqual(wire.length, 30.)
        self.assertEqual([tuple(offset) for offset in path_pattern_translations(wire, 3, 'spacing', 10.)],
                         [(10., 0., 0.), (10., 10., 0.)])
        reverse = open_path(refs, graph.results, reverse=True)
        offsets = path_pattern_translations(reverse, 3, 'extent', 24.)
        for actual, expected in zip(offsets, [(0., -12., 0.), (-4., -20., 0.)]):
            for a, e in zip(actual, expected):
                self.assertAlmostEqual(a, e)
        box = cad.Box(2, 3, 4)
        result = build_path_pattern(box, (0,), wire, 3, 'extent', 24.)
        self.assertTrue(box.solids()[0].is_same(result.solids()[0]))
        self.assertEqual([tuple(body.bounding_box().size) for body in result.solids()], [(2., 3., 4.)] * 3)

    def test_closed_branch_stale_and_overrun_do_not_silently_build(self):
        plane = Feature.create('XY', 'datum_plane', {})
        closed = Feature.create('Ring', 'planar_sketch', {
            'points': {'c': [0, 0]}, 'entities': [{'type': 'circle', 'center': 'c', 'radius': 10}],
        }, plane.id)
        branch = Feature.create('Branch', 'planar_sketch', {
            'points': {'a': [0, 0], 'b': [20, 0], 'c': [20, 20], 'd': [20, -20]},
            'entities': [{'type': 'line', 'points': ['a', 'b', 'c']}, {'type': 'line', 'points': ['b', 'd']}],
        }, plane.id)
        graph = FeatureGraph([plane, closed, branch])
        self.assertEqual(list(eligible_sketch_paths(graph.features, graph.results)), [])
        with self.assertRaisesRegex(ValueError, 'sketch path is missing'):
            open_path([[branch.id, 'wrong']], graph.results)
        wire = cad.Wire([cad.Edge.make_line((0, 0, 0), (20, 0, 0))])
        with self.assertRaisesRegex(ValueError, 'past the end'):
            path_pattern_translations(wire, 3, 'spacing', 10.1)
