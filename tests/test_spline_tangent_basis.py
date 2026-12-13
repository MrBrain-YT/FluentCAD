"""Local interior tangent controls keep interpolation and C2 continuity."""
import unittest

import numpy as np

from UI.model.constraints import fit_spline
from UI.model.spline_tangent_basis import curve_with_interior_derivatives


class SplineTangentBasisTest(unittest.TestCase):
    def setUp(self):
        self.points = np.asarray([(0., 0.), (2., 1.), (4., -1.), (7., 2.), (11., 0.)])
        self.base = fit_spline(self.points, [0., .6, 2.2, 3.5, 5.1])

    def test_multiple_adjacent_derivatives_are_exact_and_keep_fit_points_and_ends(self):
        targets = [(1, [5., 3.]), (2, [1., -2.])]
        curve = curve_with_interior_derivatives(self.base, targets)
        np.testing.assert_allclose(curve(self.base.x), self.points, atol=1e-10)
        for index, expected in targets:
            np.testing.assert_allclose(curve(self.base.x[index], 1), expected, atol=1e-10)
        for order in (1, 2):
            np.testing.assert_allclose(curve(self.base.x[[0, -1]], order),
                                       self.base(self.base.x[[0, -1]], order), atol=1e-10)
        for knot in curve.x[1:-1]:
            for order in range(3):
                left = np.nextafter(knot, -np.inf)
                np.testing.assert_allclose(curve(left, order), curve(knot, order), atol=1e-8)

    def test_unchanged_tangent_avoids_extra_breaks_and_other_side_is_unchanged(self):
        self.assertIs(curve_with_interior_derivatives(self.base, [(2, self.base(self.base.x[2], 1))]),
                      self.base)
        curve = curve_with_interior_derivatives(self.base, [(1, [3., 1.])])
        outside = np.linspace(self.base.x[2], self.base.x[-1], 17)
        np.testing.assert_allclose(curve(outside), self.base(outside), atol=1e-10)
        for target in ((0, [1., 0.]), (2, [0., 0.]), (2, [1., np.nan])):
            with self.subTest(target=target), self.assertRaises(ValueError):
                curve_with_interior_derivatives(self.base, [target])


    def test_reverse_collinear_handle_rejects_a_cusp(self):
        points = [(0., 0.), (2., 0.), (4., 0.), (6., 0.)]
        with self.assertRaisesRegex(ValueError, 'cusp'):
            curve_with_interior_derivatives(fit_spline(points), [(1, [-2., 0.])])

    def test_exact_cad_edges_keep_one_identity_per_authored_span(self):
        from OCP.BRepAdaptor import BRepAdaptor_Curve
        from OCP.GeomAbs import GeomAbs_C2
        from OCP.gp import gp_Pnt, gp_Vec
        from UI.model.spline_tangent_basis import cubic_fit_edges

        base = fit_spline(np.column_stack((self.points, np.full(len(self.points), 3.))), self.base.x)
        curve = curve_with_interior_derivatives(base, [(1, [5., 3., 0.]), (2, [1., -2., 0.])])
        edges = tuple(cubic_fit_edges(curve, base.x))
        self.assertEqual(len(edges), len(base.x) - 1)
        for edge, a, b in zip(edges, base.x, base.x[1:]):
            adaptor = BRepAdaptor_Curve(edge.wrapped)
            self.assertEqual(adaptor.NbIntervals(GeomAbs_C2), 1)
            lo, hi = adaptor.FirstParameter(), adaptor.LastParameter()
            factor = (b - a) / (hi - lo)
            for u in np.linspace(lo, hi, 17):
                p, d1, d2 = gp_Pnt(), gp_Vec(), gp_Vec()
                adaptor.D2(u, p, d1, d2)
                t = np.clip(a + (u - lo) * factor, a, b)
                for order, captured in enumerate((p, d1, d2)):
                    np.testing.assert_allclose(captured.Coord(), curve(t, order) * factor**order, atol=1e-7)


if __name__ == '__main__':
    unittest.main()
