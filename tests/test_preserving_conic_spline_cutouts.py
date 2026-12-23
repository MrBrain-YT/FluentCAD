"""New conics and mixed cutters cannot erase or approach original native holes."""

import unittest

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve2d
from OCP.BRepTools import BRepTools
from OCP.GeomAbs import GeomAbs_Circle
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT

from UI.model.restore_spline_domain import native_spline_outer
from UI.model.surface_body import SurfaceBody
from UI.model.trim_polynomial_spline_conic import trim_polynomial_with_conic, trim_polynomial_with_conics
from UI.model.trim_polynomial_spline_polygon import trim_polynomial_with_polygon
from test_multi_polynomial_spline_trim import rectangle
from test_polygonal_spline_offset_holes import offset_holes
from test_round_face_modifications import _brep
from test_trim_polynomial_spline_conic import profile
from test_trim_polynomial_spline_polygon import integrated_area, state


class PreserveConicSplineTrimTest(unittest.TestCase):
    def compare_prior_wires(self, source, cut):
        for wire in source.inner_wires():
            match = [other for other in cut.inner_wires() if (wire.center()-other.center()).length < 1.e-7]
            self.assertEqual(len(match), 1)
            old = BRepTools.UVBounds_s(source.wrapped, wire.wrapped)
            new = BRepTools.UVBounds_s(cut.wrapped, match[0].wrapped)
            self.assertEqual(len(wire.edges()), len(match[0].edges()))
            for first, second in zip(old, new, strict=True):
                self.assertAlmostEqual(first, second, places=8)
            if len(wire.edges()) == 1:
                edge = match[0].edges()[0]
                self.assertEqual(BRepAdaptor_Curve2d(edge.wrapped, cut.wrapped).GetType(), GeomAbs_Circle)

    def test_remove_a_new_conic_and_polygon_alongside_existing_round_and_straight_trims(self):
        for spline in (False, True):
            with self.subTest(spline=spline):
                source = SurfaceBody(offset_holes(bspline=spline))
                conic = profile(x=3.6, y=2.1, major=.45, minor=.35)
                quadrangle = rectangle(5.9, 3.2, 6.8, 3.8, z=13.)
                outer = native_spline_outer(source)
                before = _brep(source.face)
                cut = trim_polynomial_with_conics(source, (conic, quadrangle), 'remove', preserve_holes=True).face
                self.assertTrue(cut.is_valid)
                self.assertEqual(len(cut.inner_wires()), 4)
                self.compare_prior_wires(source.face, cut)
                keep_conic = trim_polynomial_with_conic(outer, conic, 'keep').face
                keep_polygon = trim_polynomial_with_polygon(outer, quadrangle, 'keep').face
                self.assertAlmostEqual(integrated_area(source.face) - integrated_area(cut),
                                       integrated_area(keep_conic) + integrated_area(keep_polygon), places=6)
                self.assertEqual(state(cut, .33, .36), TopAbs_OUT)
                self.assertEqual(state(cut, .56, .55), TopAbs_OUT)
                self.assertEqual(state(cut, .40, .2625), TopAbs_OUT)
                self.assertEqual(state(cut, .7, .44), TopAbs_OUT)
                self.assertEqual(state(cut, .43, .52), TopAbs_IN)
                self.assertEqual(_brep(source.face), before)

    def test_keep_one_retained_conic_with_both_original_holes_on_rotated_source(self):
        pose = cad.Location((15., -17., 2.), (25., -37., 53.))
        source = SurfaceBody(-offset_holes(bspline=True).moved(pose))
        sketch = profile(x=4.1, y=3.65, major=2.55, minor=1.7).moved(pose)
        unholed = native_spline_outer(source)
        keep_without_holes = trim_polynomial_with_conic(unholed, sketch, 'keep').face
        kept = trim_polynomial_with_conic(source, sketch, 'keep', preserve_holes=True).face
        self.assertTrue(kept.is_valid)
        self.assertEqual(kept.wrapped.Orientation(), source.face.wrapped.Orientation())
        self.assertEqual(len(kept.inner_wires()), 2)
        self.assertEqual(len(kept.outer_wire().edges()), 1)
        self.compare_prior_wires(source.face, kept)
        self.assertAlmostEqual(integrated_area(source.face)-integrated_area(kept),
                               integrated_area(unholed.face)-integrated_area(keep_without_holes), places=6)

    def test_unsafe_native_opening_overlap_and_keep_that_drops_an_opening_rejected(self):
        source = SurfaceBody(offset_holes())
        for plane_region in (profile(x=3.08, y=2.91, major=.7, minor=.65),
                             profile(x=4.55, y=4.4, major=.7, minor=.65)):
            with self.subTest(center=tuple(plane_region.center())), self.assertRaisesRegex(ValueError, 'too close'):
                trim_polynomial_with_conic(source, plane_region, 'remove', preserve_holes=True)
        smaller = profile(x=3.2, y=3.15, major=1.25, minor=1.1)
        with self.assertRaisesRegex(ValueError, 'retain every original'):
            trim_polynomial_with_conic(source, smaller, 'keep', preserve_holes=True)
