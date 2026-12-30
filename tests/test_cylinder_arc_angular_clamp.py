"""Directed exact nearest circular arcs across real cylinder sector boundaries."""
import math
from unittest import TestCase

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.sketch_trimmed_round_closest import (
    closest_angular_clamped_cylinder_arc, closest_circle_on_radial_patch,
)
from test_round_guide_path_sweep import cylinder


def sector(angle=120., turn=0.):
    solid = cad.Solid.make_cylinder(5., 8., angle=angle).rotate(cad.Axis.Z, turn)
    return next(face for face in solid.faces() if face.geom_type == cad.GeomType.CYLINDER)


def arc(start, end, *, height=3., radius=7.):
    return cad.Edge.make_circle(radius, plane=cad.Plane((0., 0., height)),
                                start_angle=start, end_angle=end)


def sample(angle, height, radius=5.):
    return cad.Vector(radius * math.cos(math.radians(angle)), radius * math.sin(math.radians(angle)), height)


class CylinderArcAngularClampTest(TestCase):
    def assert_directed_curve(self, result, start, end, height, pose=cad.Location()):
        self.assertTrue(result.is_valid)
        self.assertEqual(result.geom_type, cad.GeomType.CIRCLE)
        self.assertFalse(result.is_closed)
        self.assertAlmostEqual(result.length, 5. * math.radians(abs(end - start)), places=7)
        native = BRepAdaptor_Curve(result.wrapped).Circle()
        self.assertAlmostEqual(native.Radius(), 5., places=8)
        center = cad.Vertex(0., 0., height).moved(pose).center()
        self.assertLess((cad.Vector(native.Location().Coord()) - center).length, 2.e-7)
        for t in (0., .17, .39, .5, .76, .9, 1.):
            expected = cad.Vertex(*sample(start + (end - start) * t, height)).moved(pose).center()
            self.assertLess((result.position_at(t) - expected).length, 2.e-7)

    def assert_true_nearest(self, source, face, result):
        # A separate native distance solve on the full selected BRep face.
        for t in (0., .06, .16, .29, .41, .56, .71, .86, .96, 1.):
            point = cad.Vertex(*source.position_at(t))
            self.assertAlmostEqual(result.distance_to(point), face.distance_to(point), delta=2.e-6)
        for t in (0., .12, .37, .64, .89, 1.):
            self.assertLess(face.distance_to(cad.Vertex(*result.position_at(t))), 2.e-7)

    def test_entering_sector_retains_exact_first_generator_and_upper_rim_corner(self):
        target, source = sector(), arc(-40., 65., height=10.)
        with self.assertRaisesRegex(ValueError, 'selected face boundary'):
            closest_circle_on_radial_patch(source, target)
        path = closest_angular_clamped_cylinder_arc(source, target)
        self.assertEqual(path.angular_ends, ('lower', None))
        self.assertEqual(path.axial_rim, 'upper')
        self.assert_directed_curve(path.edge, 0., 65., 8.)
        self.assert_true_nearest(source, target, path.edge)

    def test_leaving_sector_reverse_order_and_pressure_on_lower_height(self):
        target, source = sector(), arc(75., 155., height=-3.).reversed()
        path = closest_angular_clamped_cylinder_arc(source, target)
        self.assertEqual(path.angular_ends, ('upper', None))
        self.assertEqual(path.axial_rim, 'lower')
        self.assert_directed_curve(path.edge, 120., 75., 0.)
        self.assert_true_nearest(source, target, path.edge)

    def test_major_arc_maps_to_both_angular_boundaries_through_periodic_seam(self):
        target, source = sector(250., turn=305.), arc(280., 575.)
        path = closest_angular_clamped_cylinder_arc(source, target)
        self.assertEqual(path.angular_ends, ('lower', 'upper'))
        self.assertIsNone(path.axial_rim)
        self.assert_directed_curve(path.edge, 305., 555., 3.)
        self.assert_true_nearest(source, target, path.edge)

    def test_rigid_world_rotation_and_negative_source_orientation_preserve_metric(self):
        pose = cad.Pos(22., -7., 13.) * cad.Rot(-13., 23., 67.)
        target = sector(120., turn=320.).moved(pose)
        source = arc(295., 410., height=4.).reversed().moved(pose)
        path = closest_angular_clamped_cylinder_arc(source, target)
        self.assertEqual(path.angular_ends, (None, 'lower'))
        self.assertIsNone(path.axial_rim)
        self.assert_directed_curve(path.edge, 410., 320., 4., pose=pose)
        self.assert_true_nearest(source, target, path.edge)

    def test_bisector_hit_interior_terminal_or_reverse_never_chooses_a_side(self):
        target = sector()
        invalid = (arc(35., 270.), arc(30., 240.), arc(30., 240.).reversed(), arc(240., 360.))
        for source in invalid:
            with self.subTest(length=source.length), self.assertRaisesRegex(ValueError, 'ambiguous between'):
                closest_angular_clamped_cylinder_arc(source, target)

    def test_non_curve_and_off_scope_inputs_do_not_create_a_link_candidate(self):
        target = sector()
        for source, face, clue in (
            (arc(-55., -20.), target, 'projects to a point'),
            (arc(20., 80.), target, 'ordinary radial projection'),
            (arc(-20., 75.).moved(cad.Pos(1., 0., 0.)), target, 'share the rotation axis'),
            (arc(-20., 75.), sector(360.), 'open cylindrical sector'),
            (arc(0., 360.), target, 'open circular arc'),
            (cad.Edge.make_line((7., 0., 3.), (0., 7., 3.)), target, 'open circular arc'),
            (arc(-20., 75.), cylinder((0., math.pi / 2.), (0., 8.), holes=((.8, 4., .3),)), 'without holes'),
        ):
            with self.subTest(clue=clue), self.assertRaisesRegex(ValueError, clue):
                closest_angular_clamped_cylinder_arc(source, face)
