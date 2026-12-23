"""Projected spline trims preserve previously committed native hole curves."""

import unittest

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepTools import BRepTools
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT

from UI.model.restore_spline_domain import native_spline_outer
from UI.model.surface_body import SurfaceBody
from UI.model.trim_polynomial_spline_polygon import trim_polynomial_with_polygons
from test_multi_polynomial_spline_trim import rectangle
from test_polygonal_spline_offset_holes import offset_holes
from test_round_face_modifications import _brep
from test_trim_polynomial_spline_polygon import integrated_area, state


class PreservingSplineTrimTest(unittest.TestCase):
    def assert_preserved(self, source, face):
        self.assertTrue(face.is_valid)
        self.assertEqual(face.geom_type, source.geom_type)
        self.assertEqual(face.wrapped.Orientation(), source.wrapped.Orientation())
        for wire in source.inner_wires():
            matches = [item for item in face.inner_wires() if (item.center() - wire.center()).length < 1.e-7]
            self.assertEqual(len(matches), 1)
            old_box = BRepTools.UVBounds_s(source.wrapped, wire.wrapped)
            new_box = BRepTools.UVBounds_s(face.wrapped, matches[0].wrapped)
            self.assertEqual(len(wire.edges()), len(matches[0].edges()))
            for old, new in zip(old_box, new_box, strict=True):
                self.assertAlmostEqual(old, new, places=8)
            for old_edge in wire.edges():
                old_pcurve = BRep_Tool.CurveOnSurface_s(old_edge.wrapped, source.wrapped, 0., 0.)
                near = min(matches[0].edges(), key=lambda edge: (edge.center() - old_edge.center()).length)
                new_pcurve = BRep_Tool.CurveOnSurface_s(near.wrapped, face.wrapped, 0., 0.)
                self.assertEqual(type(old_pcurve), type(new_pcurve))
                self.assertAlmostEqual(old_edge.length, near.length, places=7)
                for t in (0., .1, .33, .59, .81, 1.):
                    self.assertLess((old_edge.position_at(t) - near.position_at(t)).length, 2.e-7)

    def test_two_new_polygons_keep_a_real_circle_and_rectangular_pcurves(self):
        for spline in (False, True):
            with self.subTest(spline=spline):
                source = offset_holes(bspline=spline)
                tools = (rectangle(3.7, 2., 4.4, 2.6), rectangle(5.9, 3.2, 6.8, 3.8))
                outer = native_spline_outer(SurfaceBody(source))
                removed = sum(integrated_area(trim_polynomial_with_polygons(outer, (tool,), 'keep').face)
                              for tool in tools)
                exact_input = _brep(source)
                face = trim_polynomial_with_polygons(SurfaceBody(source), tools, 'remove', preserve_holes=True).face
                self.assert_preserved(source, face)
                self.assertEqual(len(face.inner_wires()), 4)
                self.assertAlmostEqual(integrated_area(source) - integrated_area(face), removed, places=6)
                for u, v in ((.33, .36), (.56, .55), (.44, .29), (.7, .44)):
                    self.assertEqual(state(face, u, v), TopAbs_OUT)
                self.assertEqual(state(face, .43, .52), TopAbs_IN)
                self.assertEqual(_brep(source), exact_input)

    def test_keep_changes_only_outer_polygon_even_on_located_reversed_surface(self):
        pose = cad.Location((23., -3., 21.), (28., -14., 22.))
        source = -offset_holes(bspline=True).moved(pose)
        tool = rectangle(1.9, 2., 6.6, 5.4).moved(pose)
        outer = native_spline_outer(SurfaceBody(source))
        complement = integrated_area(outer.face) - integrated_area(
            trim_polynomial_with_polygons(outer, (tool,), 'keep').face
        )
        face = trim_polynomial_with_polygons(SurfaceBody(source), (tool,), 'keep', preserve_holes=True).face
        self.assert_preserved(source, face)
        self.assertEqual(len(face.inner_wires()), 2)
        self.assertAlmostEqual(integrated_area(source) - integrated_area(face), complement, places=6)

    def test_original_hole_must_not_be_touched_crossed_or_dropped(self):
        source = SurfaceBody(offset_holes())
        for tool in (rectangle(2.6, 2.7, 3.4, 3.3), rectangle(2.2, 2.1, 3.7, 3.6),
                     rectangle(5.1, 4.4, 5.8, 4.9)):
            with self.subTest(center=tuple(tool.center())), self.assertRaisesRegex(ValueError, 'too close'):
                trim_polynomial_with_polygons(source, (tool,), 'remove', preserve_holes=True)
        for tool in (rectangle(2.4, 2.65, 6.6, 5.4), rectangle(1.9, 2., 4.4, 5.4)):
            with self.subTest(center=tuple(tool.center())), self.assertRaisesRegex(ValueError, 'must retain'):
                trim_polynomial_with_polygons(source, (tool,), 'keep', preserve_holes=True)
