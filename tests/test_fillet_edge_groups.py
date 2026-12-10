"""Real OCC geometry and source identity for multi-set fillets."""
import math
import sys
import unittest
from pathlib import Path

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.surface_operations import fillet_edge_groups


class FilletEdgeGroupTest(unittest.TestCase):
    def test_two_independent_radii_on_one_solid(self):
        box = cad.Box(10, 8, 6)
        result = fillet_edge_groups(box, [([0], .5, None), ([6], 1.1, None)])
        self.assertTrue(result.is_valid)
        cylinders = [round(face.radius, 6) for face in result.faces() if face.geom_type == cad.GeomType.CYLINDER]
        self.assertEqual(sorted(cylinders), [.5, 1.1])
        self.assertAlmostEqual(result.volume, box.volume - 6 * (1 - math.pi / 4) * (.5 ** 2 + 1.1 ** 2))

    def test_reject_duplicate_and_conflicting_tangent_contours(self):
        slot = cad.extrude(cad.SlotOverall(10, 4), amount=5)
        top = [index for index, edge in enumerate(slot.edges()) if abs(edge.center().Z - 5) < 1e-7]
        self.assertEqual(len(top), 4)
        with self.assertRaisesRegex(ValueError, 'only one'):
            fillet_edge_groups(slot, [([top[0]], .3, None), ([top[0]], .4, None)])
        with self.assertRaisesRegex(ValueError, 'same contour'):
            fillet_edge_groups(slot, [([top[0]], .3, None), ([top[1]], .4, None)])
        self.assertTrue(fillet_edge_groups(slot, [(top, .3, None)]).is_valid)

    def test_intermediate_point_changes_geometry_at_measured_position(self):
        box = cad.Box(10, 8, 6)
        # Opposite vertical edges have different OCC traversal directions.
        # The section at Z=-1.5 is 25% from the labeled start in both cases.
        for edge in (0, 2):
            with self.subTest(edge=edge):
                result = fillet_edge_groups(box, [([edge], .5, .5, [(25., 1.25)])])
                self.assertTrue(result.is_valid)
                at_point = cad.section(result, section_by=cad.Plane(origin=(0, 0, -1.5))).area
                opposite = cad.section(result, section_by=cad.Plane(origin=(0, 0, 1.5))).area
                self.assertAlmostEqual(at_point, 80 - (1 - math.pi / 4) * 1.25 ** 2, places=4)
                self.assertLess(at_point, opposite - .1)

    def test_reject_invalid_points_and_unsupported_edges(self):
        box = cad.Box(10, 8, 6)
        for points in ([(0, .5)], [(100, .5)], [(50, 0)], [(50, .5), (50, .9)], [(50, float('nan'))]):
            with self.subTest(points=points), self.assertRaises(ValueError):
                fillet_edge_groups(box, [([0], .4, .6, points)])
        with self.assertRaisesRegex(ValueError, 'one straight edge'):
            fillet_edge_groups(box, [([0, 2], .4, .6, [(50., .9)])])
        with self.assertRaisesRegex(ValueError, 'Variable'):
            fillet_edge_groups(box, [([0], .4, None, [(50., .9)])])
        slot = cad.extrude(cad.SlotOverall(10, 4), amount=5)
        straight_top = next(i for i, edge in enumerate(slot.edges())
                            if edge.geom_type == cad.GeomType.LINE and abs(edge.center().Z - 5) < 1e-7)
        arc = next(i for i, edge in enumerate(slot.edges()) if edge.geom_type == cad.GeomType.CIRCLE)
        for edge in (straight_top, arc):
            with self.assertRaisesRegex(ValueError, 'without a tangent chain'):
                fillet_edge_groups(slot, [([edge], .4, .6, [(50., .9)])])

    def test_keep_body_order_and_untouched_solid(self):
        box = cad.Box(10, 8, 6)
        distant = cad.Box(10, 8, 6).moved(cad.Location((30, 0, 0)))
        part = cad.Part([box.solid(), distant.solid()])
        source = list(part.solids())
        groups = [([12], .5, .3), ([18], 1.1, None)]
        result = list(fillet_edge_groups(part, groups).solids())
        self.assertTrue(result[0].is_same(source[0]))
        self.assertAlmostEqual(result[0].volume, source[0].volume)
        self.assertLess(result[1].volume, source[1].volume)
        self.assertGreater(result[1].center().X, 29)
        # Put the later body's set first, without allowing it to become Body 1.
        result = list(fillet_edge_groups(part, [groups[0], ([0], .7, None)]).solids())
        self.assertLess(abs(result[0].center().X), 1)
        self.assertGreater(result[1].center().X, 29)
        self.assertLess(result[0].volume, source[0].volume)


if __name__ == '__main__':
    unittest.main()
