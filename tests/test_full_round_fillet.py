"""Full round is a semicylindrical B-rep, never a pair of finite-radius fillets."""
from pathlib import Path
import math
import sys
import unittest

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.full_round_fillet import full_round_fillet, full_round_references
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.geometry_references import make_reference


class FullRoundFilletTest(unittest.TestCase):
    def assert_exact_round(self, original, result, axis):
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.solids()), 1)
        self.assertAlmostEqual(result.volume, (8 * 2 + math.pi * 4 ** 2 / 2) * 10)
        rounded, = [face for face in result.faces() if face.geom_type == cad.GeomType.CYLINDER]
        surface = BRepAdaptor_Surface(rounded.wrapped)
        self.assertAlmostEqual(surface.Cylinder().Radius(), 4)
        self.assertAlmostEqual(surface.LastUParameter() - surface.FirstUParameter(), math.pi)
        self.assertAlmostEqual(rounded.area, math.pi * 4 * 10)
        self.assertFalse(any(face.geom_type == cad.GeomType.PLANE and face.normal_at().dot(axis) > .999
                             for face in result.faces()))
        self.assertAlmostEqual(max(v.dot(axis) for v in map(cad.Vector, result.vertices())) + 4,
                               max(v.dot(axis) for v in map(cad.Vector, original.vertices())))

    def test_exact_semicylinder_for_two_side_orders_and_rigid_transforms(self):
        box = cad.Box(10, 8, 6)
        for transform in (lambda s: s, lambda s: s.rotate(cad.Axis((2, 1, -3), (2, 3, 5)), 37.)
                           .translate((-10, 7, 45))):
            body = transform(box)
            for indices in [(5, 2, 3), (5, 3, 2)]:
                with self.subTest(center=body.center(), indices=indices):
                    self.assert_exact_round(body, full_round_fillet(body, indices), body.faces()[5].normal_at())

    def test_unsupported_geometry_has_specific_errors(self):
        box = cad.Box(10, 8, 6)
        for solid, indices in [(cad.Cylinder(4, 6), (0, 1, 2)),
                               (cad.Part([box, box.translate((20, 0, 0))]), (5, 2, 3)),
                               (box, (5, 2, 1))]:
            with self.assertRaisesRegex(ValueError, 'rectangular box'):
                full_round_fillet(solid, indices)
        with self.assertRaisesRegex(ValueError, 'greater than half'):
            full_round_fillet(cad.Box(10, 8, 3), (5, 2, 3))

    def test_history_round_trip_rebuild_and_rejected_references_are_atomic(self):
        stock = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [10, 8, 6]})
        graph = FeatureGraph([stock])
        body = graph.results[stock.id]
        refs = full_round_references((5, 2, 3), lambda i: make_reference(
            stock.id, body, 'face', i, graph.body_names[stock.id]))
        fillet = Feature.create('Full Round', 'fillet', {'full_round': refs}, stock.id)
        graph = FeatureGraph.from_data(FeatureGraph([stock, fillet]).to_data())
        before = graph.to_data()
        self.assert_exact_round(body, graph.results[fillet.id], cad.Vector(0, 0, 1))
        with self.assertRaises(RebuildError):
            graph.edit(fillet.id, parameters={'full_round': {**refs, 'side_two': refs['side_one']}})
        self.assertEqual(graph.to_data(), before)
