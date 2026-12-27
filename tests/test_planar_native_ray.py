"""A finite mixed native planar boundary and openings must not clamp rays."""
from unittest import TestCase

import build123d as cad

from UI.model.sketch_planar_native_ray import directed_native_planar_point, native_planar_ray_domain
from UI.model.sketch_planar_point_projection import PlanarPointRayMiss


def capsule(*centers):
    outside = cad.SlotOverall(12., 6.).face().outer_wire()
    holes = [cad.Wire.make_circle(.75, cad.Plane((x, y, 0.))) for x, y in centers]
    return cad.Face(outside, holes)


class NativePlanarRayTest(TestCase):
    def test_mixed_line_arc_boundary_and_hole_rim_follow_an_oblique_world_ray(self):
        original = capsule((1., 0.))
        pose = cad.Pos(23., -18., 9.) * cad.Rot(-21., 35., 17.)
        frame = cad.Plane(pose)
        moved = original.moved(pose)
        domain = native_planar_ray_domain(moved)
        self.assertEqual({name for name, _ in domain.outer}, {'LINE', 'CIRCLE'})
        self.assertEqual(domain.openings, ((('CIRCLE', True),),))
        ray = (frame.x_dir*.25 - frame.z_dir).normalized()
        for x in (-5.5, .25, 1.75, 4.9):
            with self.subTest(x=x):
                hit = directed_native_planar_point(frame.from_local_coords((x-1., 0., 4.)), ray, moved)
                self.assertLess((hit-frame.from_local_coords((x, 0., 0.))).length, 2.e-8)
        for x in (1., 6.5, -6.5):
            with self.subTest(x=x), self.assertRaisesRegex(PlanarPointRayMiss, 'misses the material'):
                directed_native_planar_point(frame.from_local_coords((x-1., 0., 4.)), ray, moved)

    def test_periodic_wire_order_is_not_a_topology_change_but_opening_removal_is(self):
        first = capsule((-2., 0.), (2., 0.))
        reordered = capsule((2., 0.), (-2., 0.))
        domain = native_planar_ray_domain(first)
        signature = domain.outer, domain.openings
        point = cad.Vector(0., -1., 2.)
        direction = cad.Vector(0., 0., -1.)
        self.assertEqual(directed_native_planar_point(point, direction, reordered, expected=signature),
                         cad.Vector(0., -1., 0.))
        with self.assertRaisesRegex(ValueError, 'changed.*trim topology'):
            directed_native_planar_point(point, direction, capsule((2., 0.)), expected=signature)

    def test_rejects_a_cylindrical_face_and_a_ray_aimed_away_or_parallel(self):
        wall, = (face for face in cad.Solid.make_cylinder(2., 4.).faces()
                 if face.geom_type == cad.GeomType.CYLINDER)
        with self.assertRaisesRegex(ValueError, 'valid finite planar face'):
            native_planar_ray_domain(wall)
        point = cad.Vector(0., 0., 2.)
        with self.assertRaisesRegex(PlanarPointRayMiss, 'does not reach'):
            directed_native_planar_point(point, cad.Vector(0., 0., 1.), capsule())
        with self.assertRaisesRegex(PlanarPointRayMiss, 'parallel'):
            directed_native_planar_point(point, cad.Vector(1., 0., 0.), capsule())
