"""Hole reference distances are real dimensions, not cached world points."""
from pathlib import Path
import sys
import unittest

import build123d as cad
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.hole_position_refs import hole_reference_distance, hole_reference_offsets, resolve_hole_reference
from UI.model.surface_operations import hole_face_frame, hole_face_offsets


def _top(shape):
    return next((i, face) for i, face in enumerate(shape.faces()) if face.normal_at().Z > .99)


class HolePositionReferenceTest(unittest.TestCase):
    def test_perpendicular_distance_one_and_two_references(self):
        part = cad.Box(10, 8, 6)
        _, face = _top(part)
        left = min(face.edges(), key=lambda edge: edge.center().X)
        front = min(face.edges(), key=lambda edge: edge.center().Y)
        initial = hole_face_offsets(face, (2, 1, 3))
        self.assertAlmostEqual(hole_reference_distance(face, left, initial), 7)
        self.assertAlmostEqual(hole_reference_distance(face, front, initial), 5)
        for refs, expected in [([(left, 4)], [-1, 1, 3]), ([(left, 4), (front, 2)], [-1, -2, 3])]:
            q, r = hole_reference_offsets(face, initial, refs)
            center, _, u, v = hole_face_frame(face)
            np.testing.assert_allclose(center + u * q + v * r, expected)
        right = max(face.edges(), key=lambda edge: edge.center().X)
        with self.assertRaisesRegex(ValueError, 'parallel'):
            hole_reference_offsets(face, initial, [(left, 4), (right, 2)])
        bottom_edge = next(e for e in part.edges() if e.center().Z < -2.9)
        with self.assertRaisesRegex(ValueError, 'placement face'):
            hole_reference_offsets(face, initial, [(bottom_edge, 2)])

    def test_roundtrip_and_rebuild_keep_both_edge_distances(self):
        box = Feature.create('Block', 'primitive', {'type': 'box', 'dimensions': ['w', 8, 6]})
        prefix = FeatureGraph([box], {'w': 10})
        shape = prefix.results[box.id]
        face_index, face = _top(shape)
        names = prefix.body_names[box.id]
        refs = [min(face.edges(), key=lambda edge: getattr(edge.center(), axis)) for axis in ('X', 'Y')]
        index = [next(i for i, edge in enumerate(shape.edges()) if edge.is_same(ref)) for ref in refs]
        ref = make_reference(box.id, shape, 'face', face_index, names, body_frame=True)
        hole = Feature.create('Referenced Hole', 'hole', {
            'face': ref, 'diameter': 1, 'depth': 2, 'offset_u': 0., 'offset_v': 0.,
            'position_references': [{'edge': make_reference(box.id, shape, 'edge', i, names, body_frame=True),
                                     'distance': d} for i, d in zip(index, (4, 3))],
        }, box.id)
        graph = FeatureGraph.from_data(FeatureGraph([box, hole], {'w': 10}).to_data())
        self.assertFalse(graph.results[hole.id].is_inside((-1, -1, 2)))
        graph.set_parameters({'w': 12})
        self.assertIn(hole.id, graph.results, graph.blocked)
        result = graph.results[hole.id]
        self.assertTrue(result.is_inside((-1, -1, 2)))
        self.assertFalse(result.is_inside((-2, -1, 2)))

    def test_nearby_but_different_edge_is_not_rebound(self):
        def prism(left_x):
            points = [(left_x, 0, 0), (10, 0, 0), (10, 8, 0), (0, 8, 0)]
            return cad.extrude(cad.Face(cad.Wire.make_polygon(points)), amount=4)
        original, edited = prism(0), prism(.04)
        _, face = _top(original)
        left = min(face.edges(), key=lambda edge: edge.center().X)
        index = next(i for i, edge in enumerate(original.edges()) if edge.is_same(left))
        reference = make_reference('input', original, 'edge', index)
        with self.assertRaisesRegex(ValueError, 'could not be matched'):
            resolve_hole_reference(reference, edited, 'input', None)


if __name__ == '__main__':
    unittest.main()
