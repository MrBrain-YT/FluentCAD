"""An angled drill point changes exact BREP geometry, not just a preview."""
import math
from dataclasses import replace
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.geometry_references import make_reference
from UI.model.surface_operations import hole_at_face_center


def _top(shape):
    return next(i for i, face in enumerate(shape.faces()) if face.normal_at().Z > .99)


class HoleDrillPointTest(unittest.TestCase):
    def test_section_contains_full_width_shoulder_and_true_cone(self):
        body = cad.Box(12, 10, 12)
        index = _top(body)
        for angle in (90, 118, 135):
            with self.subTest(angle=angle):
                cut = hole_at_face_center(body, index, 4, 5, drill_point='angle', tip_angle=angle)
                tip_height = 2 / math.tan(math.radians(angle / 2))
                self.assertAlmostEqual(body.volume - cut.volume, math.pi * 4 * (5 + tip_height / 3), places=6)
                self.assertTrue(cut.is_valid)
                self.assertEqual(sum(f.geom_type == cad.GeomType.CONE for f in cut.faces()), 1)
                # Full 4 mm diameter just above the shoulder (world Z = 1).
                self.assertFalse(cut.is_inside((1.99, 0, 1.01)))
                self.assertTrue(cut.is_inside((2.01, 0, 1.01)))
                # Halfway down the tip, a diameter of 2 mm.
                half_tip = 1 - tip_height / 2
                self.assertFalse(cut.is_inside((.99, 0, half_tip)))
                self.assertTrue(cut.is_inside((1.01, 0, half_tip)))
                self.assertFalse(cut.is_inside((0, 0, 1 - tip_height + .01)))
                self.assertTrue(cut.is_inside((0, 0, 1 - tip_height - .01)))

    def test_multiple_locations_and_each_head_type_keep_the_tip(self):
        body = cad.Box(16, 10, 12)
        locations = [(-4, 0, 6), (4, 0, 6)]
        for options in ({}, dict(kind='counterbore', head_diameter=6, head_depth=2),
                        dict(kind='countersink', head_diameter=6, head_angle=90)):
            with self.subTest(options=options):
                base = hole_at_face_center(body, _top(body), 4, 5, locations=locations, **options)
                angled = hole_at_face_center(body, _top(body), 4, 5, locations=locations,
                                             drill_point='angle', tip_angle=90, **options)
                self.assertAlmostEqual(base.volume - angled.volume, 2 * math.pi * 4 * 2 / 3, places=6)
                self.assertFalse(angled.is_inside((-4, 0, 0)))
                self.assertFalse(angled.is_inside((4, 0, 0)))
                self.assertTrue(angled.is_inside((0, 0, 0)))

    def test_invalid_values_rejected_and_legacy_flat_unaffected(self):
        body = cad.Box(12, 10, 12)
        index = _top(body)
        base = hole_at_face_center(body, index, 4, 5)
        self.assertAlmostEqual(body.volume - base.volume, math.pi * 4 * 5, places=6)
        for options in ({'through_all': True}, {'target': cad.Plane.XY}, {'designation': 'M6x1'}):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, 'unthreaded Distance'):
                hole_at_face_center(body, index, 4, 5, drill_point='angle', **options)
        for angle in (0., 180., -12., math.inf, math.nan):
            with self.subTest(angle=angle), self.assertRaisesRegex(ValueError, 'Tip angle'):
                hole_at_face_center(body, index, 4, 5, drill_point='angle', tip_angle=angle)

    def test_history_expression_roundtrip_and_recompute(self):
        body = Feature.create('Block', 'primitive', {'type': 'box', 'dimensions': [12, 10, 12]})
        params = {'point_angle': 118.}
        prefix = FeatureGraph([body], params)
        source = prefix.results[body.id]
        face = make_reference(body.id, source, 'face', _top(source), prefix.body_names[body.id], body_frame=True)
        feature = Feature.create('Hole', 'hole', {'face': face, 'diameter': 4, 'depth': 5,
                                                 'drill_point': 'angle', 'tip_angle': 'point_angle'}, body.id)
        graph = FeatureGraph.from_data(FeatureGraph([body, feature], params).to_data())
        self.assertIn(feature.id, graph.results, graph.blocked)
        before = graph.results[feature.id].volume
        graph.set_parameters({'point_angle': 90.})
        self.assertLess(graph.results[feature.id].volume, before)
        accepted_volume = graph.results[feature.id].volume
        with self.assertRaisesRegex(RebuildError, 'Tip angle'):
            graph.set_parameters({'point_angle': 180.})
        self.assertEqual(graph.results[feature.id].volume, accepted_volume)
        plain = replace(feature, parameters={**feature.parameters, 'drill_point': 'flat'})
        legacy = FeatureGraph([body, plain], {'point_angle': 180.})
        self.assertIn(feature.id, legacy.results, legacy.blocked)


if __name__ == '__main__':
    unittest.main()
