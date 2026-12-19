"""Exact closed Stitch using independent convex planar polygon surfaces."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad

from test_closed_surface_stitch import model
from test_planar_patch_surface import _brep
from test_sheet_base_flange import archive_version
from UI.model.closed_surface_stitch import CLOSED_STITCH_KIND
from UI.model.convex_surface_stitch import (CONVEX_PLANAR_STITCH, convex_planar_boundary,
                                            stitch_convex_planar_solid)
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import SurfaceBody


def face(points):
    return SurfaceBody(cad.Face(cad.Wire.make_polygon(points, close=True)))


def tetrahedron():
    a, b, c, d = (0, 0, 0), (4, 0, 0), (0, 3, 0), (0, 0, 2)
    return [face([a, b, c]), face([a, b, d]), face([a, c, d]), face([b, c, d])]


class ConvexPlanarStitchTest(unittest.TestCase):
    def test_tetrahedron_is_sewn_not_replaced_with_box(self):
        inputs = tetrahedron()
        before = [_brep(surface.face) for surface in inputs]
        solid = stitch_convex_planar_solid(inputs)
        self.assertTrue(solid.is_valid)
        self.assertTrue(solid.shells()[0].wrapped.Closed())
        self.assertEqual((len(solid.vertices()), len(solid.edges()), len(solid.faces())), (4, 6, 4))
        self.assertAlmostEqual(solid.volume, 4.)
        self.assertEqual([_brep(surface.face) for surface in inputs], before)

    def test_open_gapped_duplicated_and_nonconvex_boundaries_are_rejected(self):
        a, b, c, d = tetrahedron()
        with self.assertRaisesRegex(ValueError, '4 to 12'):
            stitch_convex_planar_solid([a, b, c])
        moved = SurfaceBody(d.face.moved(cad.Pos(0., 0., .001)))
        for surfaces in ([a, b, c, moved], [a, b, c, a]):
            with self.assertRaisesRegex(ValueError, 'coincident'):
                stitch_convex_planar_solid(surfaces)
        concave = face([(0, 0, 0), (4, 0, 0), (4, 3, 0), (2, 1, 0), (0, 3, 0)])
        with self.assertRaisesRegex(ValueError, 'strictly convex'):
            convex_planar_boundary(concave)

    def test_graph_keeps_stock_and_sources_and_reopens_v141(self):
        graph, steps = model(stock=True)
        old_stock, = graph.latest_solid.solids()
        feature = Feature.create('Convex shell', CLOSED_STITCH_KIND, {
            'base_id': graph.latest_solid_id, 'surface_ids': [item.id for item in steps[1:6]],
            'mode': CONVEX_PLANAR_STITCH,
        }, steps[0].id)
        result = graph.inserting(len(graph.features), [feature])
        self.assertEqual(feature_dependencies(feature), {graph.latest_solid_id, *(item.id for item in steps[:6])})
        stock, assembled = result.latest_solid.solids()
        self.assertTrue(stock.is_same(old_stock))
        self.assertAlmostEqual(assembled.volume, 60.)
        for source in steps:
            self.assertIn(source.id, result.results)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'convex-stitch.fcad'
            save_snapshot(path, result.latest_solid, [], [], feature_graph=result)
            self.assertEqual(archive_version(path), 141)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertAlmostEqual(restored.latest_solid.solids()[-1].volume, 60.)
