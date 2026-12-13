"""Drill tool coverage, per-body provenance and exact no-op detection."""
import math
import unittest

import build123d as cad

from UI.model.surface_operations import _build_holes


class HoleScopeGeometryTest(unittest.TestCase):
    def setUp(self):
        self.body = cad.Part([cad.Box(16, 16, 4).translate((0, 0, z)) for z in (4, -4, -12)])
        self.solids = list(self.body.solids())
        self.plane = cad.Plane(origin=(0, 0, 100))

    def test_scoped_all_reaches_distant_stock_in_only_one_direction(self):
        result = _build_holes(self.body, self.plane, 4., 1., through_all=True, scoped_indices=(0, 2))
        self.assertEqual(result.touched, (0, 2))
        self.assertEqual(result.source_indices, (0, 1, 2))
        changed = list(result.shape.solids())
        self.assertTrue(changed[1].wrapped.IsSame(self.solids[1].wrapped))
        self.assertAlmostEqual(self.body.volume - result.shape.volume, 32 * math.pi, places=6)
        with self.assertRaisesRegex(ValueError, 'does not remove material'):
            _build_holes(self.body, self.plane, 4., 1., through_all=True, flip=True, scoped_indices=(0, 2))

    def test_bounded_plane_and_exact_body_touch(self):
        plane = cad.Plane(origin=(0, 0, 8))
        points = [(-4, 0, 8), (4, 0, 8)]
        target = cad.Plane(origin=(0, 0, -4))
        result = _build_holes(self.body, plane, 2., 1., locations=points, target=target,
                              kind='counterbore', head_diameter=4., head_depth=3., scoped_indices=(0, 1, 2))
        self.assertEqual(result.touched, (0, 1))
        self.assertTrue(result.shape.solids()[2].wrapped.IsSame(self.solids[2].wrapped))
        self.assertAlmostEqual(self.body.volume - result.shape.volume, 18 * math.pi, places=7)
        with self.assertRaisesRegex(ValueError, 'placement plane'):
            _build_holes(self.body, plane, 2., 2., locations=[(0, 0, 7)], scoped_indices=(0, 1))

    def test_angled_tool_cuts_native_cylinders_and_tip(self):
        plane = cad.Plane(origin=(0, 0, -2))
        result = _build_holes(self.body, plane, 2., 2., drill_point='angle', tip_angle=90.,
                              scoped_indices=(0, 1))
        self.assertEqual(result.touched, (1,))
        self.assertAlmostEqual(self.body.volume - result.shape.volume, 7 / 3 * math.pi, places=7)
        self.assertEqual(sum(f.geom_type == cad.GeomType.CONE for f in result.shape.faces()), 1)

    def test_graph_scope_uses_associative_datum_and_never_touches_unreviewed_body(self):
        from dataclasses import replace
        from UI.model.feature_graph import Feature, FeatureGraph, RebuildError, feature_dependencies
        from UI.model.legacy_conversion import encode_body

        stock = Feature.create('Stock', 'frozen_body', {'brep': encode_body(self.body)})
        limit = Feature.create('Top plane', 'datum_plane', {'origin': [0., 0., 8.]})
        prefix = FeatureGraph([stock, limit])
        names = prefix.body_names[stock.id]
        hole = Feature.create('Hole', 'hole', {'diameter': 4., 'depth': 1., 'through_all': True,
            'hole_placement': {'kind': 'plane', 'feature_id': limit.id},
            'hole_body_scope': [names[0], names[2]]}, stock.id)
        self.assertEqual(feature_dependencies(hole), {stock.id, limit.id})
        graph = prefix.inserting(2, [hole])
        self.assertEqual(graph.reviewed_touched[hole.id], (names[0], names[2]))
        self.assertEqual(graph.body_names[hole.id], names)
        self.assertAlmostEqual(prefix.latest_solid.volume - graph.latest_solid.volume, 32 * math.pi, places=6)
        untouched = graph.latest_solid.solids()[1]
        self.assertTrue(untouched.wrapped.IsSame(graph.results[stock.id].solids()[1].wrapped))
        self.assertIn(hole.id, graph.replacing(replace(limit, suppressed=True)).blocked)
        invalid = replace(hole, parameters={**hole.parameters, 'hole_body_scope': [names[0], 'missing']})
        with self.assertRaisesRegex(RebuildError, 'missing or ambiguous'):
            graph.replacing(invalid)
        with self.assertRaisesRegex(RebuildError, 'no longer cuts all'):
            graph.replacing(replace(limit, parameters={'origin': [0., 0., 0.]}))
        reopened = FeatureGraph.from_data(graph.to_data())
        self.assertEqual(reopened.body_names[hole.id], names)
        self.assertEqual(reopened.reviewed_touched[hole.id], (names[0], names[2]))
