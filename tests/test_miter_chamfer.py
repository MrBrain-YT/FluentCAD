from pathlib import Path
import math
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.chamfer_operations import ChamferSpec, chamfer_groups, chamfer_reference_face


class MiterChamferTest(unittest.TestCase):
    def setUp(self):
        self.stock = cad.Solid.make_box(10, 8, 6)
        self.corner = tuple(i for i, edge in enumerate(self.stock.edges())
                            if any(v.center().length < 1e-8 for v in edge.vertices()))

    def test_equal_bevels_meet_at_exact_miter_without_corner_patch(self):
        groups = [ChamferSpec(tuple((i, None) for i in self.corner), 'equal', 1.)]
        result = chamfer_groups(self.stock, groups, corner='miter')
        self.assertTrue(result.is_valid)
        self.assertTrue(any((v.center() - cad.Vector(.5, .5, .5)).length < 1e-8 for v in result.vertices()))
        self.assertEqual(len([f for f in result.faces() if all(abs(a) > 1e-6 for a in f.normal_at())]), 0)
        patched = chamfer_groups(self.stock, groups)
        extra, = [f for f in patched.faces() if all(abs(a) > 1e-6 for a in f.normal_at())]
        self.assertAlmostEqual(extra.area, math.sqrt(3) / 2.)
        self.assertGreater(result.volume, patched.volume)


    def test_single_different_distance_or_angle_matches_known_native_section(self):
        index = self.corner[0]
        side = chamfer_reference_face(self.stock, index)
        for group in (ChamferSpec(((index, side),), 'two', 1., 2., flip=True),
                      ChamferSpec(((index, side),), 'angle', 1., angle=60.)):
            with self.subTest(group=group):
                result = chamfer_groups(self.stock, [group], corner='miter')
                original = chamfer_groups(self.stock, [group])
                self.assertAlmostEqual(result.volume, original.volume, places=6)
                normals = [f.normal_at() for f in original.faces() if sum(abs(t) > 1e-6 for t in f.normal_at()) == 2]
                for normal in normals:
                    self.assertTrue(any(math.isclose(normal.dot(f.normal_at()), 1., abs_tol=1e-8) for f in result.faces()))

    def test_reject_unsupported_curved_edge(self):
        cylinder = cad.Solid.make_cylinder(4, 8)
        with self.assertRaisesRegex(ValueError, 'Miter requires'):
            chamfer_groups(cylinder, [ChamferSpec(((0, None),), 'equal', .5)], corner='miter')
