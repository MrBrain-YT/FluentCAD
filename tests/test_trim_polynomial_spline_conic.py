"""Native circle and ellipse UV trims on exact Bézier and B-spline supports."""

import math
import unittest

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve2d
from OCP.GeomAbs import GeomAbs_Ellipse
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT

from UI.model.surface_body import SurfaceBody
from UI.model.trim_polynomial_spline_conic import trim_polynomial_with_conic
from test_polygonal_spline_range import original
from test_round_face_modifications import _brep
from test_trim_polynomial_spline_polygon import integrated_area, polygon, state


def profile(x=4.2, y=3.7, major=.9, minor=.55, z=5.):
    plane = cad.Plane(origin=(x, y, z), x_dir=(.8, .6, 0.), z_dir=(0., 0., 1.))
    edge = (cad.Edge.make_circle(major, plane) if major == minor else
            cad.Edge.make_ellipse(major, minor, plane=plane))
    return cad.Face(cad.Wire([edge]))


class SplineConicTrimTest(unittest.TestCase):
    def test_keep_and_remove_share_true_ellipse_in_anisotropic_parameter_space(self):
        for spline in (False, True):
            with self.subTest(spline=spline):
                source = original(spline)
                before = _brep(source.face)
                sketch = profile(major=.65, minor=.65)
                disk = trim_polynomial_with_conic(source, sketch, 'keep').face
                cut = trim_polynomial_with_conic(source, sketch, 'remove').face
                self.assertTrue(disk.is_valid and cut.is_valid)
                self.assertEqual(len(cut.inner_wires()), 1)
                self.assertEqual(len(disk.edges()), 1)
                for face, edge in ((disk, disk.edges()[0]), (cut, cut.inner_wires()[0].edges()[0])):
                    curve = BRepAdaptor_Curve2d(edge.wrapped, face.wrapped)
                    self.assertEqual(curve.GetType(), GeomAbs_Ellipse)
                    self.assertAlmostEqual(curve.LastParameter() - curve.FirstParameter(), math.tau)
                    geom = BRep_Tool.Surface_s(face.wrapped)
                    for t in (0., .47, 1.2, 2.7, 3.4, 4.8, 5.4, 6.2):
                        u, v = curve.Value(t).Coord()
                        x, y, _ = geom.Value(u, v).Coord()
                        self.assertAlmostEqual(math.hypot(x - 4.2, y - 3.7), .65, places=8)
                self.assertEqual(state(disk, 4.2 / 9., 3.7 / 8.), TopAbs_IN)
                self.assertEqual(state(cut, 4.2 / 9., 3.7 / 8.), TopAbs_OUT)
                self.assertAlmostEqual(integrated_area(disk) + integrated_area(cut),
                                       integrated_area(source.face), places=6)
                self.assertEqual(_brep(source.face), before)

    def test_rotated_elliptic_sketch_and_parallel_plane_height_do_not_change_result(self):
        source = original(True)
        sketch = profile()
        location = cad.Location((13., -6., 5.), (22., -27., 44.))
        original_area = integrated_area(trim_polynomial_with_conic(source, sketch, 'keep').face)
        placed = SurfaceBody(-source.face.moved(location))
        moved_sketch = profile(z=14.).moved(location)
        result = trim_polynomial_with_conic(placed, moved_sketch, 'keep').face
        self.assertEqual(result.wrapped.Orientation(), placed.face.wrapped.Orientation())
        self.assertAlmostEqual(integrated_area(result), original_area, places=7)

    def test_partial_grazing_slanted_and_nonconic_profiles_fail_closed(self):
        source = original(False)
        for sketch in (profile(x=1.55, y=1.8), profile(major=3., minor=2.), profile(x=20.)):
            with self.subTest(sketch=tuple(sketch.center())), self.assertRaisesRegex(ValueError, 'entire projected conic'):
                trim_polynomial_with_conic(source, sketch, 'keep')
        skew = profile().moved(cad.Location((0., 0., 0.), (15., 0., 0.)))
        with self.assertRaisesRegex(ValueError, 'parallel'):
            trim_polynomial_with_conic(source, skew, 'remove')
        bent = cad.Face(cad.Wire([cad.Edge.make_circle(1., start_angle=0., end_angle=180.),
                                cad.Edge.make_line((-1., 0., 0.), (1., 0., 0.))]))
        for sketch in (bent, polygon(((3., 3.), (4., 3.), (4., 4.), (3., 4.)))):
            with self.assertRaisesRegex(ValueError, 'full circular or elliptical'):
                trim_polynomial_with_conic(source, sketch, 'remove')
