"""Complementary spline regions share the native seam and one graph dependency."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT

from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.split_projected_spline import (
    SPLIT_PROJECTED_SPLINE_ARCHIVE, SPLIT_PROJECTED_SPLINE_INNER, SPLIT_PROJECTED_SPLINE_KIND,
    projected_split_inside, projected_split_reference, split_projected_spline,
)
from UI.model.surface_body import SurfaceBody
from test_concave_polynomial_spline_trim import SHAPE
from test_concave_stock_conic_cutouts import stock
from test_multi_polynomial_spline_trim import rectangle
from test_polygonal_spline_offset_holes import offset_holes
from test_polygonal_spline_range import boxed_surface
from test_sheet_base_flange import archive_version
from test_trim_polynomial_spline_conic import profile
from test_trim_polynomial_spline_conic_dialog import fixture
from test_trim_polynomial_spline_dialog import profile_reference
from test_trim_polynomial_spline_polygon import integrated_area, polygon, state


def graph_split(graph, source, sketch):
    outside = Feature.create('Split outside', SPLIT_PROJECTED_SPLINE_KIND,
                             {'profiles': [profile_reference(graph, sketch)]}, source.id)
    inside = Feature.create('Split inside', SPLIT_PROJECTED_SPLINE_INNER, {}, outside.id)
    return graph.inserting(len(graph.features), [outside, inside]), outside, inside


class SplitProjectedSplineTest(unittest.TestCase):
    def assert_pair(self, original, outside, inside, count=0):
        self.assertTrue(outside.is_valid and inside.is_valid)
        self.assertEqual(len(outside.inner_wires()), count+1)
        self.assertEqual(len(inside.inner_wires()), 0)
        self.assertEqual(outside.wrapped.Orientation(), original.wrapped.Orientation())
        self.assertEqual(inside.wrapped.Orientation(), original.wrapped.Orientation())
        seam = inside.outer_wire()
        shared = [wire for wire in outside.inner_wires() if seam.wrapped.IsPartner(wire.wrapped)]
        self.assertEqual(len(shared), 1)
        for edge in seam.edges():
            self.assertEqual(sum(edge.wrapped.IsPartner(other.wrapped) for other in shared[0].edges()), 1)
        self.assertAlmostEqual(integrated_area(outside)+integrated_area(inside), integrated_area(original), places=6)

    def test_conic_concave_and_straight_profiles_get_exact_same_shared_seam(self):
        source = SurfaceBody(boxed_surface(True))
        for sketch in (profile(x=4., y=3.7), polygon(SHAPE), rectangle(2., 3., 4., 5.)):
            with self.subTest(cutter=tuple(sketch.center())):
                split = split_projected_spline(source, sketch)
                second = projected_split_inside(split, {})
                self.assertIs(split.inside, second.face)
                self.assert_pair(source.face, split.face, second.face)

    def test_concave_stock_and_rotated_holed_stock_preserve_original_face_sense(self):
        panel = stock()
        split = split_projected_spline(panel, profile(x=5.45, y=2.4, major=.55, minor=.44))
        self.assert_pair(panel.face, split.face, split.inside)
        self.assertEqual(state(split.face, 5.6/9., 5.5/8.), TopAbs_OUT)
        self.assertEqual(state(split.inside, 5.45/9., 2.4/8.), TopAbs_IN)
        pose = cad.Location((14., -19., 28.), (34., 21., -38.))
        holed = SurfaceBody(-offset_holes(bspline=True).moved(pose))
        sketch = profile(x=4.0, y=2.25, major=.42, minor=.3).moved(pose)
        result = split_projected_spline(holed, sketch, preserve_holes=True)
        self.assert_pair(holed.face, result.face, result.inside, count=2)
        self.assertEqual(len(result.face.outer_wire().edges()), len(holed.face.outer_wire().edges()))

    def test_map_never_produces_overlapping_or_open_regions(self):
        source = stock()
        for sketch in (rectangle(1., 2., 4., 4.), profile(x=5.6, y=4.9),
                       polygon(((2.7, 2.3), (6.25, 2.4), (3.95, 5.85)))):
            with self.subTest(center=tuple(sketch.center())), self.assertRaisesRegex(ValueError, 'wholly contained'):
                split_projected_spline(source, sketch)
        holed = SurfaceBody(offset_holes())
        with self.assertRaisesRegex(ValueError, 'too close'):
            split_projected_spline(holed, profile(x=3.08, y=2.91, major=.7, minor=.65), preserve_holes=True)
        with self.assertRaisesRegex(ValueError, 'primary split'):
            projected_split_inside(source, {})
        with self.assertRaisesRegex(ValueError, 'one profile'):
            projected_split_reference({'profiles': []})


class SplitProjectedSplineGraphTest(unittest.TestCase):
    assert_pair = SplitProjectedSplineTest.assert_pair
    def test_dependency_and_archive_rebuild_both_pieces_without_spatial_rematching(self):
        graph, source, sketch = fixture()
        after, outside, inside = graph_split(graph, source, sketch)
        self.assertEqual(feature_dependencies(outside), {source.id, sketch.id})
        self.assertEqual(feature_dependencies(inside), {outside.id})
        self.assertIs(after.results[inside.id].face, after.results[outside.id].inside)
        before = integrated_area(after.results[inside.id].face)
        after.set_parameters({'r': '0.82 mm'})
        self.assertGreater(integrated_area(after.results[inside.id].face), before)
        self.assert_pair(after.results[source.id].face, after.results[outside.id].face, after.results[inside.id].face)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'two-exact-spline-pieces.fcad'
            save_snapshot(path, after.latest_solid, [], [], feature_graph=after)
            self.assertEqual(archive_version(path), SPLIT_PROJECTED_SPLINE_ARCHIVE)
            *_, restored = load_snapshot(path, include_feature_graph=True)
        self.assertEqual(restored.features[-2:], (outside, inside))
        self.assert_pair(restored.results[source.id].face, restored.results[outside.id].face, restored.results[inside.id].face)
        for step in (sketch, outside):
            with self.subTest(step=step.name):
                masked = restored.with_suppression([step.id], True)
                self.assertIn(inside.id, masked.blocked)
                self.assertNotIn(inside.id, masked.results)
        with self.assertRaisesRegex(ValueError, 'primary split'):
            restored.replacing(replace(inside, input_id=source.id))
