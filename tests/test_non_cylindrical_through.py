"""Circular rotations on a cone and central rotations on a spherical stock."""
import unittest

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common

from UI.model.heal_blind_pockets import _volume
from UI.model.heal_native_through import heal_native_through_passages, review_native_through_passages
from UI.model.move_native_through import move_native_through
from test_round_face_modifications import _brep


def cases():
    plane_y = lambda point: cad.Plane(origin=point, z_dir=(0., 1., 0.))
    return (
        (cad.Solid.make_cone(10., 7., 14.),
         cad.Solid.make_cylinder(.8, 25., plane_y((2., -12., 5.))),
         cad.Axis.Z, (0., 0., 24.), 24., cad.GeomType.CONE),
        (cad.Solid.make_sphere(10.),
         cad.Solid.make_cylinder(.8, 25., plane_y((2., -12., 2.))),
         cad.Axis.X, (12., 0., 0.), 12., cad.GeomType.SPHERE),
    )


def bore(body):
    return tuple(face for face in body.faces()
                 if face.geom_type == cad.GeomType.CYLINDER and abs(face.radius - .8) < 1.e-7)


class NonCylindricalThroughTest(unittest.TestCase):
    def assert_stock_equal(self, actual, expected):
        self.assertTrue(actual.is_valid)
        self.assertAlmostEqual(_volume(actual), _volume(expected), delta=5.e-8 * _volume(expected))
        shared = cad.Compound(BRepAlgoAPI_Common(actual.wrapped, expected.wrapped).Shape())
        self.assertAlmostEqual(_volume(shared), _volume(expected), delta=5.e-8 * _volume(expected))

    def test_cone_and_sphere_closed_mouths_disappear_without_a_replacement_cap(self):
        for blank, tool, _, _, _, kind in cases():
            with self.subTest(kind=kind):
                drilled = blank.cut(tool)
                raw = _brep(drilled)
                selected = bore(drilled)
                review = review_native_through_passages(drilled, selected, curved=True)
                first, second = review.passages[0].mouths
                self.assertEqual(first.face, second.face)
                self.assertEqual(review.faces[first.face].geom_type, kind)
                filled = heal_native_through_passages(drilled, selected, curved=True)
                self.assert_stock_equal(filled, blank)
                original, = [f for f in blank.faces() if f.geom_type == kind]
                restored, = [f for f in filled.faces() if f.geom_type == kind]
                self.assertFalse(restored.inner_wires())
                probe = original.position_at(.33, .58)
                self.assertGreater(original.normal_at(probe).dot(restored.normal_at(probe)), 1. - 1.e-9)
                self.assertEqual(_brep(drilled), raw)

    def test_native_axes_preserve_the_same_conical_and_spherical_mouth_geometry(self):
        for blank, cutter, axis, euler, angle, kind in cases():
            with self.subTest(kind=kind):
                initial = blank.cut(cutter)
                wanted = blank.cut(cutter.rotate(axis, angle))
                moved = move_native_through(initial, bore(initial), (0., 0., 0.), euler, (0., 0., 0.),
                                            curved=True, allow_rotation=True)
                self.assert_stock_equal(moved, wanted)
                support, = [f for f in moved.faces() if f.geom_type == kind]
                self.assertEqual(len(support.inner_wires()), 2)
                with self.assertRaisesRegex(ValueError, 'rotate|rotating'):
                    move_native_through(initial, bore(initial), (0., 0., 1.), euler, (0., 0., 0.),
                                        curved=True, allow_rotation=True)
