"""Reopen and resize the shipped Sheet Metal lesson through its native graph."""

import unittest
from pathlib import Path

from UI.model.sheet_flat_pattern import flat_pattern_input
from UI.model.snapshot import load_snapshot


class SheetMetalLessonTest(unittest.TestCase):
    def test_refold_and_saved_pattern_follow_the_document_parameters(self):
        lesson = Path(__file__).resolve().parents[1] / "example/Lessons/04-Sheet-Metal.fcad"
        solid, _, _, graph = load_snapshot(lesson, include_feature_graph=True)
        self.assertAlmostEqual(solid.volume, graph.latest_solid.volume, places=5)
        original = graph.parameters
        _, _, base, bends, unfold, _, cut, refold, pattern = graph.features
        initial_height = solid.bounding_box().size.Z

        def verify():
            self.assertFalse(graph.blocked)
            self.assertEqual(graph.latest_solid_id, refold.id)
            self.assertTrue(graph.latest_solid.is_valid)
            self.assertEqual(len(graph.latest_solid.solids()), 1)
            spec = flat_pattern_input(graph, refold.id)
            self.assertEqual(len(spec.bends), 4)
            self.assertTrue(all(b.angle == graph.parameters["wallAngle"] and b.radius == graph.parameters["bendR"]
                                for b in spec.bends))
            blank = graph.results[pattern.id]
            self.assertEqual(blank, spec.develop(.5))
            self.assertAlmostEqual(blank.length, 220.)
            self.assertAlmostEqual(blank.width, 104.)
            self.assertEqual(len(blank.slots), 11)
            self.assertEqual(len(blank.holes), 4)
            self.assertTrue(all(abs(r * 2 - graph.parameters["mountDia"]) < 1.e-6 for _, _, r in blank.holes))
            self.assertAlmostEqual(graph.results[base.id].volume, graph.results[bends.id].volume, places=5)
            self.assertAlmostEqual(graph.results[unfold.id].volume, graph.results[base.id].volume, places=5)
            self.assertAlmostEqual(graph.results[cut.id].volume, graph.latest_solid.volume, places=5)
            self.assertAlmostEqual(blank.area * graph.parameters["gauge"], graph.latest_solid.volume, places=5)

        verify()
        graph.set_parameters(dict(original, wallAngle=60., bendR=3., gauge=1.5, mountDia=8.))
        verify()
        self.assertLess(graph.latest_solid.bounding_box().size.Z, initial_height)
        graph.set_parameters(original)
        verify()
        self.assertAlmostEqual(solid.volume, graph.latest_solid.volume, places=5)
