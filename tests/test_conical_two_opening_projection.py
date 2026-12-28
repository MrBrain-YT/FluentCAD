"""Two independently witnessed conical apertures constrain nearest and directed points."""
import math
from unittest import TestCase

import build123d as cad

from UI.model.sketch_conical_opening_point import (
    closest_conical_opening_point, closest_conical_two_opening_point, conical_two_opening_support,
)
from UI.model.sketch_conical_ray import forward_conical_opening_point, forward_conical_two_opening_point
from test_conical_opening_ray import horizontal_ray
from test_cylindrical_opening_ray import native_distances
from test_piecewise_cone_closest import cone
from test_planar_patch_surface import _brep
from test_sketch_conical_point_projection import expected_on_cone, offset_on_meridian
from test_sketch_conical_opening_point import opened
from test_sketch_cylindrical_point_projection import polar
from test_spline_projection_openings import with_openings


OPPOSITE = ((.55,1.5,1.2,4.5), (3.7,4.75,1.2,4.5))
VERTICAL = ((.6,1.8,1.2,2.6), (.8,1.9,3.1,4.7))


def face_for(windows, *, slope=.3, angular=(0., math.tau)):
    return with_openings(cone(u=angular, v=(0., 6.), semi=slope), windows)


class ConicalTwoOpeningProjectionTest(TestCase):
    def metric(self, face, source, expected, role):
        before = _brep(face)
        foot = closest_conical_two_opening_point(source,face)
        self.assertEqual(foot.role,role)
        self.assertLess((foot.point-expected).length,2.e-7)
        self.assertAlmostEqual((foot.point-source).length,face.distance_to(cad.Vertex(*source)),delta=2.e-7)
        self.assertEqual(_brep(face),before)

    def ray(self, face, operands, expected, role='interior-interior', *, sector=None):
        source, direction = operands
        foot = forward_conical_two_opening_point(source,direction,face,sector=sector)
        self.assertLess((foot.point-expected).length,2.e-7)
        self.assertEqual(foot.role,role)
        self.assertAlmostEqual(foot.distance,native_distances(face,source,direction)[0],delta=2.e-7)
        self.assertLess(face.distance_to(cad.Vertex(*foot.point)),2.e-7)

    def test_native_loop_order_is_not_window_order_and_area_accounts_for_both(self):
        slope = -.22
        for holes in (VERTICAL,VERTICAL[::-1]):
            face = face_for(holes,slope=slope)
            outer, _, _, full, windows = conical_two_opening_support(face)
            self.assertTrue(full)
            self.assertEqual([(round(w.u0,3),round(w.v0,3)) for w in windows],[(.6,1.2),(.8,3.1)])
            radius = lambda v: 4.+v*math.sin(slope)
            removed = sum((b-a)*(upper-lower)*(radius(upper)+radius(lower))*.5
                          for a,b,lower,upper in VERTICAL)
            self.assertAlmostEqual(outer.area-face.area,removed,delta=1.e-8)

    def test_each_occluded_optimum_matches_the_correct_axially_separated_rim(self):
        for slope in (.3,-.23):
            face = face_for(VERTICAL,slope=slope)
            for v,rim,role in ((2.51,2.6,'inside-opening-last-rim'),(3.21,3.1,'inside-opening-first-rim')):
                with self.subTest(slope=slope,v=v):
                    source = offset_on_meridian(1.25,v,slope,1.6)
                    self.metric(face,source,expected_on_cone(1.25,rim,slope),role)
            self.metric(face,offset_on_meridian(1.25,2.85,slope,1.6),
                        expected_on_cone(1.25,2.85,slope),'inside-interior')

    def test_both_windows_on_one_forward_ray_produce_no_false_rim_hit(self):
        slope = .3
        face = face_for(OPPOSITE,slope=slope)
        operands = horizontal_ray(1.1,3.,slope)
        self.assertEqual(native_distances(face,*operands),[])
        with self.assertRaisesRegex(ValueError,'misses the retained'):
            forward_conical_two_opening_point(*operands,face)
        # Rays can also start from inside the frustum and cross only the
        # farther window; a backward root cannot replace their absent hit.
        source, direction = horizontal_ray(1.1,3.,slope,origin_radius=2.)
        self.assertEqual(native_distances(face,source,direction),[])
        with self.assertRaisesRegex(ValueError,'misses the retained'):
            forward_conical_two_opening_point(source,direction,face)
        # The entry azimuth here lies in the first window, but the exit
        # misses the second window and is legitimately acquired.
        u = .553
        self.ray(face,horizontal_ray(u,3.,slope),expected_on_cone(u+math.pi,3.,slope))

    def test_oblique_ray_can_exit_between_two_axial_openings_and_rim_is_not_hole(self):
        slope = .3
        face = face_for(VERTICAL,slope=slope)
        u = 1.35
        entry = expected_on_cone(u,2.36,slope)
        direction = -polar(1.,u,0.)+cad.Vector(0.,0.,.06)
        distance = 2.*math.hypot(entry.X,entry.Y)/(1.-.06*math.tan(slope))
        goal = entry+direction*distance
        self.ray(face,(entry-direction*3.,direction),goal)
        self.ray(face,horizontal_ray(u,3.1,slope),expected_on_cone(u,3.1,slope),'interior-opening-first-rim')

    def test_flipped_placed_sector_respects_both_windows_and_forward_owner(self):
        slope, u, v = .3, 3.25, 2.7
        windows = ((3.13,3.42,1.2,4.5),(4.02,4.3,1.2,4.5))
        face = face_for(windows,slope=slope,angular=(3.05,6.85))
        source,direction = horizontal_ray(u,v,slope)
        pose = cad.Pos(17.,-41.,27.)*cad.Rot(31.,19.,53.)

        def moved(p):
            return cad.Vertex(*p).moved(pose).center()

        self.ray((-face).moved(pose),(moved(source),moved(source+direction)-moved(source)),
                 moved(expected_on_cone(u+math.pi,v,slope)),sector=True)

    def test_sub_resolution_separators_and_legacy_counts_fail_closed(self):
        source = offset_on_meridian(1.25,2.8,.3,1.2)
        for windows in (((.8,1.5,1.2,2.6),(.8,1.5,2.600001,4.6)),
                        ((.0000007,1.4,1.2,3.5),(5.,math.tau-.0000007,1.2,3.5))):
            with self.subTest(windows=windows),self.assertRaisesRegex(ValueError,'material separator'):
                conical_two_opening_support(face_for(windows))
        with self.assertRaisesRegex(ValueError,'two separate'):
            closest_conical_two_opening_point(source,opened())
        two = face_for(VERTICAL)
        with self.assertRaisesRegex(ValueError,'one strictly internal'):
            closest_conical_opening_point(source,two)
        with self.assertRaisesRegex(ValueError,'one strictly internal'):
            forward_conical_opening_point(*horizontal_ray(1.25,2.8,.3),two)
