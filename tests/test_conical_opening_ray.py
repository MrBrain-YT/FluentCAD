"""First retained transverse conical root, verified against native ray/BREP intersection."""
import math
from unittest import TestCase

import build123d as cad

from UI.model.sketch_conical_ray import forward_conical_opening_point, forward_conical_point
from test_cylindrical_opening_ray import native_distances
from test_planar_patch_surface import _brep
from test_piecewise_cone_closest import cone
from test_sketch_conical_opening_point import opened
from test_sketch_conical_point_projection import expected_on_cone
from test_sketch_cylindrical_point_projection import polar


def horizontal_ray(u, v, slope, origin_radius=10.):
    return polar(origin_radius, u, v*math.cos(slope)), -polar(1., u, 0.)


class ConicalOpeningRayTest(TestCase):
    def check(self, face, ray, expected, role, *, sector=None):
        source, direction = ray
        before = _brep(face)
        result = forward_conical_opening_point(source, direction, face, sector=sector)
        self.assertEqual(result.role, role)
        self.assertLess((expected-result.point).length, 2.e-7)
        self.assertLess((result.point-(source+direction.normalized()*result.distance)).length, 2.e-7)
        self.assertAlmostEqual(result.distance, native_distances(face,source,direction)[0], delta=2.e-7)
        self.assertLess(face.distance_to(cad.Vertex(*result.point)), 2.e-7)
        self.assertEqual(_brep(face), before)
        return result

    def test_entry_through_opening_selects_next_intersection_for_both_slope_signs(self):
        for slope in (.34, -.26):
            face = opened(slope)
            for start_radius in (1.5, 10.):
                with self.subTest(slope=slope, start_radius=start_radius):
                    v, u = 3., 1.25
                    self.check(face,horizontal_ray(u,v,slope,start_radius),expected_on_cone(u+math.pi,v,slope),
                               'interior-interior',sector=False)
            u, v = 2.1, 3.
            self.check(face,horizontal_ray(u,v,slope),expected_on_cone(u,v,slope),'interior-interior')
            u, v = 1.3, .2
            self.check(face,horizontal_ray(u,v,slope),expected_on_cone(u,v,slope),'interior-interior')

    def test_directed_rim_contacts_preserve_entry_for_all_four_sides_and_corners(self):
        slope = .34
        face = opened(slope)
        for u,v,role in ((.8,2.,'opening-start-interior'), (1.8,2.,'opening-end-interior'),
                         (1.3,1.2,'interior-opening-first-rim'), (1.3,4.5,'interior-opening-last-rim'),
                         (.8,4.5,'opening-start-opening-last-rim'), (1.8,1.2,'opening-end-opening-first-rim')):
            with self.subTest(u=u,v=v):
                self.check(face,horizontal_ray(u,v,slope),expected_on_cone(u,v,slope),role)
        # Infinitesimally adjacent material and removal are not the same route.
        for u, v, phase in ((.8-1.e-6,2.,0.), (.8+1.e-6,2.,math.pi), (1.3,4.5-1.e-6,math.pi)):
            self.check(face,horizontal_ray(u,v,slope),expected_on_cone(u+phase,v,slope),'interior-interior')

    def test_rotated_reversed_sector_with_window_and_exit_past_world_seam(self):
        slope, u, v = -.26, 3.25, 2.7
        face = opened(slope,angular=(3.05,6.85),window=(3.13,3.42,1.2,4.5))
        source, direction = horizontal_ray(u,v,slope)
        expected = expected_on_cone(u+math.pi,v,slope)
        pose = cad.Pos(40.,-7.,25.)*cad.Rot(20.,-43.,71.)

        def moved(point):
            return cad.Vertex(*point).moved(pose).center()

        for support in (face,-face):
            self.check(support.moved(pose),(moved(source),moved(source+direction)-moved(source)),
                       moved(expected),'interior-interior',sector=True)

    def test_no_hit_when_both_roots_cross_the_same_opening_or_second_is_outside_sector(self):
        slope, v = .34, 3.
        for face, angle, sector in (
            (opened(slope,window=(.4,4.6,1.2,4.5)),1.,False),
            (opened(slope,angular=(5.4,6.9),window=(5.8,6.7,1.2,4.5)),.05,True),
        ):
            ray = horizontal_ray(angle,v,slope)
            self.assertEqual(native_distances(face,*ray),[])
            with self.assertRaisesRegex(ValueError,'misses the retained'):
                forward_conical_opening_point(*ray,face,sector=sector)

    def test_angled_ray_checks_station_for_each_root_and_never_uses_axial_extension(self):
        slope = math.atan(.3)
        face = opened(slope)
        u = 1.25
        # A known first crossing is inside the hole. At the later crossing
        # the radius has changed along the cone axis, unlike a cylinder.
        first = expected_on_cone(u,2.6,slope)
        direction = -polar(1.,u,0.)+cad.Vector(0.,0.,.14)
        start = first-direction*3.
        slope_z = math.tan(slope)
        d = 2.*math.hypot(first.X,first.Y)/(1.-slope_z*.14)
        next_hit = first+direction*d
        self.check(face,(start,direction),next_hit,'interior-interior')
        direction = -polar(1.,u,0.)+cad.Vector(0.,0.,.9)
        start = first-direction*2.
        self.assertEqual(native_distances(face,start,direction),[])
        with self.assertRaisesRegex(ValueError,'misses the retained'):
            forward_conical_opening_point(start,direction,face)

    def test_guards_remain_distinct_for_legacy_window_trim_and_tangent_or_generator(self):
        slope = .34
        face = opened(slope)
        source,direction = horizontal_ray(1.3,3.,slope)
        with self.assertRaisesRegex(ValueError,'without holes'):
            forward_conical_point(source,direction,face)
        with self.assertRaisesRegex(ValueError,'strictly internal'):
            forward_conical_opening_point(source,direction,cone())
        with self.assertRaisesRegex(ValueError,'reviewed periodic or sector'):
            forward_conical_opening_point(source,direction,face,sector=True)
        radius = 4.+3.*math.sin(slope)
        with self.assertRaisesRegex(ValueError,'tangent or near-tangent'):
            forward_conical_opening_point(cad.Vector(radius,-6.,3.*math.cos(slope)),cad.Vector(0.,1.,0.),face)
        with self.assertRaisesRegex(ValueError,'parallel or nearly parallel'):
            forward_conical_opening_point(source,cad.Vector(math.sin(slope),0.,math.cos(slope)),face)
