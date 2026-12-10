"""Check real chamfer profiles, reference sides and grouped feature rebuilds."""
import math
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.chamfer_operations import ChamferSpec, chamfer_groups, chamfer_reference_face
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference


class ChamferGroupTest(unittest.TestCase):
    def setUp(self):
        self.box = cad.Box(10, 8, 6)
        self.side = chamfer_reference_face(self.box, 0)

    def section_xy(self, result):
        return {(round(v.center().X, 7), round(v.center().Y, 7))
                for v in cad.section(result, section_by=cad.Plane.XY).vertices()}

    def test_two_distance_flip_exchanges_actual_face_offsets(self):
        shape = self.box
        a, b = [chamfer_groups(shape, [ChamferSpec(((0, self.side),), 'two', 1, 2, flip=flip)])
                for flip in (False, True)]
        self.assertAlmostEqual(a.volume, 474.)
        self.assertAlmostEqual(b.volume, a.volume)
        self.assertIn((-5, -3), self.section_xy(a))
        self.assertIn((-3, -4), self.section_xy(a))
        self.assertIn((-5, -2), self.section_xy(b))
        self.assertIn((-4, -4), self.section_xy(b))

    def test_distance_and_angle_against_known_section(self):
        shape = chamfer_groups(self.box, [ChamferSpec(((0, self.side),), 'angle', 1., angle=60.)])
        self.assertAlmostEqual(shape.volume, self.box.volume - 3 * math.tan(math.radians(60.)))
        self.assertIn((-5, -3), self.section_xy(shape))
        self.assertIn((round(-5 + math.sqrt(3), 7), -4), self.section_xy(shape))
        for angle in (0, 90, float('nan')):
            with self.assertRaisesRegex(ValueError, 'angle'):
                chamfer_groups(self.box, [ChamferSpec(((0, self.side),), 'angle', 1., angle=angle)])

    def test_groups_can_mix_modes_without_reordering_or_touching_other_bodies(self):
        another = cad.Box(10, 8, 6).moved(cad.Location((25, 0, 0)))
        part = cad.Part([another.solid(), self.box.solid()])
        edge = next(i for i, edge in enumerate(part.edges()) if edge.is_same(self.box.edges()[0]))
        other_edge = next(i for i, item in enumerate(part.edges()) if item.is_same(self.box.edges()[6]))
        face = chamfer_reference_face(part, edge)
        result = chamfer_groups(part, [ChamferSpec(((edge, face),), 'two', 1., 2.),
                                       ChamferSpec(((other_edge, None),), 'equal', .5)])
        self.assertTrue(result.solids()[0].is_same(part.solids()[0]))
        self.assertAlmostEqual(result.solids()[1].volume, 473.25)

    def test_bad_reference_and_duplicate_rejected(self):
        with self.assertRaisesRegex(ValueError, 'two planar faces'):
            chamfer_groups(self.box, [ChamferSpec(((0, 5),), 'two', 1., 2.)])
        spec = ChamferSpec(((0, None),), 'equal', 1.)
        with self.assertRaisesRegex(ValueError, 'only one'):
            chamfer_groups(self.box, [spec, spec])

    def test_legacy_chamfer_document_still_rebuilds(self):
        box = Feature.create('Block', 'primitive', {'type': 'box', 'dimensions': [10, 8, 6]})
        start = FeatureGraph([box])
        ref = make_reference(box.id, start.results[box.id], 'edge', 0)
        old = Feature.create('Old Chamfer', 'chamfer', {'edges': [ref], 'distance': 1}, box.id)
        graph = FeatureGraph.from_data(FeatureGraph([box, old]).to_data())
        self.assertIn(old.id, graph.results)
        self.assertLess(graph.results[old.id].volume, graph.results[box.id].volume)


if __name__ == '__main__':
    unittest.main()
