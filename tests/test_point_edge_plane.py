"""Finite straight edge/plane intersection and associative planar-face references."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.construction_geometry import point_at_edge_and_plane
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference


class PointEdgePlaneTest(unittest.TestCase):
    def test_oblique_crossing_and_endpoint_are_exact(self):
        edge = cad.Edge.make_line((-2., -2., -2.), (6., 6., 6.))
        oblique = cad.Plane((2., 2., 2.), z_dir=(1., 2., 3.))
        self.assertLess((point_at_edge_and_plane(edge, oblique) - cad.Vector(2., 2., 2.)).length, 1e-9)
        endpoint = cad.Plane((6., 0., 0.), z_dir=(1., 0., 0.))
        self.assertLess((point_at_edge_and_plane(edge.reversed(), endpoint) - cad.Vector(6., 6., 6.)).length, 1e-9)

    def test_parallel_contained_extension_and_curved_are_rejected(self):
        edge = cad.Edge.make_line((1., 0., 2.), (5., 0., 2.))
        with self.assertRaisesRegex(ValueError, 'parallel'):
            point_at_edge_and_plane(edge, cad.Plane.XY)
        with self.assertRaisesRegex(ValueError, 'lies in the plane'):
            point_at_edge_and_plane(edge, cad.Plane((0., 0., 2.)))
        for x in (-1., 8.):
            with self.assertRaisesRegex(ValueError, 'outside'):
                point_at_edge_and_plane(edge, cad.Plane((x, 0., 0.), z_dir=(1., 0., 0.)))
        with self.assertRaisesRegex(ValueError, 'straight'):
            point_at_edge_and_plane(cad.Edge.make_circle(1.), cad.Plane.XY)

    def test_body_local_planar_face_reference_tracks_supporting_plane_after_move(self):
        base = Feature.create('Block', 'primitive', {'type': 'box', 'dimensions': [10, 8, 6]})
        support = Feature.create('Face support', 'primitive', {
            'type': 'box', 'dimensions': [2, 2, 2], 'position': [3, 20, 0],
        }, base.id)
        graph = FeatureGraph([base, support])
        shape, names = graph.latest_solid, graph.body_names[support.id]
        edge = next(i for i, item in enumerate(shape.edges())
                    if (item.center() - cad.Vector(0, 4, 3)).length < 1e-7)
        face = next(i for i, item in enumerate(shape.faces())
                    if (item.center() - cad.Vector(2, 20, 0)).length < 1e-7)
        edge_ref = make_reference(support.id, shape, 'edge', edge, names, body_frame=True)
        plane_ref = make_reference(support.id, shape, 'face', face, names, body_frame=True)
        point = Feature.create('Intersection', 'datum_point', {
            'method': 'point_edge_plane', 'references': [edge_ref, {'kind': 'face', 'reference': plane_ref}],
        })
        committed = graph.inserting(2, [point])
        self.assertEqual(tuple(committed.results[point.id]), (2., 4., 3.))
        reopened = FeatureGraph.from_data(committed.to_data())
        moved = reopened.replacing(replace(support, parameters={**support.parameters, 'position': [5, 20, 0]}))
        self.assertEqual(tuple(moved.results[point.id]), (4., 4., 3.))
