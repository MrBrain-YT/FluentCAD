"""Finite exact meridian projection, disallowed source geometry, and archive replay."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad

from test_sheet_base_flange import archive_version
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import (closest_projection_on_cone, make_surface_projection,
                                         named_surface_projection_lines)
from UI.model.snapshot import load_snapshot, save_snapshot


def conical_side(body):
    return next(face for face in body.faces() if face.geom_type == cad.GeomType.CONE)


class ConicalLineClosestProjectionTest(unittest.TestCase):
    def assertPoint(self, edge, t, expected):
        self.assertLess((edge.position_at(t) - cad.Vector(expected)).length, 1.e-7)

    def test_exact_generator_reaches_finite_rim(self):
        face = conical_side(cad.Solid.make_cone(4., 2., 6.))
        line = cad.Edge.make_line((6, 0, 3), (6, 0, 10))
        result = closest_projection_on_cone(line, face)
        self.assertEqual(result.geom_type, cad.GeomType.LINE)
        self.assertPoint(result, 0., (3.3, 0., 2.1))
        self.assertPoint(result, 1., (2., 0., 6.))
        self.assertLess(face.distance_to(cad.Vertex(*result.position_at(.5))), 1.e-7)
        for end, reason in (((6, 1, 10), 'radial half-plane'),
                            ((-6, 0, 10), 'radial half-plane'),
                            ((0, 0, 10), 'ambiguous')):
            with self.subTest(end=end), self.assertRaisesRegex(ValueError, reason):
                closest_projection_on_cone(cad.Edge.make_line((6, 0, 3), end), face)
        with self.assertRaisesRegex(ValueError, 'point, not a curve'):
            closest_projection_on_cone(cad.Edge.make_line((6, 0, 10), (6, 0, 12)), face)

    def test_native_link_uses_existing_named_line_and_new_archive_mode(self):
        cone = Feature.create('Frustum', 'primitive', {'type': 'cone', 'dimensions': [4., 2., 6.]})
        base_z = FeatureGraph([cone]).latest_solid.bounding_box().min.Z
        plane = Feature.create('Source plane', 'datum_plane', {'origin': [0, 0, base_z + 3.]})
        source = Feature.create('Radial line', 'planar_sketch', {
            'points': {'a': [6, 0], 'b': [2, 0]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, plane.id)
        graph = FeatureGraph([cone, plane, source])
        face_idx = next(i for i, face in enumerate(graph.latest_solid.faces()) if face.geom_type == cad.GeomType.CONE)
        (curve, _), = named_surface_projection_lines(graph.results[source.id])
        link, _ = make_surface_projection(source.id, graph.results[source.id], curve, cone.id,
                                          graph.latest_solid, face_idx, graph.body_names[cone.id], closest=True)
        self.assertEqual(link['direction_mode'], 'closest_cone')
        dest = Feature.create('Projected line', 'planar_sketch', {'entities': [], 'links': [link]}, plane.id)
        model = graph.inserting(len(graph.features), [dest])
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'closest-conical-line.fcad'
            save_snapshot(path, model.latest_solid, [], [], feature_graph=model)
            self.assertEqual(archive_version(path), 175)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        (key, result), = restored.results[dest.id].linked_edges
        self.assertEqual(key, link['id'] + ':line')
        ends = sorted([tuple(result.position_at(t)) for t in (0., 1.)])
        for actual, expected in zip(ends, [(2.9, 0., base_z + 3.3), (3.3, 0., base_z + 2.1)]):
            self.assertLess((cad.Vector(actual) - cad.Vector(expected)).length, 1.e-7)
