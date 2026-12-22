"""Finite line nearest-point path through both radial bounds of an annulus."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import PLANAR_CLOSEST, make_surface_projection, named_surface_projection_curves
from UI.model.sketch_annulus_closest import (AnnulusFrame, PLANAR_ANNULUS_CLOSEST, PLANAR_ANNULUS_CLOSEST_ARCHIVE,
                                             nearest_segment_on_annulus)
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND, SurfaceBody
from test_sketch_independent_surface_projection import source_line, projection, dest_sketch
from test_sketch_rectangle_closest import endpoints


def ring(outer=5., inner=3.):
    return cad.Face(cad.Wire.make_circle(outer), [cad.Wire.make_circle(inner)])


class AnnulusClosestTest(unittest.TestCase):
    def assert_nearest(self, source, edges, face):
        frame = AnnulusFrame.from_face(face)
        for t in np.linspace(0., 1., 51):
            point = source.position_at(float(t))
            expected = frame.mapped(frame.clamp(frame.coordinates(point)))
            self.assertLess(min(edge.distance_to(cad.Vertex(*expected)) for edge in edges), 1.e-7)
            self.assertAlmostEqual(min(edge.distance_to(cad.Vertex(*point)) for edge in edges),
                                   face.distance_to(cad.Vertex(*point)), places=6)
        for edge in edges:
            for t in (.1, .4, .9):
                self.assertLess(face.distance_to(cad.Vertex(*edge.position_at(t))), 1.e-7)

    def test_exact_five_native_pieces_including_inner_circle_arc(self):
        support = ring()
        source = cad.Edge.make_line((-8., 1., -2.), (8., 1., 7.))
        edges = nearest_segment_on_annulus(source, support)
        self.assertEqual([edge.geom_type for edge in edges],
                         [cad.GeomType.CIRCLE, cad.GeomType.LINE, cad.GeomType.CIRCLE, cad.GeomType.LINE, cad.GeomType.CIRCLE])
        self.assertEqual([edge.radius for edge in edges if edge.geom_type == cad.GeomType.CIRCLE], [5., 3., 5.])
        np.testing.assert_allclose(endpoints(edges)[1:5], [(-math.sqrt(24.), 1., 0.), (-math.sqrt(8.), 1., 0.),
                                                            (math.sqrt(8.), 1., 0.), (math.sqrt(24.), 1., 0.)])
        self.assert_nearest(source, edges, support)
        reverse = nearest_segment_on_annulus(source.reversed(), support)
        np.testing.assert_allclose(endpoints(reverse), list(reversed(endpoints(edges))), atol=1.e-7)
        pose = cad.Pos(7., 8., -3.)*cad.Rot(20., -30., 40.)
        moved = nearest_segment_on_annulus(source.moved(pose), support.moved(pose))
        np.testing.assert_allclose(endpoints(moved), endpoints([edge.moved(pose) for edge in edges]), atol=1.e-7)

    def test_tangent_to_hole_and_line_inside_opening(self):
        face = ring()
        tangent = cad.Edge.make_line((-8., 3., 1.), (8., 3., 1.))
        pieces = nearest_segment_on_annulus(tangent, face)
        self.assertEqual(len(pieces), 3)
        self.assertAlmostEqual(pieces[1].length, 8.)
        self.assert_nearest(tangent, pieces, face)
        inside = cad.Edge.make_line((.5, 1., 2.), (2., 1., 2.))
        (arc,) = nearest_segment_on_annulus(inside, face)
        self.assertAlmostEqual(arc.radius, 3.)
        self.assert_nearest(inside, (arc,), face)
        radial = cad.Edge.make_line((.5, 0., 2.), (9., 0., 2.))
        (line,) = nearest_segment_on_annulus(radial, face)
        np.testing.assert_allclose(endpoints((line,)), ((3., 0., 0.), (5., 0., 0.)), atol=1.e-7)

    def test_center_and_nonconcentric_hole_and_stationary_image_fail_closed(self):
        support = ring()
        for start, end in (((-8., 0., 3.), (8., 0., 3.)), ((0., 0., 3.), (6., 0., 3.)),
                           ((0., 0., 1.), (0., 0., 3.))):
            with self.assertRaisesRegex(ValueError, 'no unique nearest point'):
                nearest_segment_on_annulus(cad.Edge.make_line(start, end), support)
        with self.assertRaisesRegex(ValueError, 'to a point'):
            nearest_segment_on_annulus(cad.Edge.make_line((.5, 0., 3.), (2., 0., 3.)), support)
        face = cad.Face(cad.Wire.make_circle(5.), [cad.Wire.make_circle(2.).moved(cad.Pos(1., 0., 0.))])
        with self.assertRaisesRegex(ValueError, 'concentric'):
            nearest_segment_on_annulus(cad.Edge.make_line((-8., 1., 3.), (8., 1., 3.)), face)

    def test_associative_annulus_replay_updates_inner_arc_and_archive(self):
        plane = Feature.create('Support', 'datum_plane', {})
        sketch = Feature.create('Concentric rims', 'planar_sketch', {
            'points': {'c': [0., 0.]},
            'entities': [{'type': 'circle', 'center': 'c', 'radius': 'outer'},
                         {'type': 'circle', 'center': 'c', 'radius': 'inner'}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch], {'outer': '5 mm', 'inner': '3 mm'})
        profiles = graph.results[sketch.id].profiles
        index = next(i for i, face in enumerate(profiles) if len(face.inner_wires()) == 1)
        surface = Feature.create('Ring', PATCH_KIND, {'profile_key': graph.results[sketch.id].profile_keys[index]}, sketch.id)
        graph = graph.inserting(len(graph.features), [surface])
        graph, source_plane, line = source_line(graph, start=(-8., 1.), end=(8., 1.))
        link, geometry = projection(graph, line, surface, closest=True)
        self.assertEqual(link['direction_mode'], PLANAR_ANNULUS_CLOSEST)
        graph, dest = dest_sketch(graph, source_plane, link)
        with TemporaryDirectory() as loc:
            path, wrong = (Path(loc)/n for n in ('ring.fcad', 'older.fcad'))
            save_snapshot(path, None, [], [], feature_graph=graph)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
            with ZipFile(path) as reader, ZipFile(wrong, 'w') as writer:
                for name in reader.namelist():
                    value = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(value)
                        self.assertEqual(manifest['version'], PLANAR_ANNULUS_CLOSEST_ARCHIVE)
                        manifest['version'] = 329
                        value = json.dumps(manifest)
                    writer.writestr(name, value)
            with self.assertRaises(ValueError):
                load_snapshot(wrong)
        loaded.set_parameters({'outer': '5.5 mm', 'inner': '2.5 mm'})
        rebuilt = loaded.results[dest.id].linked_edges
        self.assertEqual([name for name, _ in rebuilt], [name for name,_ in geometry.edges])
        self.assertAlmostEqual(rebuilt[2][1].radius, 2.5)
        self.assertFalse(loaded.link_issues)
        # When the line moves through the ring center, the association is
        # marked lost instead of replacing its five branches with a chord.
        last_valid = [(name, tuple(edge.position_at(.5))) for name, edge in rebuilt]
        point_params = line.parameters
        loaded.edit(line.id, parameters={**point_params, 'points': {'p': [-8., 0.], 'q': [8., 0.]}})
        self.assertIn(link['id'], loaded.link_issues[dest.id])
        recovered = [(name, tuple(edge.position_at(.5))) for name, edge in loaded.results[dest.id].linked_edges]
        self.assertEqual([name for name,_ in recovered], [name for name,_ in last_valid])
        np.testing.assert_allclose([point for _,point in recovered], [point for _,point in last_valid], atol=1.e-9)
        loaded.edit(line.id, parameters=point_params)
        self.assertFalse(loaded.link_issues.get(dest.id))

    def test_relink_to_material_only_preserves_annulus_recipe(self):
        graph, _, line = source_line(FeatureGraph(), start=(3.5, .2), end=(4.5, .2))
        sketch = graph.results[line.id]
        (key, _), = named_surface_projection_curves(sketch)
        args = (line.id, sketch, key, 'surface', SurfaceBody(ring()), 0, None)
        old, _ = make_surface_projection(*args, closest=True)
        self.assertEqual(old['direction_mode'], PLANAR_CLOSEST)
        linked, geometry = make_surface_projection(*args, closest=True, preserve_annulus=True)
        self.assertEqual(linked['direction_mode'], PLANAR_ANNULUS_CLOSEST)
        self.assertEqual(len(geometry.edges), 1)


if __name__ == '__main__':
    unittest.main()
