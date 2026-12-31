"""Reopen the Plastic lesson and exercise the dimensions used in its walkthrough."""

import math
from pathlib import Path
import unittest

from UI.model.snapshot import load_snapshot


PROJECT = Path(__file__).resolve().parents[1] / 'example' / 'Lessons' / '05-Plastic.fcad'


class PlasticLessonTest(unittest.TestCase):
    def check_geometry(self, graph, wall, height, pilot, case_height):
        self.assertFalse(graph.blocked)
        self.assertEqual(len(graph.results), len(graph.features))
        solid, = graph.latest_solid.solids()
        self.assertTrue(solid.is_valid)
        self.assertAlmostEqual(solid.bounding_box().size.Z, case_height, places=5)
        self.assertAlmostEqual(solid.bounding_box().min.Z, -wall, places=5)
        for x in (-39, 39):
            for y in (-21, 21):
                # The blind pilot stops 2 mm above the floor, independent of post height.
                self.assertTrue(solid.is_inside((x, y, 1.99)))
                self.assertFalse(solid.is_inside((x, y, 2.01)))
                self.assertFalse(solid.is_inside((x + pilot / 2 - .01, y, height - .1)))
                self.assertTrue(solid.is_inside((x + pilot / 2 + .01, y, height - .1)))
                self.assertFalse(solid.is_inside((x + 3, y, height + .1)))
                for wx, wy in ((math.copysign(47, x), y), (x, math.copysign(29, y))):
                    self.assertTrue(solid.is_inside((wx, wy, height - 4.1)))
                    self.assertFalse(solid.is_inside((wx, wy, height - 3.9)))
        for x in (-44, 44):
            self.assertTrue(solid.is_inside((x, .3 * wall - .01, 4)))
            self.assertFalse(solid.is_inside((x, .3 * wall + .01, 4)))
        for x in range(-21, 22, 6):
            self.assertFalse(solid.is_inside((x, 0, -wall / 2)))
            self.assertTrue(solid.is_inside((x + 2, 0, -wall / 2)))

    def test_snapshot_rebuild_and_restore(self):
        saved, _, _, graph, view = load_snapshot(PROJECT, include_feature_graph=True, include_view=True)
        self.assertTrue(saved.is_valid)
        self.assertAlmostEqual(saved.volume, graph.latest_solid.volume, places=4)
        names = graph.body_names[graph.latest_solid_id]
        self.assertEqual(names[0], view['body_appearances'][0]['body'])
        self.assertEqual([step.kind for step in graph.features].count('plastic_screw_boss'), 4)
        self.check_geometry(graph, 2.4, 12, 3.2, 18)
        original = graph.parameters
        graph.set_parameters(dict(original, wall=2.8, bossHeight=14, pilotDia=3.6))
        self.check_geometry(graph, 2.8, 14, 3.6, 18)
        graph.set_parameters(original)
        self.check_geometry(graph, 2.4, 12, 3.2, 18)
        self.assertEqual(graph.body_names[graph.latest_solid_id], names)
        self.assertAlmostEqual(saved.volume, graph.latest_solid.volume, places=4)


if __name__ == '__main__':
    unittest.main()
