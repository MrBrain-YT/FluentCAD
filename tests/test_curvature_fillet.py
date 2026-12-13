from pathlib import Path
import sys
import unittest

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.gp import gp_Pnt, gp_Vec

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.asymmetric_fillet import curvature_fillet


class CurvatureFilletTest(unittest.TestCase):
    def setUp(self):
        self.stock = cad.Solid.make_box(10, 8, 6)
        self.edge = next(i for i, e in enumerate(self.stock.edges()) if abs(e.length - 6.) < 1e-8
                         and e.center().X < 1e-8 and e.center().Y < 1e-8)
        self.face = next(i for i, f in enumerate(self.stock.faces()) if f.normal_at().Y < -.999)

    def test_native_quintic_has_zero_end_curvature_and_nonzero_middle_curvature(self):
        result = curvature_fillet(self.stock, self.edge, self.face, 2., 1.)
        cap = next(f for f in result.faces() if f.geom_type == cad.GeomType.PLANE and f.normal_at().Z > .999)
        curve_edge, = [e for e in cap.edges() if e.geom_type in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE)]
        curve = BRepAdaptor_Curve(curve_edge.wrapped)
        ends = curve.FirstParameter(), curve.LastParameter()
        for parameter in ends:
            x, first, second = gp_Pnt(), gp_Vec(), gp_Vec()
            curve.D2(parameter, x, first, second)
            self.assertGreater(first.Magnitude(), .1)
            self.assertLess(first.Crossed(second).Magnitude(), 1e-9)
            self.assertAlmostEqual(max(abs(x.X()), abs(x.Y())), 2.)
        mid, first, second = gp_Pnt(), gp_Vec(), gp_Vec()
        curve.D2(sum(ends) / 2., mid, first, second)
        self.assertGreater(first.Crossed(second).Magnitude(), .1)

    def test_tangency_weight_changes_exact_profile_and_rejects_bad_number(self):
        light = curvature_fillet(self.stock, self.edge, self.face, 2., .25)
        heavy = curvature_fillet(self.stock, self.edge, self.face, 2., 2.)
        self.assertGreater(heavy.volume, light.volume + .1)
        with self.assertRaisesRegex(ValueError, 'Tangency Weight'):
            curvature_fillet(self.stock, self.edge, self.face, 2., 3.)
