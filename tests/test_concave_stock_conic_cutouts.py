"""Mixed affine tabs retain concave stock and analytic ellipse cutouts."""

import unittest

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve2d
from OCP.GeomAbs import GeomAbs_Ellipse
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT

from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.surface_body import SurfaceBody
from UI.model.trim_polynomial_spline_concave import CONCAVE_SPLINE_TRIM_KIND, trim_polynomial_with_concave
from UI.model.trim_polynomial_spline_conic import CONIC_SPLINE_TRIM_KIND, trim_polynomial_with_conic, trim_polynomial_with_conics
from test_concave_polynomial_spline_trim import SHAPE
from test_concave_spline_trim_dialog import fixture
from test_multi_polynomial_spline_trim import rectangle
from test_polygonal_spline_range import boxed_surface
from test_restore_projected_spline_trim import restore
from test_trim_polynomial_spline_conic import profile
from test_trim_polynomial_spline_dialog import profile_reference
from test_trim_polynomial_spline_polygon import integrated_area, polygon, state


def stock(spline=True):
    full = SurfaceBody(boxed_surface(spline))
    return trim_polynomial_with_concave(full, (polygon(SHAPE),), 'keep')


class ConicOnConcaveStockTest(unittest.TestCase):
    def test_native_ellipse_inside_reentrant_stock_does_not_fill_the_notch(self):
        for spline in (False, True):
            with self.subTest(spline=spline):
                panel = stock(spline)
                tool = profile(x=5.6, y=2.4, major=.78, minor=.43)
                hole = trim_polynomial_with_conic(panel, tool, 'remove').face
                disk = trim_polynomial_with_conic(panel, tool, 'keep').face
                self.assertEqual(state(hole, 5.6/9., 2.4/8.), TopAbs_OUT)
                self.assertEqual(state(hole, 5.6/9., 4.4/8.), TopAbs_OUT)
                self.assertEqual(state(hole, 3.7/9., 4.4/8.), TopAbs_IN)
                self.assertEqual(len(hole.outer_wire().edges()), len(panel.face.outer_wire().edges()))
                single, = hole.inner_wires()
                edge, = single.edges()
                self.assertEqual(BRepAdaptor_Curve2d(edge.wrapped, hole.wrapped).GetType(), GeomAbs_Ellipse)
                self.assertAlmostEqual(integrated_area(hole)+integrated_area(disk), integrated_area(panel.face), places=6)

    def test_center_inside_ellipse_extent_nevertheless_cuts_notch_corner(self):
        panel = stock()
        for cut in (profile(x=4.2, y=3.55, major=.62, minor=.6),
                    profile(x=5.4, y=2.6, major=.6, minor=.6),
                    profile(x=5.55, y=4.6, major=.3, minor=.3)):
            with self.subTest(center=tuple(cut.center())), self.assertRaisesRegex(ValueError, 'entire projected conic'):
                trim_polynomial_with_conic(panel, cut, 'remove')

    def test_real_analytic_hole_fits_in_concave_cutter_notch(self):
        source = SurfaceBody(boxed_surface(True))
        arm = polygon(SHAPE)
        conic = profile(x=5.65, y=4.75, major=.62, minor=.45)
        cut = trim_polynomial_with_conics(source, (arm, conic), 'remove').face
        self.assertTrue(cut.is_valid)
        self.assertEqual(len(cut.inner_wires()), 2)
        self.assertEqual(state(cut, 5.65/9., 4.75/8.), TopAbs_OUT)
        self.assertEqual(state(cut, 6.65/9., 5.5/8.), TopAbs_IN)
        keep = trim_polynomial_with_concave(source, (arm,), 'keep').face
        disk = trim_polynomial_with_conic(source, conic, 'keep').face
        self.assertAlmostEqual(integrated_area(source.face)-integrated_area(cut),
                               integrated_area(keep)+integrated_area(disk), places=6)
        touching = profile(x=5.22, y=4.75, major=.62, minor=.62)
        with self.assertRaisesRegex(ValueError, 'strictly separated'):
            trim_polynomial_with_conics(source, (arm, touching), 'remove')

    def test_removing_conic_and_polygon_on_stock_with_prior_round_loop_preserves_pose(self):
        pose = cad.Location((12., 4., -19.), (-22., 37., 18.))
        source = SurfaceBody(-boxed_surface(True).moved(pose))
        first = trim_polynomial_with_concave(source, (polygon(SHAPE).moved(pose),), 'keep')
        previous = profile(x=3.25, y=4.9, major=.48, minor=.43).moved(pose)
        prior = trim_polynomial_with_conic(first, previous, 'remove')
        selection = (profile(x=5.55, y=2.45, major=.5, minor=.4).moved(pose),
                     rectangle(2.55, 2.3, 3.65, 3.3).moved(pose))
        cut = trim_polynomial_with_conics(prior, selection, 'remove', preserve_holes=True).face
        self.assertTrue(cut.is_valid)
        self.assertEqual(len(cut.inner_wires()), 3)
        self.assertEqual(cut.wrapped.Orientation(), first.face.wrapped.Orientation())
        old, = prior.face.inner_wires()
        match = [wire for wire in cut.inner_wires() if (wire.center() - old.center()).length < 1.e-7]
        self.assertEqual(len(match), 1)
        self.assertAlmostEqual(match[0].length, old.length, places=8)


class ConcaveConicStockGraphTest(unittest.TestCase):
    def test_keep_then_restore_exact_concave_finite_parent_not_original_box(self):
        graph, source, outline, _notch = fixture()
        plane = graph.features[1]
        cutter = Feature.create('Ellipse sitting in L-shaped stock arm', 'planar_sketch', {
            'points': {'c': [5.6, 2.4]},
            'entities': [{'type': 'ellipse', 'center': 'c', 'radius_x': .67, 'radius_y': .45,
                          'rotation': 19., 'is_closed': True}],
        }, plane.id)
        graph = graph.inserting(len(graph.features), [cutter])
        arm = Feature.create('L parent', CONCAVE_SPLINE_TRIM_KIND, {
            'profiles': [profile_reference(graph, outline)], 'operation': 'keep',
        }, source.id)
        disk = Feature.create('Disk', CONIC_SPLINE_TRIM_KIND, {
            'profiles': [profile_reference(graph, cutter)], 'operation': 'keep',
        }, arm.id)
        op = restore(arm, disk)
        model = graph.inserting(len(graph.features), [arm, disk, op])
        self.assertEqual(feature_dependencies(disk), {arm.id, cutter.id})
        self.assertLess(integrated_area(model.results[disk.id].face), integrated_area(model.results[arm.id].face))
        self.assertAlmostEqual(integrated_area(model.results[op.id].face),
                               integrated_area(model.results[arm.id].face), places=7)
        self.assertLess(integrated_area(model.results[op.id].face), integrated_area(model.results[source.id].face))
        self.assertIn(op.id, model.with_suppression([outline.id], True).blocked)
