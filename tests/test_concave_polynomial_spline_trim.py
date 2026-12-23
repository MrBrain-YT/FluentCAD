"""Concave regions keep their real re-entrant corners on native spline supports."""

import unittest

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT

from UI.model.surface_body import SurfaceBody
from UI.model.trim_polynomial_spline_concave import ReviewedPolygon, trim_polynomial_with_concave
from UI.model.trim_polynomial_spline_polygon import trim_polynomial_with_polygon
from test_multi_polynomial_spline_trim import rectangle
from test_polygonal_spline_range import boxed_surface
from test_round_face_modifications import _brep
from test_trim_polynomial_spline_polygon import integrated_area, polygon, state


SHAPE = ((1.8, 1.7), (6.8, 1.7), (6.8, 3.2), (4.6, 3.2), (4.6, 6.2), (1.8, 6.2))


class ConcaveNativeSplineTrimTest(unittest.TestCase):
    def test_concave_keep_matches_two_true_subregions_without_internal_seam(self):
        for spline in (False, True):
            with self.subTest(spline=spline):
                source = SurfaceBody(boxed_surface(spline))
                before = _brep(source.face)
                lower = rectangle(1.8, 1.7, 6.8, 3.2)
                higher = rectangle(1.8, 3.2, 4.6, 6.2)
                measured = sum(integrated_area(trim_polynomial_with_polygon(source, item, 'keep').face)
                               for item in (lower, higher))
                face = trim_polynomial_with_concave(source, (polygon(SHAPE),), 'keep').face
                self.assertTrue(face.is_valid)
                self.assertGreaterEqual(len(face.edges()), 6)
                self.assertEqual(len(face.wires()), 1)
                self.assertEqual(state(face, 5.5/9., 5./8.), TopAbs_OUT)
                self.assertEqual(state(face, 5.5/9., 2.3/8.), TopAbs_IN)
                self.assertEqual(state(face, 3./9., 5./8.), TopAbs_IN)
                self.assertAlmostEqual(integrated_area(face), measured, places=6)
                result = BRep_Tool.Surface_s(face.wrapped)
                root = BRep_Tool.Surface_s(source.face.wrapped)
                for u, v in ((.3, .4), (.2, .7), (.6, .22), (.76, .76)):
                    self.assertLess(result.Value(u, v).Distance(root.Value(u, v)), 1.e-7)
                self.assertEqual(_brep(source.face), before)

    def test_concave_hole_allows_second_region_inside_its_notch_but_not_inside_the_hole(self):
        source = SurfaceBody(boxed_surface(True))
        primary = polygon(SHAPE)
        notched = rectangle(5.1, 4.2, 6.2, 5.5)
        for order in ((primary, notched), (notched, primary)):
            face = trim_polynomial_with_concave(source, order, 'remove').face
            self.assertTrue(face.is_valid)
            self.assertEqual(len(face.inner_wires()), 2)
            self.assertEqual(state(face, .35, .65), TopAbs_OUT)
            self.assertEqual(state(face, .63, .58), TopAbs_OUT)
            self.assertEqual(state(face, .73, .7), TopAbs_IN)
        for clash in (rectangle(2.2, 3.2, 3.1, 4.3), rectangle(4.6, 4.2, 5.6, 5.1),
                      rectangle(4.5, 4.2, 5.6, 5.1), rectangle(4.600001, 4.2, 5.6, 5.1)):
            with self.subTest(clash=tuple(clash.center())), self.assertRaisesRegex(ValueError, 'certified clearance'):
                trim_polynomial_with_concave(source, (primary, clash), 'remove')

    def test_reflected_and_rotated_face_keeps_original_orientation_and_knot_support(self):
        source = SurfaceBody(boxed_surface(True))
        pose = cad.Location((-21., 15., 3.), (37., 28., -18.))
        placed = SurfaceBody(-source.face.moved(pose))
        sketch = polygon(tuple(reversed(SHAPE))).moved(pose)
        cut = trim_polynomial_with_concave(placed, (sketch,), 'remove').face
        plain = trim_polynomial_with_concave(source, (polygon(SHAPE),), 'remove').face
        self.assertEqual(cut.wrapped.Orientation(), placed.face.wrapped.Orientation())
        self.assertEqual(len(cut.inner_wires()), 1)
        self.assertAlmostEqual(integrated_area(cut), integrated_area(plain), places=6)

    def test_invalid_uv_wire_is_rejected_before_native_geometry_is_built(self):
        examples = (
            ((.1, .3), (.75, .7), (.1, .8), (.75, .2), (.8, .9)),
            ((.1, .1), (.8, .1), (.8, .3), (.4, .3), (.4, .6), (.4, .8), (.1, .8)),
            ((.1, .1), (.8, .1), (.8, .4), (.4, .4), (.3, .8), (.4, .4), (.1, .8)),
            ((.1, .1), (.8, .1), (.8, .3), (.4, .3), (.4, .8), (-.1, .8)),
        )
        for points in examples:
            with self.subTest(points=points), self.assertRaisesRegex(ValueError, 'simple projected polygon'):
                ReviewedPolygon.from_vertices(points)
        source = SurfaceBody(boxed_surface(True))
        with self.assertRaisesRegex(ValueError, 'strictly inside'):
            trim_polynomial_with_concave(source, (polygon(((-1.,1.), *SHAPE[1:])),), 'keep')
        with self.assertRaisesRegex(ValueError, 'at least one'):
            trim_polynomial_with_concave(source, (rectangle(2., 3., 4., 5.),), 'remove')
