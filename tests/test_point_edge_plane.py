"""Finite edge/plane intersection and associative planar-face references."""
import json
import math
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.construction_geometry import POINT_CONIC_PLANE, point_at_edge_and_plane
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot, save_snapshot


class PointEdgePlaneTest(unittest.TestCase):
    def test_oblique_crossing_and_endpoint_are_exact(self):
        edge = cad.Edge.make_line((-2., -2., -2.), (6., 6., 6.))
        oblique = cad.Plane((2., 2., 2.), z_dir=(1., 2., 3.))
        self.assertLess((point_at_edge_and_plane(edge, oblique) - cad.Vector(2., 2., 2.)).length, 1e-9)
        endpoint = cad.Plane((6., 0., 0.), z_dir=(1., 0., 0.))
        self.assertLess((point_at_edge_and_plane(edge.reversed(), endpoint) - cad.Vector(6., 6., 6.)).length, 1e-9)

    def test_parallel_contained_and_extension_are_rejected(self):
        edge = cad.Edge.make_line((1., 0., 2.), (5., 0., 2.))
        with self.assertRaisesRegex(ValueError, 'parallel'):
            point_at_edge_and_plane(edge, cad.Plane.XY)
        with self.assertRaisesRegex(ValueError, 'lies in the plane'):
            point_at_edge_and_plane(edge, cad.Plane((0., 0., 2.)))
        for x in (-1., 8.):
            with self.assertRaisesRegex(ValueError, 'outside'):
                point_at_edge_and_plane(edge, cad.Plane((x, 0., 0.), z_dir=(1., 0., 0.)))
        with self.assertRaisesRegex(ValueError, 'lies in the plane'):
            point_at_edge_and_plane(cad.Edge.make_circle(1.), cad.Plane.XY)

    def test_trimmed_circle_ignores_the_other_supporting_circle_intersection(self):
        arc = cad.Edge.make_circle(4., cad.Plane((3., -2., 7.)), start_angle=300., end_angle=420.)
        plane = cad.Plane((0., 0., 0.), z_dir=(0., 1., 0.))
        expected = cad.Vector(3. + math.sqrt(12.), 0., 7.)
        for edge in (arc, arc.reversed()):
            self.assertLess((point_at_edge_and_plane(edge, plane) - expected).length, 1e-8)

    def test_ellipse_tangent_at_periodic_seam_is_unique_and_secant_is_not(self):
        ellipse = cad.Edge.make_ellipse(5., 3., cad.Plane((2., 3., 7.)))
        tangent = cad.Plane((7., 0., 0.), z_dir=(1., 0., 0.))
        self.assertLess((point_at_edge_and_plane(ellipse, tangent) - cad.Vector(7., 3., 7.)).length, 1e-8)
        secant = cad.Plane((2., 0., 0.), z_dir=(1., 0., 0.))
        with self.assertRaisesRegex(ValueError, 'two points'):
            point_at_edge_and_plane(ellipse, secant)
        miss = cad.Plane((8., 0., 0.), z_dir=(1., 0., 0.))
        with self.assertRaisesRegex(ValueError, 'does not intersect'):
            point_at_edge_and_plane(ellipse, miss)
        trimmed = cad.Edge.make_ellipse(5., 3., cad.Plane((2., 3., 7.)), start_angle=15., end_angle=65.)
        for cut in (tangent, secant):
            with self.assertRaisesRegex(ValueError, 'does not intersect'):
                point_at_edge_and_plane(trimmed, cut)

    def test_circular_rim_datum_survives_archive_and_rebuilds_with_moved_plane(self):
        cylinder = Feature.create('Cylinder', 'primitive', {'type': 'cylinder', 'dimensions': [3., 8.]})
        support = Feature.create('Tangent plane', 'datum_plane', {
            'origin': [3., 0., 0.], 'normal': [1., 0., 0.], 'x_dir': [0., 1., 0.],
        })
        graph = FeatureGraph([cylinder, support])
        shape = graph.latest_solid
        index = max((i for i, edge in enumerate(shape.edges()) if edge.geom_type == cad.GeomType.CIRCLE),
                    key=lambda i: shape.edges()[i].arc_center.Z)
        point = Feature.create('Intersection', 'datum_point', {
            'method': POINT_CONIC_PLANE,
            'references': [make_reference(cylinder.id, shape, 'edge', index,
                                          graph.body_names[cylinder.id], body_frame=True),
                           {'kind': 'plane', 'feature_id': support.id}],
        })
        graph = graph.inserting(2, [point])
        self.assertAlmostEqual(graph.results[point.id].X, 3.)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'conic-point.fcad'
            save_snapshot(path, shape, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 177)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        moved_support = replace(support, parameters={**support.parameters, 'origin': [-3., 0., 0.]})
        moved = reopened.replacing(moved_support)
        self.assertAlmostEqual(moved.results[point.id].X, -3.)
        self.assertAlmostEqual(moved.results[point.id].Y, 0.)
        self.assertAlmostEqual(moved.results[point.id].Z, graph.results[point.id].Z)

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
