"""Circular, tapered and sector rounds agree with independent meridian witnesses."""

import math
import unittest

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepLProp import BRepLProp_SLProps
from scipy.integrate import quad

from UI.model.rotational_profile_fillet import ARC, CONE, CONE_ARC, reference_faces, rotational_profile_fillet
from test_planar_patch_surface import _brep


def upper_rim(body, radius, height=10.):
    edges, faces = tuple(body.edges()), tuple(body.faces())
    rim = next(i for i, edge in enumerate(edges)
               if edge.geom_type == cad.GeomType.CIRCLE and abs(edge.radius-radius) < 1.e-7
               and abs(edge.center().Z-height) < 1.e-7)
    support = {face.geom_type: i for i, face in enumerate(faces)
               if any(edge.is_same(edges[rim]) for edge in face.edges())}
    return rim, support[cad.GeomType.PLANE], next(support[kind] for kind in (cad.GeomType.CONE,cad.GeomType.CYLINDER)
                                                if kind in support)


def annular_wedge(span):
    section = cad.Face(cad.Wire.make_polygon(
        [(3.,0.,0.), (7.,0.,0.), (6.,0.,10.), (4.,0.,10.)], close=True))
    return cad.Solid.revolve(section, span, cad.Axis.Z)


def shape_law(a,b,weight):
    if weight is None:
        return (lambda t: a*(1.-math.cos(t)),
                lambda t: b*(1.-math.sin(t)),
                lambda t: a*math.sin(t), math.pi/2.)
    f = .08+.12*weight
    m, n = 1.-2.*f, 1.-f

    def inner(t):
        return t**3*(10.*m*(1.-t)**2+5.*n*t*(1.-t)+t*t)

    def slope(t):
        return 30.*m*t*t+(-80.*m+20.*n)*t**3+(50.*m-25.*n+5.)*t**4

    return lambda t:a*inner(t), lambda t:b*inner(1.-t), lambda t:a*slope(t), 1.


def expected_loss(radius, a, b, radial_sign, slope, span, weight=None):
    scale = math.hypot(slope, 1.)
    u, v, du, end = shape_law(a,b,weight)

    def stripe(t):
        return du(t)*((radius+radial_sign*u(t))*v(t)+.5*slope/scale*v(t)**2)

    return math.radians(span)/scale*quad(stripe, 0., end, epsabs=1.e-12)[0]


class RotationalProfileGeometryTest(unittest.TestCase):
    def assert_native_section(self, result, radius, a, b, sign, slope, span, weight=None):
        blend, = (face for face in result.faces() if face.geom_type == cad.GeomType.REVOLUTION)
        scale = math.hypot(slope, 1.)
        u,v,_,end = shape_law(a,b,weight)
        for t in (0., .14*end, .43*end, .83*end, end):
            rr, zz = radius+sign*u(t)+slope*v(t)/scale, 10.-v(t)/scale
            for degrees in (.25, .48*span, span-.25):
                theta = math.radians(degrees)
                self.assertLess(cad.Vertex(rr*math.cos(theta), rr*math.sin(theta), zz).distance_to(blend), 2.e-7)
        if weight is not None:
            surface = BRepAdaptor_Surface(blend.wrapped, True)
            azimuth = .5*(surface.FirstUParameter()+surface.LastUParameter())
            for parameter in (surface.FirstVParameter(), surface.LastVParameter()):
                point = surface.Value(azimuth, parameter)
                props = BRepLProp_SLProps(surface, azimuth, parameter, 2, 1.e-8)
                self.assertTrue(props.IsCurvatureDefined())
                minimum, maximum = sorted((abs(props.MinCurvature()), abs(props.MaxCurvature())))
                self.assertAlmostEqual(minimum, 0., delta=1.e-7)
                expected = 0. if abs(point.Z()-10.) < 1.e-7 else 1./(scale*math.hypot(point.X(), point.Y()))
                self.assertAlmostEqual(maximum, expected, delta=1.e-7)

    def test_external_conic_cylinder_and_full_taper_first_face_controls_setbacks(self):
        for lower, upper in ((6., 6.), (6., 4.), (4., 6.)):
            with self.subTest(lower=lower, upper=upper):
                stock = (cad.Solid.make_cylinder(lower, 10.) if lower == upper
                         else cad.Solid.make_cone(lower, upper, 10.))
                original = _brep(stock)
                mode = True if lower == upper else CONE
                rim, cap, wall = upper_rim(stock, upper)
                self.assertEqual(reference_faces(stock)[rim][0], mode)
                for side, a, b in ((cap, 1.15, .81), (wall, .81, 1.15)):
                    result = rotational_profile_fillet(stock, rim, side, 1.15, .81, mode)
                    self.assertAlmostEqual(stock.volume-result.volume,
                        expected_loss(upper,a,b,-1,(lower-upper)/10.,360.), delta=1.e-7)
                    self.assert_native_section(result, upper,a,b,-1,(lower-upper)/10.,360.)
                self.assertEqual(_brep(stock), original)

    def test_minor_cylindrical_and_major_tapered_sector_preserve_native_g2_curvatures(self):
        for span, radius, sign, slope, mode, stock in (
            (112., 6., -1, 0., ARC, cad.Solid.make_cylinder(6.,10.,angle=112.)),
            (243., 4., 1, -.1, CONE_ARC, annular_wedge(243.)),
        ):
            with self.subTest(mode=mode):
                rim, cap, _ = upper_rim(stock, radius)
                self.assertEqual(reference_faces(stock)[rim][0], mode)
                other = cad.Solid.make_box(2.,2.,2.,cad.Plane(origin=(20.,0.,0.)))
                initial = cad.Part([stock,other])
                returned = rotational_profile_fillet(initial, rim, cap, .85, 1.3, mode, curvature=True)
                self.assertTrue(returned.solids()[1].is_same(other))
                self.assertAlmostEqual(initial.volume-returned.volume,
                    expected_loss(radius,.85,.85,sign,slope,span,1.3), delta=1.e-7)
                self.assert_native_section(returned.solids()[0],radius,.85,.85,sign,slope,span,1.3)

    def test_nonradial_cut_and_stale_mode_rejected(self):
        wedge = cad.Solid.make_cone(6.,4.,10.,angle=108.)
        stock = wedge.intersect(cad.Solid.make_box(20.,19.,12.,cad.Plane(origin=(-10., .7, -1.)))).solids()[0]
        rim, cap, _ = upper_rim(stock,4.)
        self.assertNotIn(rim, reference_faces(stock))
        with self.assertRaisesRegex(ValueError, 'radial end faces'):
            rotational_profile_fillet(stock,rim,cap,.75,.9,CONE_ARC)
        with self.assertRaisesRegex(ValueError, 'reviewed cylindrical or conical'):
            rotational_profile_fillet(stock,rim,cap,.75,.9,True)
