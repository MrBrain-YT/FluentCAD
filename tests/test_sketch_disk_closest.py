"""Directed native circle/line closest paths on a finite circular disk."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_disk_closest import PLANAR_DISK_CLOSEST, nearest_segment_on_disk
from UI.model.project_to_surface import PLANAR_CLOSEST, make_surface_projection, named_surface_projection_curves
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND
from test_sketch_independent_surface_projection import source_line, projection, dest_sketch
from test_sketch_rectangle_closest import endpoints


def disk(radius=5.):
    return cad.Face(cad.Wire.make_circle(radius))


class CircularDiskClosestTest(unittest.TestCase):
    def assert_nearest(self, source, result, face):
        for t in (0., .04, .11, .26, .38, .5, .61, .83, .95, 1.):
            p = cad.Vertex(*source.position_at(t))
            self.assertAlmostEqual(min(edge.distance_to(p) for edge in result), face.distance_to(p), places=6)
        for edge in result:
            self.assertTrue(edge.is_valid)
            for t in (0., .2, .5, .8, 1.):
                self.assertLess(face.distance_to(cad.Vertex(*edge.position_at(t))), 1.e-7)

    def test_exact_arc_chord_arc_path_and_reversed_direction(self):
        support = disk()
        source = cad.Edge.make_line((-9., 2., 3.), (9., 2., 3.))
        edges = nearest_segment_on_disk(source, support)
        self.assertEqual([edge.geom_type for edge in edges], [cad.GeomType.CIRCLE, cad.GeomType.LINE, cad.GeomType.CIRCLE])
        self.assertAlmostEqual(edges[1].length, 2. * math.sqrt(21.))
        np.testing.assert_allclose(endpoints(edges)[1:3], [(-math.sqrt(21.), 2., 0.), (math.sqrt(21.), 2., 0.)])
        self.assert_nearest(source, edges, support)
        reverse = nearest_segment_on_disk(source.reversed(), support)
        np.testing.assert_allclose(endpoints(reverse), list(reversed(endpoints(edges))), atol=1e-7)
        self.assert_nearest(source.reversed(), reverse, support)

    def test_exterior_tangent_and_radial_stationary_intervals(self):
        support = disk()
        for y in (5., 7., -7.):
            with self.subTest(y=y):
                source = cad.Edge.make_line((-9., y, 3.), (9., y, 3.))
                (arc,) = nearest_segment_on_disk(source, support)
                self.assertEqual(arc.geom_type, cad.GeomType.CIRCLE)
                self.assertAlmostEqual(arc.radius, 5.)
                self.assert_nearest(source, (arc,), support)
        source = cad.Edge.make_line((-9., 0., 3.), (9., 0., 3.))
        (line,) = nearest_segment_on_disk(source, support)
        self.assertAlmostEqual(line.length, 10.)
        self.assert_nearest(source, (line,), support)
        with self.assertRaisesRegex(ValueError, 'to a point'):
            nearest_segment_on_disk(cad.Edge.make_line((6., 0., 3.), (9., 0., 6.)), support)

    def test_transformed_and_oblique_input_preserves_finite_segment_image(self):
        face = disk()
        line = cad.Edge.make_line((-9., 2., -4.), (9., 2., 9.))
        original = nearest_segment_on_disk(line, face)
        transform = cad.Pos(11., 19., -3.) * cad.Rot(20., -47., 29.)
        moved = nearest_segment_on_disk(line.moved(transform), face.moved(transform))
        self.assert_nearest(line.moved(transform), moved, face.moved(transform))
        np.testing.assert_allclose(endpoints(moved), endpoints([edge.moved(transform) for edge in original]), atol=1.e-7)

    def test_archive_replay_keeps_native_arc_and_line_types_and_version(self):
        support_plane = Feature.create('Support', 'datum_plane', {})
        ring = Feature.create('Disk boundary', 'planar_sketch', {
            'points': {'c': [0., 0.]}, 'entities': [{'type': 'circle', 'center': 'c', 'radius': 'r'}],
        }, support_plane.id)
        graph = FeatureGraph([support_plane, ring], {'r': 5.})
        surface = Feature.create('Disk', PATCH_KIND, {'profile_key': graph.results[ring.id].profile_keys[0]}, ring.id)
        graph = graph.inserting(len(graph.features), [surface])
        graph, plane, line = source_line(graph, start=(-9., 2.), end=(9., 2.))
        link, geometry = projection(graph, line, surface, closest=True)
        self.assertEqual(link['direction_mode'], PLANAR_DISK_CLOSEST)
        graph, result = dest_sketch(graph, plane, link)
        with TemporaryDirectory() as loc:
            path = Path(loc, 'disk.fcad')
            save_snapshot(path, None, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 324)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
        loaded.set_parameters({'r': 6.})
        rebuilt = loaded.results[result.id].linked_edges
        self.assertEqual([name for name, _ in rebuilt], [name for name, _ in geometry.edges])
        self.assertAlmostEqual(rebuilt[1][1].length, 2. * math.sqrt(32.))
        self.assertEqual(rebuilt[0][1].geom_type, cad.GeomType.CIRCLE)
        self.assertFalse(loaded.link_issues)

    def test_saved_disk_recipe_can_be_reselected_without_a_boundary_crossing(self):
        plane = Feature.create('Plane', 'datum_plane', {'origin': [0., 0., 3.]})
        line = Feature.create('Line', 'planar_sketch', {
            'points': {'a': [-2., 0.], 'b': [2., 0.]}, 'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, plane.id)
        graph = FeatureGraph([plane, line])
        from UI.model.surface_body import SurfaceBody
        (key, _), = named_surface_projection_curves(graph.results[line.id])
        target = SurfaceBody(disk())
        args = (line.id, graph.results[line.id], key, 'disk', target, 0, None)
        old, _ = make_surface_projection(*args, closest=True)
        self.assertEqual(old['direction_mode'], PLANAR_CLOSEST)
        fresh, geometry = make_surface_projection(*args, closest=True, preserve_disk=True)
        self.assertEqual(fresh['direction_mode'], PLANAR_DISK_CLOSEST)
        self.assertEqual(len(geometry.edges), 1)
