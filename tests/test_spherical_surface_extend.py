"""One-sided analytic spherical extension and archive replay."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepPrimAPI import BRepPrimAPI_MakeSphere
from OCP.gp import gp_Ax3, gp_Dir, gp_Pnt, gp_Sphere

from UI.model.extract_solid_face import solid_face_extraction_reference
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.spherical_surface_extend import (SIDES, extend_spherical_surface, spherical_extend_edges,
                                                spherical_extension_band)
from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND, SPHERE_EXTEND_KIND, SurfaceBody
from test_sheet_base_flange import archive_version


class SphericalExtendTest(unittest.TestCase):
    def test_four_edges_in_moved_frame_keep_opposite_edge_and_match_exact_band(self):
        frame = gp_Ax3(gp_Pnt(1., -2., 3.), gp_Dir(1., 2., 3.), gp_Dir(2., -1., 0.))
        sphere = gp_Sphere(frame, 8.)
        raw = cad.Face(BRepBuilderAPI_MakeFace(sphere, .08, 1.1, -.4, .8).Face())
        probe = cad.Vector(BRepAdaptor_Surface(raw.wrapped, True).Value(.6, .2).Coord())
        for original in (raw, -raw):
            source = SurfaceBody(original)
            before = spherical_extend_edges(source)
            for i, side in enumerate(SIDES):
                with self.subTest(side=side, orientation=original.wrapped.Orientation()):
                    result = extend_spherical_surface(source, side, 1.5)
                    fixed = SIDES[i ^ 1]
                    opposite = spherical_extend_edges(result)[fixed]
                    for t in (0., .3, 1.):
                        self.assertLess(opposite.distance_to(cad.Vertex(*before[fixed].position_at(t))), 1.e-7)
                    adaptor = BRepAdaptor_Surface(result.face.wrapped, True)
                    self.assertAlmostEqual(adaptor.Sphere().Radius(), 8.)
                    if i < 2:
                        self.assertAlmostEqual(adaptor.LastUParameter() - adaptor.FirstUParameter(),
                                               1.02 + 1.5 / (8. * math.cos(.2)))
                    else:
                        self.assertAlmostEqual(adaptor.LastVParameter() - adaptor.FirstVParameter(), 1.2 + 1.5 / 8.)
                    self.assertGreater(result.face.normal_at(probe).dot(original.normal_at(probe)), 1. - 1.e-8)
                    band = spherical_extension_band(source, result, side)
                    self.assertAlmostEqual(band.area, result.face.area - raw.area, places=6)
                    self.assertEqual(source.face, original)
            for side in ('u_min', 'v_max'):
                with self.assertRaisesRegex(ValueError, 'seam or reach'):
                    extend_spherical_surface(source, side, 100.)
        with self.assertRaisesRegex(ValueError, 'four open'):
            spherical_extend_edges(SurfaceBody(cad.Sphere(8.).faces()[0]))

    def test_extracted_partial_sphere_archive_preserves_stock_and_replays_edited_distance(self):
        stock_shape = cad.Solid(BRepPrimAPI_MakeSphere(8., -.4, .8, 1.1).Solid())
        stock = Feature.create('Stock', 'frozen_body', {'brep': encode_body(stock_shape)})
        graph = FeatureGraph([stock])
        index, = [i for i, face in enumerate(graph.latest_solid.faces()) if face.geom_type == cad.GeomType.SPHERE]
        extracted = Feature.create('Extract', EXTRACT_SOLID_FACE_KIND,
                                   {'face': solid_face_extraction_reference(graph, index)}, stock.id)
        extended = Feature.create('Extend', SPHERE_EXTEND_KIND, {'rim': 'v_max', 'distance': .6}, extracted.id)
        draft = graph.inserting(1, (extracted, extended))
        self.assertIs(draft.latest_solid, graph.latest_solid)
        with TemporaryDirectory() as loc:
            path = Path(loc, 'spherical-extend.fcad')
            save_snapshot(path, draft.latest_solid, [], [], feature_graph=draft)
            self.assertEqual(archive_version(path), 210)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), draft.to_data())
        self.assertAlmostEqual(reopened.results[extended.id].face.area, draft.results[extended.id].face.area)
        edited = Feature(extended.id, extended.name, extended.kind, {'rim': 'v_max', 'distance': 1.2},
                         extracted.id, extended.suppressed)
        changed = reopened.replacing(edited)
        self.assertGreater(changed.results[extended.id].face.area, reopened.results[extended.id].face.area)
