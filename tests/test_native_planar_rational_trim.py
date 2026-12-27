"""Certify forward hits on bounded exact weighted planar trim, not tessellation."""
from unittest import TestCase

import build123d as cad

from UI.model.sketch_planar_native_closest import has_native_planar_closest_trim
from UI.model.sketch_planar_native_ray import (
    directed_native_planar_point, native_planar_ray_domain, native_planar_ray_region, parse_native_planar_ray_region,
)
from UI.model.sketch_planar_point_projection import PlanarPointRayMiss


def mixed_face(top, *, openings=()):
    right, left = top.position_at(1.), top.position_at(0.)
    outline = cad.Wire([cad.Edge.make_line(left, (left.X, -4., 0.)),
                        cad.Edge.make_line((left.X, -4., 0.), (right.X, -4., 0.)),
                        cad.Edge.make_line((right.X, -4., 0.), right), top])
    return cad.Face(outline, list(openings))


class NativePlanarRationalTrimTest(TestCase):
    def test_weighted_bend_and_periodic_spline_opening_keep_exact_boundary_hits_in_world(self):
        top = cad.Edge.make_bezier((-5., 2., 0.), (-2., 6., 0.), (1., 4., 0.), (5., 2., 0.),
                                   weights=(1., .7, 1.3, 1.))
        opening = cad.Edge.make_spline([(-.9, 0., 0.), (0., .8, 0.), (.85, .08, 0.), (0., -.9, 0.)],
                                       periodic=True)
        base = mixed_face(top, openings=(cad.Wire([opening]),))
        self.assertFalse(has_native_planar_closest_trim(base))
        record = native_planar_ray_region(base)
        self.assertIn(['BEZIER', False], record['outer'])
        self.assertEqual(record['openings'], [[['BSPLINE', True]]])
        rigid = cad.Pos(18., -23., 12.) * cad.Rot(11., -35., 22.)
        chart = cad.Plane(rigid)
        face = base.moved(rigid)
        unit = (chart.x_dir*.2 - chart.z_dir).normalized()
        expected = parse_native_planar_ray_region(record)
        for local in (cad.Vector(3., 1., 0.), top.position_at(.37), opening.position_at(.41)):
            with self.subTest(local=local):
                source = chart.from_local_coords(local + cad.Vector(-.8, 0., 4.))
                hit = directed_native_planar_point(source, unit, face, expected=expected)
                self.assertLess((hit-chart.from_local_coords(local)).length, 2.e-8)
                self.assertLess(face.distance_to(cad.Vertex(*hit)), 2.e-8)
        with self.assertRaisesRegex(PlanarPointRayMiss, 'misses the material'):
            directed_native_planar_point(chart.from_local_coords((-.8, 0., 4.)), unit, face, expected=expected)

    def test_outside_the_certified_spline_degree_is_rejected_before_projection(self):
        over_degree = cad.Edge.make_bezier(*(cad.Vector(-5.+i, 2.+.3*i*(10-i)/25., 0.) for i in range(11)))
        face = mixed_face(over_degree)
        self.assertTrue(face.is_valid)
        with self.assertRaisesRegex(ValueError, 'degree, pole or weight limits'):
            native_planar_ray_domain(face)
        with self.assertRaisesRegex(ValueError, 'degree, pole or weight limits'):
            directed_native_planar_point(cad.Vector(3., 0., 4.), cad.Vector(0., 0., -1.), face)
