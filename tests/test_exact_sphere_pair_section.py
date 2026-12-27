"""Analytic sections of native sphere skins, independently checked in world coordinates."""
import math
from unittest import TestCase

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.TopoDS import TopoDS

from UI.model.exact_sphere_pair_section import exact_sphere_pair_section


def latitude(z, radius=5.):
    return math.degrees(math.asin(z/radius))


def skin(center, *, radius=5., axis=(0., 0., 1.), x_axis=(1., 0., 0.), span=(-90., 90.), turn=360.):
    solid = cad.Solid.make_sphere(radius, cad.Plane(center, x_dir=x_axis, z_dir=axis), *span, turn)
    face, = [face for face in solid.faces() if face.geom_type == cad.GeomType.SPHERE]
    return face


def reverse(face):
    return cad.Face(TopoDS.Face_s(face.wrapped.Reversed()))


class SpherePairSectionTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((cad.Vector(actual)-cad.Vector(expect)).length, 2.e-8)

    def test_unequal_spheres_on_a_tilted_baseline_keep_the_native_circle_and_directed_start(self):
        a = cad.Vector(12., -9., 7.)
        direction = cad.Vector(2., 3., 6.).normalized()
        b = a + 8.*direction
        first, second = skin(a, radius=9.), skin(b, radius=7.)
        along = (9.**2-7.**2+8.**2)/(2.*8.)
        radius = math.sqrt(9.**2-along**2)
        center = a+along*direction
        anchor, (arc,) = exact_sphere_pair_section(first, second, direction_axis='x')
        self.assertEqual(anchor, 'x')
        self.assertTrue(arc.edge.is_closed)
        self.assertIsNone(arc.start_role)
        self.assertIsNone(arc.end_role)
        axis_x = cad.Vector(1., 0., 0.)-direction*direction.X
        self.assert_point(arc.edge.position_at(0.), center + radius*axis_x.normalized())
        native = BRepAdaptor_Curve(arc.edge.wrapped).Circle()
        self.assert_point(native.Location().Coord(), center)
        self.assert_point(native.Axis().Direction().Coord(), direction)
        self.assertAlmostEqual(native.Radius(), radius, places=10)
        other, (reversed_arc,) = exact_sphere_pair_section(reverse(first), reverse(second), direction_axis=anchor)
        self.assertEqual(other, anchor)
        for t in (0., .17, .41, .67, .92):
            point = arc.edge.position_at(t)
            self.assert_point(reversed_arc.edge.position_at(t), point)
            self.assertAlmostEqual((point-a).length, 9., places=9)
            self.assertAlmostEqual((point-b).length, 7., places=9)
            self.assertAlmostEqual((point-center).dot(direction), 0., places=10)

    def test_finite_orthogonal_bands_yield_four_arcs_owned_by_both_faces(self):
        a = skin((0., 0., 0.), axis=(1., 0., 0.), x_axis=(0., 1., 0.),
                 span=(latitude(-2.8), latitude(2.8)))
        b = skin((0., 0., 6.), axis=(0., 1., 0.), x_axis=(1., 0., 0.),
                 span=(latitude(-3.9), latitude(3.9)))
        _, arcs = exact_sphere_pair_section(a, b, direction_axis='z')
        self.assertEqual(len(arcs), 4)
        roles = []
        middle_signs = set()
        expected_length = 4.*(math.asin(3.9/4.)-math.acos(2.8/4.))
        for arc in arcs:
            self.assertFalse(arc.edge.is_closed)
            self.assertAlmostEqual(arc.edge.length, expected_length, places=9)
            middle = arc.edge.position_at(.5)
            middle_signs.add((middle.X > 0., middle.Y > 0.))
            roles.extend((arc.start_role, arc.end_role))
            for t, role in ((0., arc.start_role), (1., arc.end_role)):
                point = arc.edge.position_at(t)
                owner, bound, _ = role.split('-')
                actual, trim = (point.X, 2.8) if owner == 'first' else (point.Y, 3.9)
                self.assertAlmostEqual(actual, trim if bound == 'upper' else -trim, places=9)
            for t in (.11, .33, .77, .98):
                point = arc.edge.position_at(t)
                self.assertAlmostEqual(point.Z, 3.)
                self.assertAlmostEqual(math.hypot(point.X, point.Y), 4., places=9)
                self.assertLess(abs(point.X), 2.8)
                self.assertLess(abs(point.Y), 3.9)
        self.assertEqual(len(middle_signs), 4)
        self.assertEqual(len(set(roles)), 8)

    def test_cap_arc_across_seam_is_one_exact_piece_and_anchor_replay_preserves_direction(self):
        cap = skin((0., 0., 0.), axis=(1., 0., 0.), x_axis=(0., 1., 0.), span=(latitude(2.), 90.))
        whole = skin((0., 0., 6.))
        anchor, (arc,) = exact_sphere_pair_section(cap, whole, direction_axis='z')
        self.assertEqual(anchor, 'z')
        self.assertEqual((arc.start_role, arc.end_role), ('first-lower-rising', 'first-lower-falling'))
        self.assertAlmostEqual(arc.edge.length, 8.*math.acos(.5), places=9)
        self.assert_point(arc.edge.position_at(0.), (2., -math.sqrt(12.), 3.))
        self.assert_point(arc.edge.position_at(.5), (4., 0., 3.))
        self.assert_point(arc.edge.position_at(1.), (2., math.sqrt(12.), 3.))
        normal = cad.Axis((0., 0., 0.), (1., 2., 3.))
        offset = cad.Vector(4., -2., 8.)

        def move(item):
            return item.rotate(normal, 36.).translate(offset)

        _, (moved,) = exact_sphere_pair_section(move(cap), move(whole), direction_axis=anchor)
        self.assertEqual((moved.start_role, moved.end_role), (arc.start_role, arc.end_role))
        for t in (0., .29, .72, 1.):
            self.assert_point(moved.edge.position_at(t), move(cad.Vertex(*arc.edge.position_at(t))).center())

    def test_non_interacting_band_can_keep_whole_circle_without_creating_rim_vertices(self):
        a = skin((0., 0., 0.), span=(latitude(2.), latitude(4.)))
        b = skin((0., 0., 6.), span=(-90., latitude(-1.)))
        _, (arc,) = exact_sphere_pair_section(a, b)
        self.assertTrue(arc.edge.is_closed)
        self.assertEqual((arc.start_role, arc.end_role), (None, None))
        self.assertAlmostEqual(arc.edge.length, 8.*math.pi, places=9)

    def test_rejects_non_crossing_surfaces_and_empty_native_trim(self):
        first = skin((0., 0., 0.))
        for second in (skin((0., 0., 0.)), skin((0., 0., 10.)),
                       skin((0., 0., 14.)), skin((0., 0., 2.), radius=3.), skin((0., 0., 1.), radius=2.)):
            with self.subTest(second=second), self.assertRaisesRegex(ValueError, 'cross away from tangency'):
                exact_sphere_pair_section(first, second)
        cap = skin((0., 0., 0.), span=(latitude(3.4), 90.))
        with self.assertRaisesRegex(ValueError, 'no shared circular curve'):
            exact_sphere_pair_section(cap, skin((0., 0., 6.)))
        with self.assertRaisesRegex(ValueError, 'direction is no longer well defined'):
            exact_sphere_pair_section(first, skin((6., 0., 0.)), direction_axis='x')

    def test_disjoint_caps_are_empty_even_when_each_intersects_untrimmed_circle(self):
        positive = skin((0., 0., 0.), axis=(1., 0., 0.), x_axis=(0., 1., 0.), span=(latitude(1.7), 90.))
        negative = skin((0., 0., 6.), axis=(1., 0., 0.), x_axis=(0., 1., 0.), span=(-90., latitude(-1.7)))
        _, positive_arc = exact_sphere_pair_section(positive, skin((0., 0., 6.)))
        _, negative_arc = exact_sphere_pair_section(skin((0., 0., 0.)), negative)
        self.assertEqual(len(positive_arc), 1)
        self.assertEqual(len(negative_arc), 1)
        with self.assertRaisesRegex(ValueError, 'no shared circular curve'):
            exact_sphere_pair_section(positive, negative)

    def test_reversing_face_order_keeps_locus_but_reverses_directed_circle_normal_and_roles(self):
        first = skin((0., 0., 0.), axis=(1., 0., 0.), x_axis=(0., 1., 0.), span=(latitude(2.), 90.))
        second = skin((0., 0., 6.))
        _, (arc,) = exact_sphere_pair_section(first, second, direction_axis='z')
        _, (other,) = exact_sphere_pair_section(second, first, direction_axis='x')
        self.assertEqual((other.start_role, other.end_role), ('second-lower-rising', 'second-lower-falling'))
        for fraction in (0., .12, .5, .76, 1.):
            self.assert_point(arc.edge.position_at(fraction), other.edge.position_at(1.-fraction))
        with self.assertRaisesRegex(ValueError, 'direction is no longer well defined'):
            exact_sphere_pair_section(first, second, direction_axis=[])

    def test_refuses_near_coincident_rim_events_and_tangent_or_shared_latitude(self):
        whole = skin((0., 0., 6.))
        aligned = skin((0., 0., 0.), span=(latitude(3.), 90.))
        tangent = skin((0., 0., 0.), axis=(1., 0., 0.), x_axis=(0., 1., 0.), span=(latitude(4.), 90.))
        for face in (aligned, tangent):
            with self.subTest(face=face), self.assertRaisesRegex(ValueError, 'ambiguous latitude boundary'):
                exact_sphere_pair_section(face, whole)
        near_a = skin((0., 0., 0.), axis=(1., 0., 0.), x_axis=(0., 1., 0.), span=(latitude(.5), 90.))
        near_b = skin((0., 0., 6.), axis=(1., 0., 0.), x_axis=(0., 1., 0.), span=(latitude(.50000002), 90.))
        with self.assertRaisesRegex(ValueError, 'ambiguous latitude boundary'):
            exact_sphere_pair_section(near_a, near_b)
        with self.assertRaisesRegex(ValueError, 'complete spherical face'):
            exact_sphere_pair_section(skin((0., 0., 0.), turn=85.), whole)
