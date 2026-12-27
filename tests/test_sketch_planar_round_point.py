"""Orthogonal and finite forward-ray projections on certified circular planes."""
import math
from unittest import TestCase

import build123d as cad
from OCP.TopoDS import TopoDS

from UI.model.sketch_planar_round_point import (
    PlanarRoundPointRegion, closest_planar_round_point, directed_planar_round_point,
)


def round_plane(frame=cad.Plane.XY, outer=9., inner=None, inner_offset=0.):
    loop = cad.Wire.make_circle(outer, frame)
    if inner is None:
        return cad.Face(loop)
    hole_frame = cad.Plane(frame.from_local_coords((inner_offset, 0., 0.)), x_dir=frame.x_dir, z_dir=frame.z_dir)
    return cad.Face(loop, [cad.Wire.make_circle(inner, hole_frame)])


class PlanarRoundPointTest(TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((actual - expected).length, 2.e-8)

    def test_disk_interior_center_and_outer_clamp_are_exact_on_tilted_reversed_face(self):
        frame = cad.Plane(origin=(31., -13., 7.), x_dir=(1., -1., 0.), z_dir=(1., 1., -2.))
        face = round_plane(frame, 10.)
        for side in (face, cad.Face(TopoDS.Face_s(face.wrapped.Reversed()))):
            for source, target, region, distance in (
                ((0., 0., 24.), (0., 0., 0.), 'interior', 24.),
                ((3., 4., -12.), (3., 4., 0.), 'interior', 12.),
                ((12., -16., 3.), (6., -8., 0.), 'outer-rim', math.sqrt(109.)),
                ((-13., 0., 0.), (-10., 0., 0.), 'outer-rim', 3.),
            ):
                with self.subTest(source=source, role=region):
                    start = frame.from_local_coords(source)
                    foot = closest_planar_round_point(start, side)
                    self.assert_point(foot.point, frame.from_local_coords(target))
                    self.assertEqual(foot.role, region)
                    self.assertAlmostEqual((start-foot.point).length, distance, places=8)

    def test_ring_clamps_to_both_rims_but_never_chooses_one_point_of_an_axial_tie(self):
        frame = cad.Plane(origin=(-8., 2., 19.), x_dir=(0., 1., 0.), z_dir=(1., 0., 1.))
        face = round_plane(frame, 10., 4.)
        cases = (
            ((.6, -.8, -8.), (2.4, -3.2, 0.), 'inner-rim'),
            ((3., 4., 2.), (3., 4., 0.), 'interior'),
            ((-9., 12., -7.), (-6., 8., 0.), 'outer-rim'),
        )
        for side in (face, cad.Face(TopoDS.Face_s(face.wrapped.Reversed()))):
            for source, target, role in cases:
                foot = closest_planar_round_point(frame.from_local_coords(source), side)
                self.assert_point(foot.point, frame.from_local_coords(target))
                self.assertEqual(foot.role, role)
            for axial in (-25., 0., 19.):
                with self.assertRaisesRegex(ValueError, 'ambiguous on the axis'):
                    closest_planar_round_point(frame.origin + frame.z_dir*axial, side)
            # Direction is genuinely nonzero here, so no choice by edge ordering.
            close = closest_planar_round_point(frame.from_local_coords((-.00001, 0., 1.)), side)
            self.assert_point(close.point, frame.from_local_coords((-4., 0., 0.)))

    def test_forward_ray_keeps_exact_disk_or_ring_material_hit_and_never_clamps_a_miss(self):
        frame = cad.Plane(origin=(3., 12., -5.), x_dir=(0., 1., 0.), z_dir=(2., 0., 1.))
        disk, ring = round_plane(frame, 10.), round_plane(frame, 10., 4.)
        direction = (frame.x_dir*.2-frame.z_dir).normalized()
        for body, local in ((disk, (0., 0., 0.)), (ring, (9., 0., 0.)), (ring, (4., 0., 0.)),
                            (ring, (10., 0., 0.)), (ring, (6., 0., 0.))):
            hit = frame.from_local_coords(local)
            actual = directed_planar_round_point(hit-direction*17., direction, body)
            self.assert_point(actual, hit)
        for radius in (0., 3.9, 10.1):
            target = frame.from_local_coords((radius, 0., 0.))
            start = target-direction*17.
            with self.subTest(missed_radius=radius):
                with self.assertRaisesRegex(ValueError, 'misses the material'):
                    directed_planar_round_point(start, direction, ring)
                self.assertGreater((closest_planar_round_point(start, disk).point-target).length, .01)
        touch = frame.from_local_coords((6., 0., 0.))
        self.assert_point(directed_planar_round_point(touch, direction, ring), touch)
        with self.assertRaisesRegex(ValueError, 'does not reach'):
            directed_planar_round_point(touch+direction*2., direction, ring)
        with self.assertRaisesRegex(ValueError, 'parallel'):
            directed_planar_round_point(touch, frame.y_dir, ring)
        with self.assertRaisesRegex(ValueError, 'nonzero world'):
            directed_planar_round_point(touch, frame.z_dir*3., ring)

    def test_native_domain_rejects_nonconcentric_elliptical_polygonal_and_nonplanar_faces(self):
        ellipse = cad.Face(cad.Wire.make_ellipse(10., 9.))
        for face in (round_plane(inner=2., inner_offset=.1), ellipse, cad.Face.make_rect(10., 10.),
                     next(item for item in cad.Solid.make_cylinder(10., 6.).faces()
                          if item.geom_type == cad.GeomType.CYLINDER)):
            with self.subTest(face=face), self.assertRaisesRegex(ValueError, 'circular|concentric'):
                PlanarRoundPointRegion.from_face(face)
        disk = round_plane()
        with self.assertRaisesRegex(ValueError, 'finite standalone'):
            closest_planar_round_point(cad.Vector(float('inf'), 0., 0.), disk)
        with self.assertRaisesRegex(ValueError, 'certified disk or ring projection range'):
            closest_planar_round_point(cad.Vector(0., 0., 150000.), disk)
        with self.assertRaisesRegex(ValueError, 'finite point'):
            directed_planar_round_point(cad.Vector(0., 0., float('nan')), cad.Vector(0., 0., -1.), disk)

    def test_match_real_circular_cut_of_spherical_cap_without_substituting_curved_skin(self):
        frame = cad.Plane(origin=(4., -7., 8.), x_dir=(1., 0., 0.), z_dir=(0., 1., 1.))
        cap = cad.Solid.make_sphere(13., frame, 20., 90.)
        plate = next(face for face in cap.faces() if face.geom_type == cad.GeomType.PLANE)
        source = frame.origin + frame.z_dir*3.
        cut = frame.origin + frame.z_dir*(13.*math.sin(math.radians(20.)))
        self.assert_point(closest_planar_round_point(source, plate).point, cut)
        self.assert_point(directed_planar_round_point(source, frame.z_dir, plate), cut)
        self.assertGreater((frame.origin+frame.z_dir*13.-cut).length, 8.)
