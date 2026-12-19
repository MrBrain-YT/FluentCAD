from pathlib import Path
from tempfile import TemporaryDirectory
import json
import math
from zipfile import ZipFile
import unittest

import build123d as cad

from UI.model.conical_surface_offset import conical_offset, conical_sector, conical_solid_reference
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import CONE_OFFSET_KIND


class RewrittenConicalSurfaceTest(unittest.TestCase):
    def test_native_cone_offset_keeps_trim_angle_and_increases_radii(self):
        stock = cad.Cone(4., 2., 6.)
        side = next(face for face in stock.faces() if face.geom_type == cad.GeomType.CONE)
        cone, trims, radii, _, closed, _ = conical_sector(side)
        moved = conical_offset(side, .25)
        _, new_trims, new_radii, _, full, _ = conical_sector(moved)
        self.assertTrue(closed and full)
        self.assertAlmostEqual(trims[1] - trims[0], new_trims[1] - new_trims[0])
        for before, actual in zip(sorted(radii), sorted(new_radii), strict=True):
            self.assertAlmostEqual(before + .25 * math.cos(cone.SemiAngle()), actual)
        self.assertTrue(moved.is_valid)

    def test_persistent_solid_face_and_surface_offsets_do_not_change_the_body(self):
        base = Feature.create('Frustum', 'primitive', {'type': 'cone', 'dimensions': [4., 2., 6.]})
        initial = FeatureGraph([base])
        face_id, = [i for i, face in enumerate(initial.latest_solid.faces()) if face.geom_type == cad.GeomType.CONE]
        source_id, reference = conical_solid_reference(initial, face_id)
        first = Feature.create('Outside', CONE_OFFSET_KIND, {'face': reference, 'distance': .35}, source_id)
        second = Feature.create('Back', CONE_OFFSET_KIND, {'distance': -.35}, first.id)
        graph = initial.inserting(1, (first, second))
        self.assertIs(graph.latest_solid, graph.results[base.id])
        self.assertEqual({row[1] for row in graph.surface_body_steps()}, {first.id, second.id})
        source_face = graph.latest_solid.faces()[face_id]
        returned_face = graph.results[second.id].face
        self.assertAlmostEqual(returned_face.area, source_face.area, places=7)
        for before, after in zip(sorted(conical_sector(source_face)[2]), sorted(conical_sector(returned_face)[2]), strict=True):
            self.assertAlmostEqual(before, after, places=7)
        with self.assertRaisesRegex(ValueError, 'collapse a rim'):
            conical_offset(source_face, -10.)
        with TemporaryDirectory() as directory:
            target = Path(directory) / 'frustum.fcad'
            save_snapshot(target, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(target) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 161)
            loaded = load_snapshot(target, include_feature_graph=True)[-1]
            self.assertAlmostEqual(loaded.results[second.id].face.area, source_face.area, places=7)
