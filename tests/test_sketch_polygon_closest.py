"""Unique bounded nearest-point paths on nonconvex and perforated planar faces."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import PLANAR_CLOSEST, make_surface_projection, named_surface_projection_curves
from UI.model.sketch_polygon_closest import (PLANAR_POLYGON_CLOSEST, PLANAR_POLYGON_CLOSEST_ARCHIVE,
                                             PolygonRegion, _real_roots, nearest_segment_on_polygon_region)
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND, SurfaceBody
from test_sketch_independent_surface_projection import source_line, projection, dest_sketch
from test_sketch_rectangle_closest import endpoints


L_SHAPE = ((0., 0.), (8., 0.), (8., 2.), (2., 2.), (2., 8.), (0., 8.))
OUTER = ((0., 0.), (12., 0.), (12., 10.), (0., 10.))
HOLE = ((4., 3.), (8., 3.), (8., 7.), (4., 7.))


def wire(points):
    return cad.Wire.make_polygon([(*point, 0.) for point in points], close=True)


def polygon(points=L_SHAPE, holes=()):
    return cad.Face(wire(points), [wire(loop) for loop in holes])


class PolygonRegionClosestTest(unittest.TestCase):
    def assert_nearest(self, source, pieces, face):
        frame = PolygonRegion.from_face(face)
        for t in np.linspace(0., 1., 51):
            point = source.position_at(float(t))
            expected = frame.point(frame.nearest(frame.coordinates(point)))
            self.assertLess(min(edge.distance_to(cad.Vertex(*expected)) for edge in pieces), 1.e-7)
            self.assertAlmostEqual(min(edge.distance_to(cad.Vertex(*point)) for edge in pieces),
                                   face.distance_to(cad.Vertex(*point)), places=6)
        for edge in pieces:
            self.assertEqual(edge.geom_type, cad.GeomType.LINE)
            for t in (.1, .3, .7, .9):
                self.assertLess(face.distance_to(cad.Vertex(*edge.position_at(t))), 1.e-7)

    def test_concave_exterior_and_entering_material_are_exact_and_directed(self):
        face = polygon()
        source = cad.Edge.make_line((-2., -3., 4.), (6., 1., 7.))
        pieces = nearest_segment_on_polygon_region(source, face)
        self.assertEqual(len(pieces), 2)
        np.testing.assert_allclose(endpoints(pieces), ((0., 0., 0.), (4., 0., 0.), (6., 1., 0.)), atol=1.e-7)
        self.assert_nearest(source, pieces, face)
        reverse = nearest_segment_on_polygon_region(source.reversed(), face)
        np.testing.assert_allclose(endpoints(reverse), list(reversed(endpoints(pieces))), atol=1.e-7)
        pose = cad.Pos(8., -3., 14.) * cad.Rot(20., -30., 40.)
        shifted = nearest_segment_on_polygon_region(source.moved(pose), face.moved(pose))
        np.testing.assert_allclose(endpoints(shifted), endpoints([e.moved(pose) for e in pieces]), atol=1.e-7)

    def test_polygon_holes_participate_in_the_material_not_just_outer_boundary(self):
        face = polygon(OUTER, (HOLE,))
        source = cad.Edge.make_line((-4., 1.5, 1.), (14., 1.5, 2.))
        pieces = nearest_segment_on_polygon_region(source, face)
        np.testing.assert_allclose(endpoints(pieces), ((0., 1.5, 0.), (12., 1.5, 0.)), atol=1.e-7)
        self.assert_nearest(source, pieces, face)
        # Within the opening, stay uniquely closest to its lower wall.
        opening = cad.Edge.make_line((4.8, 3.2, 1.), (7.2, 3.2, 1.))
        projected = nearest_segment_on_polygon_region(opening, face)
        np.testing.assert_allclose(endpoints(projected), ((4.8, 3., 0.), (7.2, 3., 0.)), atol=1.e-7)
        self.assert_nearest(opening, projected, face)
        # Traversing the opening across two opposite sides would jump across
        # its medial axis. No chord through missing material can be fabricated.
        across = cad.Edge.make_line((2., 5., 1.), (10., 5., 1.))
        with self.assertRaisesRegex(ValueError, 'more than one nearest point'):
            nearest_segment_on_polygon_region(across, face)

    def test_discontinuous_changes_and_persistent_ties_refuse_to_pick_a_branch(self):
        face = polygon()
        for start, end in (((1., 5., 1.), (5., 1., 1.)),
                           ((3., 3., 1.), (6., 6., 1.)),
                           ((3., 4., 1.), (6., 4., 1.))):
            with self.subTest(start=start, end=end), self.assertRaisesRegex(ValueError, 'more than one nearest point'):
                nearest_segment_on_polygon_region(cad.Edge.make_line(start, end), face)
        stationary = cad.Edge.make_line((-3., -2., 1.), (-1., -1., 1.))
        with self.assertRaisesRegex(ValueError, 'to a point'):
            nearest_segment_on_polygon_region(stationary, face)

    def test_root_solver_keeps_tangency_and_near_linear_events(self):
        self.assertEqual(_real_roots(.25, -1., 1.), (.5,))
        roots = _real_roots(.16, -1., 1.)
        np.testing.assert_allclose(sorted(roots), [.2, .8], atol=1.e-13)
        self.assertEqual(_real_roots(-.5, 1., 1.e-20), (.5,))
        self.assertEqual(_real_roots(1., 0., 1.), ())

    def test_archive_replay_keeps_polygon_mode_and_updates_exact_support(self):
        plane = Feature.create('Support', 'datum_plane', {})
        names = [f'p{i}' for i in range(len(L_SHAPE))]
        boundary = Feature.create('L-shaped contour', 'planar_sketch', {
            'points': {name: list(p) for name, p in zip(names, L_SHAPE, strict=True)},
            'entities': [{'type': 'line', 'points': [*names, names[0]]}],
        }, plane.id)
        graph = FeatureGraph([plane, boundary])
        surface = Feature.create('Patch', PATCH_KIND, {'profile_key': graph.results[boundary.id].profile_keys[0]}, boundary.id)
        graph = graph.inserting(len(graph.features), [surface])
        graph, source_plane, line = source_line(graph, start=(-2., -3.), end=(6., 1.))
        link, geometry = projection(graph, line, surface, closest=True)
        self.assertEqual(link['direction_mode'], PLANAR_POLYGON_CLOSEST)
        graph, dest = dest_sketch(graph, source_plane, link)
        with TemporaryDirectory() as loc:
            path, wrong = (Path(loc)/n for n in ('polygon.fcad', 'old.fcad'))
            save_snapshot(path, None, [], [], feature_graph=graph)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
            with ZipFile(path) as reader, ZipFile(wrong, 'w') as writer:
                for name in reader.namelist():
                    value = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(value)
                        self.assertEqual(manifest['version'], PLANAR_POLYGON_CLOSEST_ARCHIVE)
                        manifest['version'] = 325
                        value = json.dumps(manifest)
                    writer.writestr(name, value)
            with self.assertRaises(ValueError):
                load_snapshot(wrong)
        loaded.edit(plane.id, parameters={'origin': [0., 0., -2.]})
        rebuilt = loaded.results[dest.id].linked_edges
        self.assertEqual([name for name, _ in rebuilt], [name for name, _ in geometry.edges])
        for _, piece in rebuilt:
            self.assertAlmostEqual(piece.position_at(.3).Z, -2.)
        self.assertFalse(loaded.link_issues)
        # An edited line across the notch has a different medial-axis
        # branch, so preserve the last valid association for repair.
        last_valid = [(name, tuple(edge.position_at(.5))) for name, edge in rebuilt]
        loaded.edit(line.id, parameters={**line.parameters, 'points': {'p': [1., 5.], 'q': [5., 1.]}})
        self.assertIn(link['id'], loaded.link_issues[dest.id])
        recovered = [(name, tuple(edge.position_at(.5))) for name, edge in loaded.results[dest.id].linked_edges]
        self.assertEqual([name for name,_ in recovered], [name for name,_ in last_valid])
        np.testing.assert_allclose([point for _,point in recovered], [point for _,point in last_valid], atol=1.e-9)
        loaded.edit(line.id, parameters=line.parameters)
        self.assertFalse(loaded.link_issues.get(dest.id))

    def test_relink_never_silently_switches_recipe_even_inside_original_face(self):
        graph, _, line = source_line(FeatureGraph(), start=(.5, .5), end=(1.5, .5))
        sketch = graph.results[line.id]
        (key, _), = named_surface_projection_curves(sketch)
        args = (line.id, sketch, key, 'surface', SurfaceBody(polygon()), 0, None)
        old, _ = make_surface_projection(*args, closest=True)
        self.assertEqual(old['direction_mode'], PLANAR_CLOSEST)
        linked, geometry = make_surface_projection(*args, closest=True, preserve_polygon=True)
        self.assertEqual(linked['direction_mode'], PLANAR_POLYGON_CLOSEST)
        self.assertEqual(len(geometry.edges), 1)

    def test_curved_boundaries_and_excessive_polygon_size_are_rejected(self):
        circle = cad.Face(cad.Wire.make_circle(3.))
        source = cad.Edge.make_line((-4., 1., 1.), (4., 1., 1.))
        with self.assertRaisesRegex(ValueError, 'straight-edged'):
            nearest_segment_on_polygon_region(source, circle)
        points = [(10*np.cos(t), 10*np.sin(t)) for t in np.linspace(0., 2*np.pi, 33, endpoint=False)]
        with self.assertRaisesRegex(ValueError, '32 boundary edges'):
            nearest_segment_on_polygon_region(source, polygon(points))


if __name__ == '__main__':
    unittest.main()
