"""Metric witness coverage for a genuinely trimmed conical BREP."""
import math
from unittest import TestCase

import build123d as cad

from UI.model.sketch_conical_opening_point import closest_conical_opening_point, conical_opening_support
from UI.model.sketch_conical_point_projection import closest_conical_point
from test_piecewise_cone_closest import cone
from test_planar_patch_surface import _brep
from test_sketch_conical_point_projection import expected_on_cone, offset_on_meridian
from test_sketch_cylindrical_point_projection import polar
from test_spline_projection_openings import with_openings


def opened(slope=.34, *, angular=(0., math.tau), window=(.8,1.8,1.2,4.5)):
    return with_openings(cone(u=angular, v=(0., 6.), semi=slope), (window,))


class ConicalOpeningPointTest(TestCase):
    def check_foot(self, face, source, point, role):
        before = _brep(face)
        result = closest_conical_opening_point(source, face)
        self.assertEqual(result.role, role)
        self.assertLess((result.point-point).length, 2.e-7)
        vertex = cad.Vertex(*source)
        self.assertLess(abs(face.distance_to(vertex) - (result.point-source).length), 2.e-7)
        self.assertLess(face.distance_to(cad.Vertex(*result.point)), 2.e-7)
        self.assertEqual(_brep(face), before)

    def test_angular_sides_have_their_own_generator_station_for_both_slope_signs(self):
        for slope in (.34, -.26):
            face = opened(slope)
            for u, side, tag in ((.86,.8,'opening-start-interior'), (1.74,1.8,'opening-end-interior')):
                with self.subTest(slope=slope, side=side):
                    source = offset_on_meridian(u, 2.8, slope, 1.7)
                    radius = math.hypot(source.X, source.Y)
                    station = (radius * math.cos(u-side)-4.) * math.sin(slope) + source.Z * math.cos(slope)
                    self.assertGreater(abs(station-2.8), .001)
                    self.check_foot(face, source, expected_on_cone(side,station,slope), tag)
                    uncut, *_ = conical_opening_support(face)
                    ordinary = closest_conical_point(source, uncut)
                    self.assertAlmostEqual((ordinary.point-expected_on_cone(u,2.8,slope)).length, 0., delta=2.e-7)
                    self.assertGreater(face.distance_to(cad.Vertex(*ordinary.point)), .15)

    def test_circular_rims_keep_azimuth_and_directly_verify_both_positive_radii(self):
        slope = .34
        face = opened(slope)
        for station, rim, role in ((1.31,1.2,'inside-opening-first-rim'), (4.36,4.5,'inside-opening-last-rim')):
            source = offset_on_meridian(1.25, station, slope, 2.)
            expected = expected_on_cone(1.25, rim, slope)
            self.check_foot(face, source, expected, role)

    def test_untrimmed_optimum_survives_retained_area_and_exact_hole_corner_is_named(self):
        slope = .34
        face = opened(slope)
        for u,v,role in ((.55,2.8,'inside-interior'), (.8,1.2,'opening-start-opening-first-rim'),
                         (1.8,4.5,'opening-end-opening-last-rim'), (1.3,4.5,'inside-opening-last-rim'),
                         (.8,2.4,'opening-start-interior'), (3.2,6.4,'inside-last-rim')):
            with self.subTest(u=u,v=v):
                self.check_foot(face, offset_on_meridian(u,v,slope,1.3),
                                expected_on_cone(u,min(6.,v),slope), role)

    def test_crossing_azimuth_wrap_rigid_pose_and_surface_reversal_keep_hole_side(self):
        slope = .26
        face = opened(slope, angular=(5.45,7.2), window=(5.9,6.7,1.0,4.6))
        u, side = .35, 6.7
        source = offset_on_meridian(u, 3., slope, 1.1)
        radial = math.hypot(source.X, source.Y)
        station = (radial * math.cos(u-side) - 4.) * math.sin(slope) + source.Z * math.cos(slope)
        point = expected_on_cone(side, station, slope)
        pose = cad.Pos(31., -16., 27.) * cad.Rot(17., 31., -52.)

        def moved(vector):
            return cad.Vertex(*vector).moved(pose).center()

        self.check_foot((-face).moved(pose), moved(source), moved(point), 'opening-end-interior')

    def test_distinct_side_and_rim_ties_are_rejected_not_picked_by_wire_order(self):
        slope = .31
        for window, source in (
            ((1.18,1.42,1.,5.), offset_on_meridian(1.3,3.,slope,1.)),
            ((.45,2.3,2.6,2.8), offset_on_meridian(1.3,2.7,slope,1.)),
        ):
            with self.subTest(window=window):
                for face in (opened(slope, window=window), -opened(slope, window=window)):
                    with self.assertRaisesRegex(ValueError, 'ambiguous between distinct conical opening boundaries'):
                        closest_conical_opening_point(source, face)

    def test_invalid_openings_and_existing_unholed_mode_never_snap_approximately(self):
        source = polar(6., 1.3, 2.)
        base = cone(u=(0., math.tau), v=(0., 6.), semi=.34)
        unsupported = (
            base,
            cone(u=(0., math.tau), holes=((.8,2.5,.15),)),
            with_openings(base, ((.8,1.4,1.2,2.), (2.,2.5,2.5,4.5))),
            cad.Face.make_rect(10.,10.),
        )
        for face in unsupported:
            with self.subTest(kind=face.geom_type, holes=len(face.inner_wires())):
                with self.assertRaisesRegex(ValueError, 'one strictly internal'):
                    closest_conical_opening_point(source, face)
        with self.assertRaisesRegex(ValueError, 'without holes'):
            closest_conical_point(source, opened())
        with self.assertRaisesRegex(ValueError, 'cone axis'):
            closest_conical_opening_point(cad.Vector(0.,0.,2.), opened())
