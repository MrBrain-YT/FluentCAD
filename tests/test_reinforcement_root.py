from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.reinforcement_root import reinforcement_join


class ReinforcementRootTest(unittest.TestCase):
    def setUp(self):
        self.body = cad.Solid.make_box(10, 8, 4)
        self.rib = cad.Solid.make_box(4, 1, 3, plane=cad.Plane(origin=(2, 3.5, 4)))

    def test_radius_changes_real_concave_root_but_preserves_the_outer_stock_box(self):
        flat = reinforcement_join(self.body, self.rib)
        result = reinforcement_join(self.body, self.rib, .35)
        self.assertAlmostEqual(flat.volume, 332.)
        self.assertGreater(result.volume, flat.volume)
        self.assertEqual(len([f for f in result.faces() if f.geom_type == cad.GeomType.CYLINDER]), 4)
        self.assertTrue(result.is_valid)
        self.assertAlmostEqual(result.bounding_box().max.X, flat.bounding_box().max.X)
        self.assertAlmostEqual(result.bounding_box().max.Z, flat.bounding_box().max.Z)

    def test_disconnected_reinforcement_or_oversized_root_fail(self):
        with self.assertRaisesRegex(ValueError, 'one selected body'):
            reinforcement_join(self.body, self.rib.translate((0, 0, 5)), .35)
        with self.assertRaisesRegex(ValueError, 'root radius'):
            reinforcement_join(self.body, self.rib, 30)
