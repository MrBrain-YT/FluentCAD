"""Exact circular Closest Point projection and persistent sketch references."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad

from test_sheet_base_flange import archive_version
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import (closest_projection_of_circle, make_surface_projection,
                                         named_surface_projection_curves)
from UI.model.snapshot import load_snapshot, save_snapshot


class CircularClosestProjectionTest(unittest.TestCase):
    def test_preserve_arc_span_and_reject_noncoaxial_cylinder(self):
        body = cad.Solid.make_cylinder(5, 6)
        face = next(item for item in body.faces() if item.geom_type == cad.GeomType.CYLINDER)
        arc = cad.Edge.make_three_point_arc((4, 0, 3), (0, 4, 3), (-4, 0, 3))
        projected = closest_projection_of_circle(arc, face)
        self.assertFalse(projected.is_closed)
        self.assertAlmostEqual(projected.length, math.pi * 5.)
        self.assertLess((projected.position_at(.5) - cad.Vector(0, 5, 3)).length, 1.e-7)
        with self.assertRaisesRegex(ValueError, 'coaxial'):
            closest_projection_of_circle(arc.moved(cad.Pos(1, 0, 0)), face)

    def test_frustum_arc_uses_nearest_generator_point_and_clamps_to_rim(self):
        body = cad.Solid.make_cone(4., 2., 6.)
        face = next(item for item in body.faces() if item.geom_type == cad.GeomType.CONE)
        arc = cad.Edge.make_three_point_arc((6, 0, 3), (0, 6, 3), (-6, 0, 3))
        projected = closest_projection_of_circle(arc, face)
        self.assertEqual(projected.geom_type, cad.GeomType.CIRCLE)
        self.assertFalse(projected.is_closed)
        self.assertAlmostEqual(projected.length, math.pi * 3.3)
        self.assertLess((projected.position_at(.5) - cad.Vector(0, 3.3, 2.1)).length, 1.e-7)
        self.assertAlmostEqual(projected.distance_to(cad.Vertex(0., 6., 3.)),
                               face.distance_to(cad.Vertex(0., 6., 3.)), places=6)
        clipped = closest_projection_of_circle(arc.moved(cad.Pos(0, 0, 7)), face)
        self.assertAlmostEqual(clipped.length, math.pi * 2.)
        self.assertAlmostEqual(clipped.position_at(.5).Z, 6.)
        with self.assertRaisesRegex(ValueError, 'coaxial'):
            closest_projection_of_circle(arc.moved(cad.Pos(1, 0, 0)), face)
        sector = cad.Solid.make_cone(4., 2., 6., angle=180.)
        cut_side = next(item for item in sector.faces() if item.geom_type == cad.GeomType.CONE)
        with self.assertRaisesRegex(ValueError, 'complete conical side'):
            closest_projection_of_circle(arc, cut_side)

    def test_frustum_ring_reopens_and_rebuilds_after_radius_change(self):
        cone = Feature.create('Frustum', 'primitive', {'type': 'cone', 'dimensions': [4., 2., 6.]})
        base_z = FeatureGraph([cone]).latest_solid.bounding_box().min.Z
        datum = Feature.create('Foot plane', 'datum_plane', {'origin': [0, 0, base_z + 3.]})
        circle = Feature.create('Source ring', 'planar_sketch', {
            'points': {'C': [0, 0]},
            'entities': [{'type': 'circle', 'center': 'C', 'radius': 'radius'}],
        }, datum.id)
        graph = FeatureGraph([cone, datum, circle], {'radius': 6.})
        (curve, _), = named_surface_projection_curves(graph.results[circle.id])
        face_idx = next(i for i, face in enumerate(graph.latest_solid.faces()) if face.geom_type == cad.GeomType.CONE)
        link, _ = make_surface_projection(circle.id, graph.results[circle.id], curve, cone.id,
                                          graph.latest_solid, face_idx, graph.body_names[cone.id], closest=True)
        self.assertEqual(link['direction_mode'], 'closest_circle_cone')
        dest = Feature.create('Projected ring', 'planar_sketch', {'entities': [], 'links': [link]}, datum.id)
        model = graph.inserting(len(graph.features), [dest])
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'closest-conical-circle.fcad'
            save_snapshot(path, model.latest_solid, [], [], feature_graph=model)
            self.assertEqual(archive_version(path), 174)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        restored.set_parameters({'radius': 4.})
        ring = restored.results[dest.id].linked_edges[0][1]
        self.assertTrue(ring.is_closed)
        self.assertAlmostEqual(ring.position_at(0.).Z, base_z + 2.7)
        self.assertAlmostEqual(ring.length, math.tau * 3.1)

    def test_sphere_ring_reopens_and_rebuilds_as_source_radius_changes(self):
        ball = Feature.create('Sphere', 'primitive', {'type': 'sphere', 'dimensions': [5.]})
        datum = Feature.create('Foot plane', 'datum_plane', {'origin': [0, 0, 8]})
        circle = Feature.create('Source ring', 'planar_sketch', {
            'points': {'C': [0, 0]},
            'entities': [{'type': 'circle', 'center': 'C', 'radius': 'radius'}],
        }, datum.id)
        graph = FeatureGraph([ball, datum, circle], {'radius': 6.})
        (curve, _), = named_surface_projection_curves(graph.results[circle.id])
        face_idx = next(i for i, face in enumerate(graph.latest_solid.faces()) if face.geom_type == cad.GeomType.SPHERE)
        link, _ = make_surface_projection(circle.id, graph.results[circle.id], curve, ball.id,
                                          graph.latest_solid, face_idx, graph.body_names[ball.id], closest=True)
        self.assertEqual(link['direction_mode'], 'closest_circle_sphere')
        dest = Feature.create('Projected ring', 'planar_sketch', {'entities': [], 'links': [link]}, datum.id)
        model = graph.inserting(len(graph.features), [dest])
        ring = model.results[dest.id].linked_edges[0][1]
        self.assertTrue(ring.is_closed)
        self.assertAlmostEqual(ring.length, math.tau * 3.)
        self.assertAlmostEqual(ring.position_at(0).Z, 4.)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'closest-circle.fcad'
            save_snapshot(path, model.latest_solid, [], [], feature_graph=model)
            self.assertEqual(archive_version(path), 143)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        restored.set_parameters({'radius': 8.})
        rebuilt = restored.results[dest.id].linked_edges[0][1]
        self.assertAlmostEqual(rebuilt.position_at(0.).Z, 5. / math.sqrt(2.))
        self.assertAlmostEqual(rebuilt.length, math.tau * 5. / math.sqrt(2.))
