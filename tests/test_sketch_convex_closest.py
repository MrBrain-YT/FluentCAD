"""Finite line nearest-point paths on convex non-rectangular trimmed faces."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_convex_closest import PLANAR_CONVEX_CLOSEST, PolygonFrame, nearest_segment_on_convex_polygon
from UI.model.project_to_surface import PLANAR_CLOSEST, make_surface_projection, named_surface_projection_curves
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND
from test_sketch_independent_surface_projection import source_line, projection, dest_sketch
from test_sketch_rectangle_closest import endpoints


PENTAGON = ((-4., -2.), (2., -3.), (5., 0.), (3., 4.), (-3., 4.))


def polygon(points=PENTAGON):
    return cad.Face(cad.Wire.make_polygon([(*point, 0.) for point in points], close=True))


class ConvexPolygonClosestTest(unittest.TestCase):
    def assert_nearest(self, source, result, face):
        for t in (0., .04, .11, .26, .38, .5, .61, .83, .95, 1.):
            p = cad.Vertex(*source.position_at(t))
            self.assertAlmostEqual(min(edge.distance_to(p) for edge in result), face.distance_to(p), places=6)
        for edge in result:
            self.assertEqual(edge.geom_type, cad.GeomType.LINE)
            for t in (0., .2, .5, .8, 1.):
                self.assertLess(face.distance_to(cad.Vertex(*edge.position_at(t))), 1.e-7)

    def test_exact_voronoi_transitions_across_multiple_active_edges(self):
        support = polygon()
        source = cad.Edge.make_line((-9., -5., 3.), (9., 6., 3.))
        pieces = nearest_segment_on_convex_polygon(source, support)
        self.assertEqual(len(pieces), 3)
        frame = PolygonFrame.from_face(support)
        for t in frame.events(frame.coordinates(source.position_at(0.)), frame.coordinates(source.position_at(1.))):
            point = frame.point(frame.nearest(frame.coordinates(source.position_at(t))))
            self.assertLess(min(edge.distance_to(cad.Vertex(*point)) for edge in pieces), 1.e-7)
        self.assert_nearest(source, pieces, support)
        reverse = nearest_segment_on_convex_polygon(source.reversed(), support)
        np.testing.assert_allclose(endpoints(reverse), list(reversed(endpoints(pieces))), atol=1e-7)

    def test_convex_triangles_and_reversed_native_boundary_under_rigid_transform(self):
        support = polygon(((0., -3.), (4., 3.), (-3., 3.)))
        source = cad.Edge.make_line((-8., -1., 3.), (8., 4., 9.))
        pieces = nearest_segment_on_convex_polygon(source, support)
        self.assert_nearest(source, pieces, support)
        rigid = cad.Pos(-8., 7., 13.) * cad.Rot(23., -42., 15.)
        moved = nearest_segment_on_convex_polygon(source.moved(rigid), support.moved(rigid))
        self.assert_nearest(source.moved(rigid), moved, support.moved(rigid))
        np.testing.assert_allclose(endpoints(moved), endpoints([edge.moved(rigid) for edge in pieces]), atol=1.e-7)

    def test_nonconvex_boundary_and_stationary_vertex_have_no_silent_fallback(self):
        edge = cad.Edge.make_line((-9., 1., 3.), (9., 1., 3.))
        concave = polygon(((-3., -3.), (3., -3.), (3., 3.), (0., 0.), (-3., 3.)))
        with self.assertRaisesRegex(ValueError, 'strictly convex'):
            nearest_segment_on_convex_polygon(edge, concave)
        tangent = cad.Edge.make_line((8., -.8, 0.), (9., -.5, 0.))
        with self.assertRaisesRegex(ValueError, 'to a point'):
            nearest_segment_on_convex_polygon(tangent, polygon())

    def test_archive_version_and_parameter_change_keep_reviewed_polygon_mode(self):
        support_plane = Feature.create('Support', 'datum_plane', {})
        names = [f'p{i}' for i in range(len(PENTAGON))]
        boundary = Feature.create('Polygon', 'planar_sketch', {
            'points': {name: list(p) for name, p in zip(names, PENTAGON, strict=True)},
            'entities': [{'type': 'line', 'points': [*names, names[0]]}],
        }, support_plane.id)
        graph = FeatureGraph([support_plane, boundary])
        surface = Feature.create('Patch', PATCH_KIND, {'profile_key': graph.results[boundary.id].profile_keys[0]}, boundary.id)
        graph = graph.inserting(len(graph.features), [surface])
        graph, plane, line = source_line(graph, start=(-9., -5.), end=(9., 6.))
        link, geometry = projection(graph, line, surface, closest=True)
        self.assertEqual(link['direction_mode'], PLANAR_CONVEX_CLOSEST)
        graph, dest = dest_sketch(graph, plane, link)
        with TemporaryDirectory() as loc:
            path = Path(loc, 'polygon.fcad')
            save_snapshot(path, None, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 325)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
        loaded.edit(support_plane.id, parameters={'origin': [0., 0., -2.]})
        rebuilt = loaded.results[dest.id].linked_edges
        self.assertEqual([name for name, _ in rebuilt], [name for name, _ in geometry.edges])
        for _, piece in rebuilt:
            self.assertAlmostEqual(piece.position_at(.3).Z, -2.)
        self.assertFalse(loaded.link_issues)

    def test_relink_to_inside_segment_preserves_original_polygon_recipe(self):
        from UI.model.surface_body import SurfaceBody
        graph, _, line = source_line(FeatureGraph(), start=(-1., 0.), end=(1., 0.))
        sketch = graph.results[line.id]
        (key, _), = named_surface_projection_curves(sketch)
        args = (line.id, sketch, key, 'surface', SurfaceBody(polygon()), 0, None)
        old, _ = make_surface_projection(*args, closest=True)
        self.assertEqual(old['direction_mode'], PLANAR_CLOSEST)
        linked, geometry = make_surface_projection(*args, closest=True, preserve_convex=True)
        self.assertEqual(linked['direction_mode'], PLANAR_CONVEX_CLOSEST)
        self.assertEqual(len(geometry.edges), 1)
