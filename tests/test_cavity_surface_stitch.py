"""Closed nested surface groups become one exact solid with empty cavities."""

import math
import unittest

import build123d as cad

from UI.model.cavity_surface_stitch import stitch_native_cavity_solid
from UI.model.manifold_surface_stitch import stitch_native_manifold_solid
from UI.model.surface_body import SurfaceBody
from test_round_face_modifications import _brep


def surfaces(*solids):
    return tuple(SurfaceBody(face) for solid in solids for face in solid.faces())


def fixture():
    outer=cad.Box(20.,16.,12.)
    left=cad.Box(3.,4.,5.).moved(cad.Pos(-4.,0.,0.))
    right=cad.Box(4.,5.,6.).moved(cad.Pos(4.,0.,0.))
    return outer,left,right


class CavitySurfaceStitchTest(unittest.TestCase):
    def test_two_empty_cavities_in_one_solid_are_not_separate_material_bodies(self):
        outer,left,right=fixture()
        inputs=surfaces(left,outer,right)
        before=tuple(_brep(item.face) for item in inputs)
        solid=stitch_native_cavity_solid(inputs)
        self.assertTrue(solid.is_valid)
        self.assertEqual(len(solid.solids()),1)
        self.assertEqual(len(solid.shells()),3)
        self.assertEqual(len(solid.faces()),18)
        self.assertAlmostEqual(solid.volume,20*16*12-3*4*5-4*5*6,places=7)
        self.assertTrue(solid.is_inside((0.,0.,0.)))
        self.assertFalse(solid.is_inside((-4.,0.,0.)))
        self.assertFalse(solid.is_inside((4.,0.,0.)))
        self.assertFalse(solid.is_inside((20.,0.,0.)))
        self.assertEqual(tuple(_brep(item.face) for item in inputs),before)
        with self.assertRaisesRegex(ValueError,'one closed manifold'):
            stitch_native_manifold_solid(inputs)

    def test_mixed_native_periodic_cavity_and_planar_stock_with_rigid_pose(self):
        outer,left,_=fixture()
        sphere=cad.Sphere(1.2).moved(cad.Pos(4.,0.,0.))
        native=surfaces(sphere,left,outer)
        try:
            solid=stitch_native_cavity_solid(native)
        except ValueError:
            # Kernel may put periodic faces into a shell after enclosing
            # sewing; the fallback does not rebuild or approximate them.
            self.fail('Closed native round cavity unexpectedly failed validation.')
        expected=20*16*12-3*4*5-4./3.*math.pi*1.2**3
        self.assertAlmostEqual(solid.volume,expected,places=6)
        pose=cad.Location((13.,2.,-7.),(21.,-35.,49.))
        transformed=tuple(SurfaceBody(item.face.moved(pose)) for item in reversed(native))
        rotated=stitch_native_cavity_solid(transformed)
        self.assertAlmostEqual(rotated.volume,expected,places=6)
        self.assertEqual(len(rotated.shells()),3)
        self.assertFalse(rotated.is_inside(cad.Vertex(4.,0.,0.).moved(pose).center()))
        self.assertTrue(rotated.is_inside(cad.Vertex(0.,0.,0.).moved(pose).center()))

    def test_overlapping_touching_nested_or_exterior_components_fail_closed(self):
        outer,left,_=fixture()
        cases=(
            ((outer,cad.Box(2.,2.,2.).moved(cad.Pos(14.,0.,0.))),'containing every cavity'),
            ((outer,cad.Box(4.,4.,4.).moved(cad.Pos(9.,0.,0.))),'touch|cross|clearance'),
            ((outer,left,cad.Box(2.,2.,2.).moved(cad.Pos(-4.,0.,0.))),'cannot contain another'),
            ((outer,left,cad.Box(3.,4.,5.).moved(cad.Pos(-1.1,0.,0.))),'touch|cross|clearance'),
        )
        for bodies,error in cases:
            with self.subTest(error=error):
                with self.assertRaisesRegex(ValueError,error):
                    stitch_native_cavity_solid(surfaces(*bodies))

    def test_missing_faces_or_duplicate_shell_are_rejected(self):
        outer,left,_=fixture()
        records=surfaces(outer,left)
        with self.assertRaisesRegex(ValueError,'one closed exterior'):
            stitch_native_cavity_solid(records[:-1])
        with self.assertRaisesRegex(ValueError,'distinct'):
            stitch_native_cavity_solid((*records,records[0]))
        with self.assertRaisesRegex(ValueError,'one to six'):
            stitch_native_cavity_solid(surfaces(outer))
