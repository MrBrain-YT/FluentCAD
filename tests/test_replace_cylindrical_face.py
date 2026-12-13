from math import pi
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.replace_cylindrical_face import replace_cylindrical_faces


def cylinder_face(shape):
    return next(f for f in shape.faces() if f.geom_type == cad.GeomType.CYLINDER)


def cylinder_index(shape):
    return next(i for i, f in enumerate(shape.faces()) if f.geom_type == cad.GeomType.CYLINDER)


class ReplaceCylindricalFaceTest(unittest.TestCase):
    def test_outer_wall_changes_radius_and_keeps_coplanar_caps(self):
        body = cad.Solid.make_cylinder(4., 8.)
        reference = cylinder_face(cad.Solid.make_cylinder(6., 12., plane=cad.Plane(origin=(0., 0., -2.))))
        result = replace_cylindrical_faces(body, [cylinder_index(body)], reference)
        self.assertAlmostEqual(result.volume, pi * 36. * 8.)
        face = cylinder_face(result)
        self.assertAlmostEqual(face.radius, 6.)
        self.assertAlmostEqual(result.bounding_box().max.Z, 8.)
        self.assertAlmostEqual(face.axis_of_rotation.position.X, 0.)

    def test_interior_through_wall_enlarges_instead_of_filling_the_bore(self):
        body = cad.Solid.make_box(20., 20., 8., plane=cad.Plane(origin=(-10., -10., 0.)))
        drilled = body.cut(cad.Solid.make_cylinder(2., 8.))
        replacement = cylinder_face(cad.Solid.make_cylinder(3., 8.))
        resized = replace_cylindrical_faces(drilled, [cylinder_index(drilled)], replacement)
        self.assertAlmostEqual(resized.volume, 3200. - pi * 9. * 8.)
        self.assertLess(resized.volume, drilled.volume)
        self.assertAlmostEqual(cylinder_face(resized).radius, 3.)

    def test_extension_is_required_for_short_trim_and_off_axis_is_refused(self):
        body = cad.Solid.make_cylinder(4., 8.)
        short = cylinder_face(cad.Solid.make_cylinder(3., 4.))
        with self.assertRaisesRegex(ValueError, 'does not cover'):
            replace_cylindrical_faces(body, [cylinder_index(body)], short)
        resized = replace_cylindrical_faces(body, [cylinder_index(body)], short, extend=True)
        self.assertAlmostEqual(resized.volume, pi * 9. * 8.)
        shifted = cylinder_face(cad.Solid.make_cylinder(4., 8.).translate((1., 0., 0.)))
        with self.assertRaisesRegex(ValueError, 'same axis'):
            replace_cylindrical_faces(body, [cylinder_index(body)], shifted, extend=True)
