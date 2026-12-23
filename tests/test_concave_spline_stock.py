"""Repeated sketch trims on native re-entrant stock, not its convex hull."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT

from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import SurfaceBody
from UI.model.trim_polynomial_spline_concave import (
    CONCAVE_SPLINE_TRIM_KIND, can_trim_concave_stock, native_simple_trim_source, trim_polynomial_with_concave,
)
from test_concave_polynomial_spline_trim import SHAPE
from test_concave_spline_trim_dialog import fixture, profile_feature
from test_multi_polynomial_spline_trim import rectangle
from test_polygonal_spline_range import boxed_surface
from test_restore_projected_spline_trim import restore
from test_trim_polynomial_spline_dialog import profile_reference
from test_trim_polynomial_spline_polygon import integrated_area, polygon, state


class ConcaveSplineStockTest(unittest.TestCase):
    def test_knot_subdivision_recovers_the_same_six_native_sides(self):
        source = SurfaceBody(boxed_surface(True))
        first = trim_polynomial_with_concave(source, (polygon(SHAPE),), 'keep')
        self.assertTrue(can_trim_concave_stock(first))
        self.assertGreater(len(first.face.edges()), 6)
        _chart, stock = native_simple_trim_source(first)
        self.assertTrue(stock.concave)
        self.assertEqual(len(stock.vertices), 6)
        tool = rectangle(2.25, 2.4, 3.7, 4.7)
        inner = trim_polynomial_with_concave(first, (tool,), 'keep')
        cut = trim_polynomial_with_concave(first, (tool,), 'remove')
        self.assertEqual(len(inner.face.inner_wires()), 0)
        self.assertEqual(len(cut.face.inner_wires()), 1)
        self.assertEqual(len(first.face.outer_wire().edges()), len(cut.face.outer_wire().edges()))
        self.assertEqual(state(cut.face, 3./9., 3.5/8.), TopAbs_OUT)
        self.assertEqual(state(cut.face, 5.6/9., 5.2/8.), TopAbs_OUT)
        self.assertEqual(state(cut.face, 5.6/9., 2.4/8.), TopAbs_IN)
        self.assertAlmostEqual(integrated_area(inner.face)+integrated_area(cut.face),
                               integrated_area(first.face), places=6)

    def test_vertices_inside_two_arms_do_not_prove_edge_through_notch(self):
        source = SurfaceBody(boxed_surface(True))
        first = trim_polynomial_with_concave(source, (polygon(SHAPE),), 'keep')
        false_inside = polygon(((2.7, 2.3), (6.25, 2.4), (3.95, 5.85)))
        outside = rectangle(4.8, 3.8, 6.4, 5.5)
        on_wall = rectangle(4.6, 2.25, 5.6, 3.2)
        for tool in (false_inside, outside, on_wall):
            with self.subTest(center=tuple(tool.center())), self.assertRaisesRegex(ValueError, 'crosses or touches'):
                trim_polynomial_with_concave(first, (tool,), 'keep')

    def test_repeated_partial_cuts_keep_old_pcurves_on_rotated_concave_stock(self):
        move = cad.Location((18., 9., -5.), (49., -21., 18.))
        source = SurfaceBody(-boxed_surface(True).moved(move))
        first = trim_polynomial_with_concave(source, (polygon(SHAPE).moved(move),), 'keep')
        a = rectangle(2.4, 3.1, 3.8, 5.8).moved(move)
        b = rectangle(4.9, 2., 6.2, 2.9).moved(move)
        cut = trim_polynomial_with_concave(first, (a,), 'remove')
        self.assertTrue(can_trim_concave_stock(cut, preserve_holes=True))
        self.assertFalse(can_trim_concave_stock(cut))
        second = trim_polynomial_with_concave(cut, (b,), 'remove', preserve_holes=True)
        self.assertTrue(second.face.is_valid)
        self.assertEqual(second.face.wrapped.Orientation(), source.face.wrapped.Orientation())
        self.assertEqual(len(second.face.inner_wires()), 2)
        self.assertEqual(len(second.face.outer_wire().edges()), len(first.face.outer_wire().edges()))
        old, = cut.face.inner_wires()
        matches = [wire for wire in second.face.inner_wires() if (wire.center()-old.center()).length < 1.e-8]
        self.assertEqual(len(matches), 1)
        self.assertAlmostEqual(matches[0].length, old.length, places=8)
        with self.assertRaisesRegex(ValueError, 'too close'):
            trim_polynomial_with_concave(cut, (a,), 'remove', preserve_holes=True)


class ConcaveSplineStockGraphTest(unittest.TestCase):
    def test_restore_returns_immediate_concave_parent_not_grandparent_after_nested_keep(self):
        graph, surface, outline, _unused = fixture()
        plane = graph.features[1]
        second_sketch = profile_feature('Nested rectangle', ((2.5, 2.4), (3.8, 2.4), (3.8, 5.3), (2.5, 5.3)), plane)
        graph = graph.inserting(len(graph.features), [second_sketch])
        a = Feature.create('L-shaped stock', CONCAVE_SPLINE_TRIM_KIND, {
            'profiles': [profile_reference(graph, outline)], 'operation': 'keep',
        }, surface.id)
        b = Feature.create('Keep rectangle inside its arm', CONCAVE_SPLINE_TRIM_KIND, {
            'profiles': [profile_reference(graph, second_sketch)], 'operation': 'keep',
        }, a.id)
        step = restore(a, b)
        built = graph.inserting(len(graph.features), [a, b, step])
        self.assertEqual(feature_dependencies(step), {a.id, b.id})
        self.assertEqual(len(built.results[a.id].face.edges()), len(built.results[step.id].face.edges()))
        original_area = integrated_area(built.results[surface.id].face)
        concave_area = integrated_area(built.results[a.id].face)
        self.assertLess(concave_area, original_area)
        self.assertAlmostEqual(integrated_area(built.results[step.id].face), concave_area, places=7)
        self.assertEqual(state(built.results[step.id].face, 5.5/9., 5.5/8.), TopAbs_OUT)

        with TemporaryDirectory() as directory:
            path = Path(directory) / 'nested-concave-keep-and-restore.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            *_, reopened = load_snapshot(path, include_feature_graph=True)
        self.assertEqual(reopened.features[-1], step)
        self.assertAlmostEqual(integrated_area(reopened.results[step.id].face), concave_area, places=7)
        self.assertIn(step.id, reopened.with_suppression([outline.id], True).blocked)
        spoofed = replace(step, parameters={**step.parameters, 'ancestor_surface_id': surface.id})
        with self.assertRaisesRegex(ValueError, 'immediate finite trim source'):
            reopened.replacing(spoofed)
