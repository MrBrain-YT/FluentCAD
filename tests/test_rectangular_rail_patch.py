"""Exact native cubic rail and rectangular boundary survive graph replay."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile
import json

import build123d as cad

from test_point_patch_surface import model
from UI.model.feature_graph import Feature, RebuildError, feature_dependencies
from UI.model.rail_patch import RAIL_PATCH_KIND, native_bezier_rail
from UI.model.snapshot import load_snapshot, save_snapshot


def fixture():
    graph, boundary, _ = model()
    heights = [0., 1.2, .8, 0.] + [0.] * 12
    rail = Feature.create('Cubic rail source', 'bezier_surface', {
        'origin': [-5., 0., 0.], 'span': [10., 2.], 'heights': heights,
    })
    authoring = graph.inserting(len(graph.features), [rail])
    patch = Feature.create('Exact interior rail', RAIL_PATCH_KIND,
                           {'rail_source': rail.id, 'rail_side': 'V min'}, boundary.id)
    return authoring, boundary, rail, patch


class RailPatchModelTest(unittest.TestCase):
    def test_follow_selected_curve_interior_and_preserve_all_four_exact_edges(self):
        base, boundary, rail, patch = fixture()
        graph = base.inserting(len(base.features), [patch])
        self.assertEqual(feature_dependencies(patch), {boundary.id, rail.id})
        outline = base.results[boundary.id].face
        self.assertIs(graph.results[boundary.id].face, outline)
        result = graph.results[patch.id].face
        self.assertIsNone(graph.latest_solid)
        self.assertTrue(result.is_valid)
        self.assertGreater(result.area, outline.area)
        self.assertEqual(sorted(round(edge.length, 7) for edge in result.edges()), [8., 8., 10., 10.])
        rail_curve, _ = native_bezier_rail(graph.results[rail.id], 'V min')
        for t in (0., .18, .42, .5, .77, 1.):
            vertex = cad.Vertex(*rail_curve.Value(t).Coord())
            self.assertLessEqual(result.distance_to(vertex), 1.e-7)
        moved = graph.replacing(replace(rail, parameters=rail.parameters | {'heights': [0., -1., -.5, 0.] + [0.] * 12}))
        new_curve, _ = native_bezier_rail(moved.results[rail.id], 'V min')
        self.assertLessEqual(moved.results[patch.id].face.distance_to(cad.Vertex(*new_curve.Value(.5).Coord())), 1.e-7)
        self.assertIn(patch.id, moved.replacing(replace(rail, suppressed=True)).blocked)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'rail.fcad'
            save_snapshot(path, None, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 150)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.feature_step(patch.id).parameters, patch.parameters)

    def test_rail_needs_a_compatible_projection_and_two_rim_endpoints(self):
        graph, _, rail, patch = fixture()
        unaligned = graph.replacing(replace(rail, parameters=rail.parameters | {'origin': [-4., 0., 0.]}))
        with self.assertRaisesRegex(RebuildError, 'span opposite'):
            unaligned.inserting(len(unaligned.features), [patch])
        with self.assertRaisesRegex(RebuildError, 'shaped rail'):
            graph.inserting(len(graph.features), [
                replace(patch, parameters=patch.parameters | {'rail_side': 'V max'}),
            ])
