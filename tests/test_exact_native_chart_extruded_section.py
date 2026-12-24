"""Exact finite oblique openings must use the real native U clock."""

import math
from unittest import TestCase

import build123d as cad
import numpy as np
from OCP.GeomConvert import GeomConvert
from scipy.optimize import brentq

from UI.model.curve_spans import make_curve_edge, native_curve
from UI.model.exact_affine_sketch_section import (
    EXACT_COMPOSED_EXTRUDED_SECTION, EXACT_NATIVE_CHART_EXTRUDED_ARCHIVE,
    EXACT_NATIVE_CHART_EXTRUDED_SECTION, SketchNativeChartRequired, exact_extruded_face_intersection,
)
from UI.model.parametric_surface_extension import trim_parametric_surface
from UI.model.parallel_sweep_native import BezierSpan
from UI.model.project_to_surface import make_face_pair_intersection, rebuild_surface_projection, validate_surface_projection
from UI.model.snapshot import _advanced_projection_archive_version
from UI.model.surface_body import SurfaceBody
from test_exact_affine_sketch_intersection import f
from test_exact_composed_extruded_section import faces, station
from test_exact_extruded_face_intersection import ellipse_hole
from test_spline_projection_openings import with_native_polygon_hole


def native_endpoints(edges, inverse=None):
    samples = [cad.Vertex(*edge.position_at(param)) for edge in edges for param in (0., 1.)]
    if inverse is not None:
        samples = [point.moved(inverse) for point in samples]
    return sorted(point.center().X for point in samples)


def ellipse_margin(t):
    return ((t - .55) / .17)**2 + ((f(station(t))-5.+3.65) / .7)**2 - 1.


class NativeChartExtrudedSectionTest(TestCase):
    def test_ellipse_on_nonlinear_native_chart_is_not_a_world_station_ellipse(self):
        first, second = faces()
        hole = ellipse_hole(second, (.55, -3.65), math.pi / 2., .7, .17)
        with self.assertRaisesRegex(SketchNativeChartRequired, 'affine native U'):
            exact_extruded_face_intersection(first, hole, allow_composed=True)
        pose = cad.Pos(-12., 4., 17.) * cad.Rot(-22., 18., 31.)
        a, b = first.moved(pose), hole.moved(pose)
        segments = exact_extruded_face_intersection(a, b, allow_native_chart=True)
        self.assertEqual(len(segments), 2)
        left = brentq(ellipse_margin, .38, .55)
        right = brentq(ellipse_margin, .55, .72)
        expected = (0., station(left), station(right), 10.)
        np.testing.assert_allclose(native_endpoints(segments, pose.inverse()), expected, atol=3.e-7)
        swapped = exact_extruded_face_intersection(-b, a, allow_native_chart=True)
        np.testing.assert_allclose(native_endpoints(swapped, pose.inverse()), expected, atol=3.e-7)
        for piece in segments:
            self.assertEqual(piece.geom_type, cad.GeomType.BEZIER)
            for percent in (.15, .45, .85):
                point = cad.Vertex(*piece.position_at(percent))
                self.assertLess(a.distance_to(point), 3.e-7)
                self.assertLess(b.distance_to(point), 3.e-7)

    def test_trimmed_oblique_polygon_preserves_original_nonlinear_u_bounds(self):
        first, second = faces()
        trimmed = trim_parametric_surface(SurfaceBody(second), (.13, .92, 0., 1.), generated=True).face
        center, v = .52, -3.85
        width, height = .20, .80
        hole = with_native_polygon_hole(trimmed, (
            (center-width, v), (center,v-height), (center+width,v), (center,v+height),
        ))
        pieces = exact_extruded_face_intersection(first, hole, allow_native_chart=True)
        self.assertEqual(len(pieces), 2)

        def margin(t):
            return abs(t-center)/width + abs(f(station(t))-5.-v)/height-1.

        left = brentq(margin, center-width, center)
        right = brentq(margin, center, center+width)
        np.testing.assert_allclose(native_endpoints(pieces),
                                   (station(.13), station(left), station(right), station(.92)), atol=3.e-7)
        inside = cad.Vertex(station(center), f(station(center)), 8.*center*(1.-center))
        self.assertGreater(min(piece.distance_to(inside) for piece in pieces), .3)

    def test_b_spline_generator_retains_independent_native_knots_before_and_after_a_hole(self):
        first, _ = faces()
        source = cad.Edge.make_bezier((0., 5., 0.), (3., 5., 4.), (10., 5., 0.))
        curve, _, _ = native_curve(source)
        spline = GeomConvert.CurveToBSplineCurve_s(curve)
        spline.InsertKnot(.23, 1, 1.e-10)
        spline.InsertKnot(.82, 1, 1.e-10)
        second = cad.Face.extrude(make_curve_edge(spline), (0., -6., 0.))
        hole = ellipse_hole(second, (.55, -3.65), math.pi/2., .7, .17)
        result = exact_extruded_face_intersection(first, hole, allow_native_chart=True)
        self.assertEqual(len(result), 4)
        left = brentq(ellipse_margin, .38, .55)
        right = brentq(ellipse_margin, .55, .72)
        np.testing.assert_allclose(native_endpoints(result),
                                   (0., station(.23), station(.23), station(left),
                                    station(right), station(.82), station(.82), 10.), atol=4.e-7)
        self.assertTrue(all(edge.is_valid and not edge.is_closed for edge in result))

    def test_two_weighted_native_charts_define_independent_conic_openings(self):
        weights = (1., 1.2, 1.)
        p = BezierSpan(tuple(cad.Vector(*p) for p in ((0.,2.,0.),(3.,-1.,0.),(10.,4.,0.))),weights)
        q = BezierSpan(tuple(cad.Vector(*p) for p in ((0.,5.,0.),(3.,5.,4.),(10.,5.,0.))),weights)
        a = ellipse_hole(cad.Face.extrude(p.edge(),(0.,0.,6.)),(.23,-1.7),math.pi/2.,.65,.10)
        b = ellipse_hole(cad.Face.extrude(q.edge(),(0.,-6.,0.)),(.68,-3.50),math.pi/2.,.70,.11)

        def world(t):
            numerator = np.asarray(((1.-t)**2, 2.4*t*(1.-t), t*t))
            k = numerator / np.sum(numerator)
            return float(k @ (0.,3.,10.)),float(k @ (2.,-1.,4.)),float(k @ (0.,4.,0.))

        def left_trim(t):
            _,_,z = world(t)
            return ((t-.23)/.10)**2 + ((-z+1.7)/.65)**2 - 1.

        def right_trim(t):
            _,y,_ = world(t)
            return ((t-.68)/.11)**2 + ((y-5.+3.50)/.70)**2 - 1.

        ends = (0.,brentq(left_trim,.12,.23),brentq(left_trim,.23,.34),
                brentq(right_trim,.56,.68),brentq(right_trim,.68,.80),1.)
        result = exact_extruded_face_intersection(a,b,allow_native_chart=True)
        self.assertEqual(len(result),3)
        np.testing.assert_allclose(native_endpoints(result),tuple(world(t)[0] for t in ends),atol=5.e-7)
        for t in (.05,.45,.92):
            point = cad.Vertex(*world(t))
            self.assertLess(min(piece.distance_to(point) for piece in result),3.e-7)
        for t in (.23,.68):
            self.assertGreater(min(piece.distance_to(cad.Vertex(*world(t))) for piece in result),.2)

    def test_new_link_preserves_native_mode_and_legacy_repair_does_not_upgrade(self):
        first, second = faces()
        a = SurfaceBody(first)
        b = SurfaceBody(ellipse_hole(second, (.55, -3.65), math.pi/2., .7, .17))
        link, geometry = make_face_pair_intersection('first', a, None, 0, 'second', b, None, 0, exact_extruded=True)
        self.assertEqual(link['direction_mode'], EXACT_NATIVE_CHART_EXTRUDED_SECTION)
        validate_surface_projection(link)
        self.assertEqual(len(link['section_topology']), 2)
        rebuilt = rebuild_surface_projection(link, a, b, None)
        np.testing.assert_allclose(native_endpoints([edge for _,edge in rebuilt.edges]),
                                   native_endpoints([edge for _,edge in geometry.edges]), atol=1.e-8)
        with self.assertRaises(SketchNativeChartRequired):
            make_face_pair_intersection('first', a, None, 0, 'second', b, None, 0, exact_extruded=True,
                                        preserve_exact_extruded=EXACT_COMPOSED_EXTRUDED_SECTION)
        graph = {'features': [{'kind': 'planar_sketch', 'parameters': {'links': [link]}}]}
        self.assertEqual(_advanced_projection_archive_version({'feature_graph': graph}),
                         EXACT_NATIVE_CHART_EXTRUDED_ARCHIVE)
