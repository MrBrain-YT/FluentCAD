"""Unique intersections, conditioning, and saved datum-plane dependencies."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.construction_geometry import point_through_three_planes
from UI.model.feature_graph import Feature, FeatureGraph


class PointThroughThreePlanesTest(unittest.TestCase):
    def test_oblique_point_in_large_translated_coordinate_frame(self):
        at = cad.Vector(1.e10, -3.e10, 6.e10)
        normals = ((1, 2, 3), (2, -5, 1), (1, 1, -4))
        planes = [cad.Plane(at, z_dir=normal) for normal in normals]
        shifted = [cad.Plane(plane.from_local_coords((5, -9, 0)), z_dir=plane.z_dir) for plane in planes]
        point = point_through_three_planes(*shifted)
        self.assertLess((point - at).length, 3.e-5)
        for plane in shifted:
            self.assertAlmostEqual((point - plane.origin).dot(plane.z_dir), 0., delta=3.e-5)

    def test_coincident_parallel_inconsistent_rank_deficient_and_ill_conditioned_rejected(self):
        x = cad.Plane.YZ
        y = cad.Plane.XZ
        for third in (x, cad.Plane((2, 0, 0), z_dir=(1, 0, 0)), cad.Plane((2, 3, 4), z_dir=(1, 1, 0)),
                      cad.Plane((2, 3, 4), z_dir=(1, 1, 1e-11))):
            with self.subTest(third=third):
                with self.assertRaisesRegex(ValueError, 'stable intersection'):
                    point_through_three_planes(x, y, third)

    def test_reference_planes_rebuild_and_suppression(self):
        specs = [((7, 0, 0), (1, 0, 0)), ((0, 3, 0), (0, 1, 0)), ((0, 0, -6), (0, 0, 1))]
        planes = [Feature.create(f'Reference {i}', 'datum_plane', {'origin': list(origin), 'normal': list(normal)})
                  for i, (origin, normal) in enumerate(specs)]
        datum = Feature.create('Intersection point', 'datum_point', {'method': 'point_three_planes',
                               'references': [{'kind': 'plane', 'feature_id': plane.id} for plane in planes]})
        graph = FeatureGraph([*planes, datum])
        self.assertEqual(tuple(graph.results[datum.id]), (7., 3., -6.))
        saved = FeatureGraph.from_data(graph.to_data())
        moved = saved.replacing(replace(planes[0], parameters={**planes[0].parameters, 'origin': [10, 0, 0]}))
        self.assertEqual(tuple(moved.results[datum.id]), (10., 3., -6.))
        self.assertEqual([item.id for item in moved.deletion_order(planes[1].id)], [planes[1].id, datum.id])
        blocked = moved.replacing(replace(planes[1], suppressed=True))
        self.assertIn(datum.id, blocked.blocked)
