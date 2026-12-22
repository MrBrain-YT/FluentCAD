"""Finite exact line-to-rectangle Closest Point including its boundary pieces."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np

from UI.model.feature_graph import FeatureGraph
from UI.model.project_to_surface import PLANAR_CLOSEST, make_surface_projection, named_surface_projection_curves
from UI.model.sketch_rectangle_closest import PLANAR_RECTANGLE_CLOSEST, nearest_segment_on_rectangle
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_independent_surface_projection import rectangle_panel, source_line, projection, dest_sketch


def endpoints(pieces):
    return [tuple(pieces[0].position_at(0.)), *(tuple(piece.position_at(1.)) for piece in pieces)]


class RectangleClosestTest(unittest.TestCase):
    def assert_nearest(self, source, pieces, face):
        for t in (0., .03, .15, .29, .41, .5, .61, .8, .95, 1.):
            p = cad.Vertex(*source.position_at(t))
            self.assertAlmostEqual(min(piece.distance_to(p) for piece in pieces), face.distance_to(p), places=6)
        for piece in pieces:
            self.assertEqual(piece.geom_type, cad.GeomType.LINE)
            for t in (0., .25, .6, 1.):
                self.assertLess(face.distance_to(cad.Vertex(*piece.position_at(t))), 1.e-7)

    def test_exact_three_piece_path_clamps_both_axes_and_preserves_input_direction(self):
        face = cad.Face.make_rect(10., 8.)
        edge = cad.Edge.make_line((-9., -2., 3.), (7., 7., 3.))
        pieces = nearest_segment_on_rectangle(edge, face)
        np.testing.assert_allclose(endpoints(pieces), [(-5., -2., 0.), (-5., .25, 0.),
                                                       (5./3., 4., 0.), (5., 4., 0.)])
        self.assert_nearest(edge, pieces, face)
        reverse = nearest_segment_on_rectangle(edge.reversed(), face)
        np.testing.assert_allclose(endpoints(reverse), list(reversed(endpoints(pieces))))
        self.assert_nearest(edge.reversed(), reverse, face)

    def test_stationary_intervals_do_not_create_zero_length_edges(self):
        face = cad.Face.make_rect(10., 8.)
        edge = cad.Edge.make_line((-9., 7., 4.), (9., 7., 4.))
        (single,) = nearest_segment_on_rectangle(edge, face)
        np.testing.assert_allclose(endpoints((single,)), [(-5., 4., 0.), (5., 4., 0.)])
        self.assert_nearest(edge, (single,), face)
        with self.assertRaisesRegex(ValueError, 'to a point'):
            nearest_segment_on_rectangle(cad.Edge.make_line((7., 7., 4.), (9., 9., 4.)), face)
        with self.assertRaisesRegex(ValueError, 'rectangular'):
            nearest_segment_on_rectangle(edge, cad.Face(cad.Wire.make_circle(3.)))

    def test_rigid_transform_and_oblique_input_preserve_full_finite_locus(self):
        face = cad.Face.make_rect(10., 8.)
        edge = cad.Edge.make_line((-9., -2., 3.), (7., 7., 9.))
        original = nearest_segment_on_rectangle(edge, face)
        transform = cad.Pos(11., -7., 3.) * cad.Rot(20., -47., 29.)
        moved_edge, moved_face = edge.moved(transform), face.moved(transform)
        moved = nearest_segment_on_rectangle(moved_edge, moved_face)
        self.assertEqual(len(moved), len(original))
        self.assert_nearest(moved_edge, moved, moved_face)
        expected = [piece.moved(transform) for piece in original]
        np.testing.assert_allclose(endpoints(moved), endpoints(expected), atol=1e-7)

    def test_archived_rectangle_recipe_replays_and_keeps_stable_branch_ids(self):
        graph, support_plane, panel = rectangle_panel(FeatureGraph(), 'Clamp rectangle')
        graph, plane, line = source_line(graph, start=(-9., -2.), end=(7., 7.))
        link, geometry = projection(graph, line, panel, closest=True)
        self.assertEqual(link['direction_mode'], PLANAR_RECTANGLE_CLOSEST)
        self.assertEqual(len(geometry.edges), 3)
        graph, dest = dest_sketch(graph, plane, link)
        with TemporaryDirectory() as loc:
            path = Path(loc, 'closest.fcad')
            save_snapshot(path, None, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 323)
                downgraded = Path(loc, 'downgraded.fcad')
                with ZipFile(downgraded, 'w') as lower:
                    for name in archive.namelist():
                        data = json.dumps({**manifest, 'version': 321}) if name == 'manifest.json' else archive.read(name)
                        lower.writestr(name, data)
            with self.assertRaises(ValueError):
                load_snapshot(downgraded, include_feature_graph=True)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
        loaded.edit(support_plane.id, parameters={**support_plane.parameters, 'origin': [0., 0., -1.]})
        rebuilt = loaded.results[dest.id].linked_edges
        self.assertEqual([name for name, _ in rebuilt], [name for name, _ in geometry.edges])
        for _, piece in rebuilt:
            self.assertAlmostEqual(piece.position_at(.4).Z, -1.)
        params = dict(line.parameters, points={'p': [-2., -2.], 'q': [2., 2.]})
        loaded.edit(line.id, parameters=params)
        self.assertIn(link['id'], loaded.link_issues[dest.id])
        self.assertEqual(len(loaded.results[dest.id].linked_edges), 3)
        loaded.edit(line.id, parameters=line.parameters)
        self.assertFalse(loaded.link_issues.get(dest.id))

    def test_relink_can_keep_rectangle_mode_when_replacement_is_already_inside(self):
        graph, _, panel = rectangle_panel(FeatureGraph(), 'Rectangle')
        graph, _, line = source_line(graph, start=(-2., -2.), end=(2., 2.))
        old, _ = projection(graph, line, panel, closest=True)
        self.assertEqual(old['direction_mode'], PLANAR_CLOSEST)
        sketch = graph.results[line.id]
        (key, _), = named_surface_projection_curves(sketch)
        link, geometry = make_surface_projection(line.id, sketch, key, panel.id, graph.results[panel.id], 0,
                                                  None, closest=True, preserve_rectangle=True)
        self.assertEqual(link['direction_mode'], PLANAR_RECTANGLE_CLOSEST)
        self.assertEqual(len(geometry.edges), 1)
