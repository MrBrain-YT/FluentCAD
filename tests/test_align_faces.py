"""Numerical exactness of Solid Align for inclined and invalid targets."""
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.align_faces import align_faces


class AlignFacesTest(unittest.TestCase):
    def test_exact_rotation_and_center_for_inclined_planes(self):
        first = cad.Box(2, 3, 5).moved(cad.Pos(4, 1, 2) * cad.Rot(19, -25, 16))
        second = cad.Box(4, 7, 3).moved(cad.Pos(13, 7, 2) * cad.Rot(-13, 22, 39))
        shape = cad.Part([first, second])
        faces = shape.faces()
        for flip in (False, True):
            translation, rotation, pivot = align_faces(shape, (0,), 0, 6, flip=flip)
            position = tuple(a + b for a, b in zip(pivot, translation))
            rigid = cad.Pos(*position) * cad.Rot(*rotation) * cad.Pos(*[-x for x in pivot])
            source, target = faces[0].moved(rigid), faces[6]
            self.assertLess((source.center() - target.center()).length, 1e-9)
            self.assertAlmostEqual(source.normal_at().dot(target.normal_at()), 1. if flip else -1.)
            self.assertAlmostEqual(first.moved(rigid).volume, first.volume)

    def test_rejects_curved_face_and_moving_target(self):
        first, second = cad.Box(3, 4, 5), cad.Cylinder(2, 4).moved(cad.Pos(12, 0, 0))
        shape = cad.Part([first, second])
        curve = next(i for i, face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.CYLINDER)
        with self.assertRaisesRegex(ValueError, 'requires planar'):
            align_faces(shape, (0,), 0, curve)
        with self.assertRaisesRegex(ValueError, 'stationary'):
            align_faces(shape, (0,), 0, 1)
