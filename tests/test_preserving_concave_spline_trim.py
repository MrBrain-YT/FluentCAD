"""The concave recipe keeps real original cutouts, even by a re-entrant notch."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT

from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.restore_spline_domain import native_spline_outer
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import SurfaceBody
from UI.model.trim_polynomial_spline_concave import (
    CONCAVE_SPLINE_TRIM_KIND, PRESERVE_CONCAVE_TRIM_ARCHIVE, ReviewedPolygon, trim_polynomial_with_concave,
)
from UI.model.trim_polynomial_spline_polygon import PRESERVE_SPLINE_TRIM_HOLES
from test_concave_spline_trim_dialog import profile_feature
from test_multi_polynomial_spline_trim import rectangle
from test_polygonal_spline_offset_holes import model, offset_holes
from test_restore_projected_spline_trim import restore
from test_round_face_modifications import _brep
from test_sheet_base_flange import archive_version
from test_trim_polynomial_spline_dialog import profile_reference
from test_trim_polynomial_spline_polygon import integrated_area, polygon, state


KEEP = ((2.0, 2.), (6.6, 2.), (6.6, 5.4), (3.75, 5.4), (3.75, 3.8), (2.0, 3.8))
REMOVE = ((3.7, 2.0), (4.5, 2.0), (4.5, 2.65), (4.15, 2.65), (4.15, 3.7), (3.7, 3.7))


class KeepConcaveSplineHolesTest(unittest.TestCase):
    def test_keep_reversed_located_concave_face_preserves_both_previous_uv_loops(self):
        for spline in (False, True):
            with self.subTest(spline=spline):
                position = cad.Location((-9., 12., 8.), (13., 38., -20.))
                source = SurfaceBody(-offset_holes(bspline=spline).moved(position))
                before = _brep(source.face)
                kept = trim_polynomial_with_concave(source, (polygon(KEEP).moved(position),), 'keep',
                                                    preserve_holes=True).face
                outer = native_spline_outer(source)
                patch = trim_polynomial_with_concave(outer, (polygon(KEEP).moved(position),), 'keep').face
                lost = integrated_area(outer.face) - integrated_area(patch)
                self.assertTrue(kept.is_valid)
                self.assertEqual(kept.wrapped.Orientation(), source.face.wrapped.Orientation())
                self.assertEqual(len(kept.inner_wires()), 2)
                self.assertAlmostEqual(integrated_area(source.face) - integrated_area(kept), lost, places=6)
                for prior in source.face.inner_wires():
                    match = [wire for wire in kept.inner_wires() if (wire.center()-prior.center()).length < 1.e-8]
                    self.assertEqual(len(match), 1)
                    self.assertAlmostEqual(match[0].length, prior.length, places=7)
                self.assertEqual(_brep(source.face), before)

    def test_remove_one_new_shape_and_keep_area_complement_exact(self):
        source = SurfaceBody(offset_holes(bspline=True))
        outline = polygon(REMOVE)
        region = trim_polynomial_with_concave(native_spline_outer(source), (outline,), 'keep').face
        cut = trim_polynomial_with_concave(source, (outline,), 'remove', preserve_holes=True).face
        self.assertEqual(len(cut.inner_wires()), 3)
        self.assertAlmostEqual(integrated_area(source.face) - integrated_area(cut), integrated_area(region), places=6)
        self.assertEqual(state(cut, .33, .36), TopAbs_OUT)
        self.assertEqual(state(cut, .56, .55), TopAbs_OUT)
        self.assertEqual(state(cut, 4./9., 2.3/8.), TopAbs_OUT)
        self.assertEqual(state(cut, 4.3/9., 3.4/8.), TopAbs_IN)

    def test_enclosed_hole_box_corners_insufficient_where_notch_cuts_through_box(self):
        vertices = ((.10, .1), (.9, .1), (.9, .9), (.72, .85), (.72, .4), (.33, .4), (.33, .9), (.1, .9))
        projected = ReviewedPolygon.from_vertices(vertices)
        crossing = ReviewedPolygon.from_vertices(((.2, .6), (.8, .6), (.8, .7), (.2, .7)))
        self.assertTrue(all(projected.contains(point) for point in crossing.vertices))
        self.assertFalse(projected.encloses(crossing))

        source = SurfaceBody(offset_holes())
        with self.assertRaisesRegex(ValueError, 'must retain every original'):
            trim_polynomial_with_concave(source, (polygon(REMOVE),), 'keep', preserve_holes=True)
        incursion = polygon(((3., 2.1), (4.5, 2.1), (4.5, 2.65), (4.15, 2.65), (4.15, 3.7), (3., 3.7)))
        with self.assertRaisesRegex(ValueError, 'too close'):
            trim_polynomial_with_concave(source, (incursion,), 'remove', preserve_holes=True)


class ConcaveRestorationGraphTest(unittest.TestCase):
    def test_preserving_concave_archive_and_outer_restore_are_bound_to_actual_parent(self):
        graph, parent = model()
        plane = Feature.create('Trim sketch plane', 'datum_plane', {'origin': [0., 0., 8.]})
        cutting = profile_feature('Concave keep around originals', KEEP, plane)
        graph = graph.inserting(len(graph.features), [plane, cutting])
        keep = Feature.create('Keep concave area', CONCAVE_SPLINE_TRIM_KIND, {
            'profiles': [profile_reference(graph, cutting)], 'operation': 'keep', PRESERVE_SPLINE_TRIM_HOLES: True,
        }, parent.id)
        saved = graph.inserting(len(graph.features), [keep])
        self.assertEqual(len(saved.results[keep.id].face.inner_wires()), 2)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'preserving-concave-source.fcad'
            save_snapshot(path, saved.latest_solid, [], [], feature_graph=saved)
            self.assertEqual(archive_version(path), PRESERVE_CONCAVE_TRIM_ARCHIVE)
            *_, reopened = load_snapshot(path, include_feature_graph=True)
        self.assertEqual(reopened.features[-1], keep)
        op = restore(parent, keep)
        restored = reopened.inserting(len(reopened.features), [op])
        self.assertEqual(feature_dependencies(op), {keep.id, parent.id})
        self.assertAlmostEqual(integrated_area(restored.results[op.id].face),
                               integrated_area(restored.results[parent.id].face), places=7)
        self.assertEqual(len(restored.results[op.id].face.inner_wires()), 2)

    def test_convex_preserving_keep_also_restores_then_timeline_dependencies_block(self):
        graph, parent = model()
        plane = Feature.create('Other trim plane', 'datum_plane', {'origin': [0., 0., 11.]})
        cutter = profile_feature('Bounding region', ((1.9, 2.), (6.6, 2.), (6.6, 5.4), (1.9, 5.4)), plane)
        graph = graph.inserting(len(graph.features), [plane, cutter])
        from UI.model.trim_polynomial_spline_polygon import TRIM_POLYNOMIAL_POLYGON_KIND

        step = Feature.create('Keep with prior openings', TRIM_POLYNOMIAL_POLYGON_KIND, {
            'profiles': [profile_reference(graph, cutter)], 'operation': 'keep', PRESERVE_SPLINE_TRIM_HOLES: True,
        }, parent.id)
        copy = restore(parent, step)
        rebuilt = graph.inserting(len(graph.features), [step, copy])
        self.assertEqual(len(rebuilt.results[copy.id].face.inner_wires()), 2)
        self.assertIn(copy.id, rebuilt.with_suppression([cutter.id], True).blocked)
