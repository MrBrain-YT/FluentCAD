import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.gp import gp_Ax3, gp_Cone, gp_Dir, gp_Pnt

from UI.model.conical_surface_extend import (CONE_EXTEND_KIND, conical_extend_rims, conical_extension_band,
                                            extend_conical_side)
from UI.model.conical_surface_offset import conical_sector, conical_solid_reference
from UI.model.cylindrical_surface_extend import RIM_END, RIM_START
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import CONE_OFFSET_KIND, SurfaceBody


class ConicalExtendTest(unittest.TestCase):
    def test_exact_sector_end_and_start_in_moved_frame_with_either_orientation(self):
        frame = gp_Ax3(gp_Pnt(1., -2., 3.), gp_Dir(1., 2., 3.), gp_Dir(2., -1., 0.))
        angle = .37
        sine, cosine = math.sin(angle), math.cos(angle)
        cone = gp_Cone(frame, angle, 4.)
        raw = cad.Face(BRepBuilderAPI_MakeFace(cone, .25, 1.75, -1., 4.).Face())
        axis = cad.Vector(frame.Direction().Coord())
        for face in (raw, -raw):
            source = SurfaceBody(face)
            before = conical_extend_rims(source)
            for rim, fixed, sign in ((RIM_START, RIM_END, -1.), (RIM_END, RIM_START, 1.)):
                result = extend_conical_side(source, rim, 2.)
                after = conical_extend_rims(result)
                self.assertLess((after[fixed].arc_center - before[fixed].arc_center).length, 1.e-7)
                stations = after[rim].arc_center - before[rim].arc_center
                self.assertLess((stations - axis * (sign * 2. * cosine)).length, 1.e-7)
                self.assertAlmostEqual(after[rim].radius, before[rim].radius + sign * 2. * sine)
                preview = conical_extension_band(source, result, rim)
                self.assertAlmostEqual(preview.area, result.face.area - raw.area, places=6)
                probe = conical_sector(raw)[-1][1]
                self.assertGreater(result.face.normal_at(probe).dot(face.normal_at(probe)), 1. - 1.e-8)
            with self.assertRaisesRegex(ValueError, 'apex'):
                extend_conical_side(source, RIM_START, 20.)

    def test_full_frustum_graph_archive_rebuild_leaves_original_solid(self):
        stock = Feature.create('Frustum', 'primitive', {'type': 'cone', 'dimensions': [4., 2., 6.]})
        graph = FeatureGraph([stock])
        index, = [i for i, face in enumerate(graph.latest_solid.faces()) if face.geom_type == cad.GeomType.CONE]
        identity, ref = conical_solid_reference(graph, index)
        side = Feature.create('Surface', CONE_OFFSET_KIND, {'face': ref, 'distance': 0.}, identity)
        extend = Feature.create('Extend', CONE_EXTEND_KIND, {'rim': RIM_END, 'distance': .5}, side.id)
        built = graph.inserting(1, (side, extend))
        self.assertIs(built.latest_solid, built.results[stock.id])
        self.assertEqual({row[1] for row in built.surface_body_steps()}, {side.id, extend.id})
        self.assertGreater(built.results[extend.id].face.area, built.results[side.id].face.area)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'conical-extension.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 203)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertAlmostEqual(restored.results[extend.id].face.area, built.results[extend.id].face.area, places=7)
