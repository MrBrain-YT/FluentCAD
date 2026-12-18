"""Cosmetic Thread traces share the exact drilled cylinder and axial limits."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad

from UI.model.cosmetic_thread import cosmetic_thread_lines
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.solid_details import THREAD_BAND_SCOPE, thread_cylinder, thread_face, thread_span


def cylinder_face(body):
    return next(face for face in body.faces() if face.geom_type == cad.GeomType.CYLINDER)


class CosmeticThreadTest(unittest.TestCase):
    def test_scoped_thread_rejects_partial_face_but_cosmetic_stays_available(self):
        half = cad.Cylinder(5., 12.).split(cad.Plane.YZ, keep=cad.Keep.BOTTOM)
        face = cylinder_face(half)
        with self.assertRaisesRegex(ValueError, 'complete cylindrical band'):
            thread_face(half, face, 2., .3, 1., 6., band_scope=True)
        self.assertTrue(thread_face(half, face, 2., .3, 1., 6., modeled=False).is_same(half))

    def test_native_banded_modeled_thread_persists_with_one_solid_and_helical_faces(self):
        stock = Feature.create('Shaft', 'primitive', {'type': 'cylinder', 'dimensions': [5., 14.]})
        start = FeatureGraph([stock])
        body = start.latest_solid
        index = next(i for i, face in enumerate(body.faces()) if face.geom_type == cad.GeomType.CYLINDER)
        ref = make_reference(stock.id, body, 'face', index, start.body_names[stock.id])
        thread = Feature.create('Band thread', 'thread', {
            'faces': [{'kind': 'face', 'reference': ref}], 'pitch': 1.5, 'depth': .4,
            'offset': 2., 'length': 5., 'modeled': True, THREAD_BAND_SCOPE: 'full_band_v1',
        }, stock.id)
        graph = start.inserting(1, [thread])
        self.assertEqual(len(graph.latest_solid.solids()), 1)
        self.assertLess(graph.latest_solid.volume, body.volume)
        self.assertTrue(any(face.geom_type == cad.GeomType.BSPLINE for face in graph.latest_solid.faces()))
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Band.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 110)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(restored.features[-1].parameters[THREAD_BAND_SCOPE], 'full_band_v1')
        self.assertAlmostEqual(restored.latest_solid.volume, graph.latest_solid.volume, places=6)

    def test_trace_uses_exact_pitch_axial_interval_and_handedness(self):
        body = cad.Cylinder(5., 12.)
        face = cylinder_face(body)
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                axis, start, *_, length = thread_span(face, 2., .3, 1., 6., reverse=reverse)
                natural = thread_cylinder(face)[0].direction
                self.assertAlmostEqual(axis.direction.dot(natural), -1. if reverse else 1.)
                for left in (False, True):
                    lines = cosmetic_thread_lines(face, 2., .3, 1., 6., reverse=reverse, left=left)
                    self.assertEqual(len(lines), 1)
                    points = [cad.Vector(p) for p in lines[0]]
                    self.assertAlmostEqual((points[0] - start).dot(axis.direction), 0., places=6)
                    self.assertAlmostEqual((points[-1] - start).dot(axis.direction), length, places=6)
                    v0, v1, v24 = ((p - start) - axis.direction * (p - start).dot(axis.direction)
                                    for p in (points[0], points[1], points[24]))
                    self.assertGreater((v0.cross(v1)).dot(axis.direction) * (-1 if left else 1), 0.)
                    self.assertLess((v0 - v24).length, 1e-6)
                    self.assertAlmostEqual((points[24] - points[0]).dot(axis.direction), 2., places=6)
                    self.assertAlmostEqual(v0.length, 5.0001, places=6)

    def test_cosmetic_does_not_change_brep_and_stays_on_trimmed_face(self):
        body = cad.Cylinder(5., 12.).split(cad.Plane.YZ, keep=cad.Keep.BOTTOM)
        face = cylinder_face(body)
        self.assertTrue(thread_face(body, face, 2., .3, 1., 6., modeled=False).is_same(body))
        lines = cosmetic_thread_lines(face, 2., .3, 1., 6.)
        self.assertGreaterEqual(len(lines), 3)
        center_x = face.center().X
        self.assertGreater(abs(center_x), 1.)
        for line in lines:
            self.assertTrue(all(x * center_x >= -0.003 for x, _, _ in line))
        self.assertLess(sum(len(line) for line in lines), 60)

    def test_native_modeled_thread_respects_reverse_axial_start(self):
        body = cad.Cylinder(5., 16.)
        face = cylinder_face(body)
        for reverse in (False, True):
            cut = thread_face(body, face, 1.5, .4, 1., 5., reverse=reverse)
            self.assertTrue(cut.is_valid)
            self.assertGreater(body.volume - cut.volume, .5)
            center_z = 4.5 if reverse else -4.5
            new_bounds = [f.bounding_box() for f in cut.faces() if f.geom_type == cad.GeomType.BSPLINE]
            self.assertTrue(new_bounds)
            self.assertTrue(all(b.min.Z - .1 <= center_z <= b.max.Z + .1 for b in new_bounds))

    def test_cosmetic_thread_roundtrip_preserves_no_geometry_and_original_reference(self):
        stock = Feature.create('Shaft', 'primitive', {'type': 'cylinder', 'dimensions': [5., 16.]})
        prefix = FeatureGraph([stock])
        face = cylinder_face(prefix.latest_solid)
        index = next(i for i, item in enumerate(prefix.latest_solid.faces()) if item.is_same(face))
        reference = make_reference(stock.id, prefix.latest_solid, 'face', index, prefix.body_names[stock.id])
        thread = Feature.create('Thread', 'thread', {
            'faces': [{'kind': 'face', 'reference': reference}], 'pitch': 1.5, 'depth': .4, 'length': 5.,
            'thread_reverse_start': True, 'modeled': False}, stock.id)
        graph = FeatureGraph.from_data(prefix.inserting(1, [thread]).to_data())
        self.assertEqual(graph.latest_solid.volume, graph.results[stock.id].volume)
        self.assertTrue(graph.latest_solid.solids()[0].is_same(graph.results[stock.id].solids()[0]))
        self.assertIs(graph.features[-1].parameters['thread_reverse_start'], True)
