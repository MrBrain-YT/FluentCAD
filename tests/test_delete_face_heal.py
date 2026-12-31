from pathlib import Path
import math
import sys
import unittest
from unittest.mock import patch

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.delete_face_heal import delete_face_heal


class DeleteFaceHealTest(unittest.TestCase):
    def setUp(self):
        block = cad.Solid.make_box(20, 20, 10)
        hole = cad.Solid.make_cylinder(4, 6, plane=cad.Plane(origin=(10, 10, 5)))
        self.drilled = block.cut(hole)
        self.hole_faces = tuple(i for i, face in enumerate(self.drilled.faces())
                                if face.geom_type == cad.GeomType.CYLINDER
                                or abs(face.center().Z - 5) < 1e-8 and face.area < 100.)

    def test_removed_hole_faces_are_healed_by_extending_the_support(self):
        self.assertAlmostEqual(self.drilled.volume, 4000. - 80. * math.pi)
        self.assertEqual(len(self.hole_faces), 2)
        filled = delete_face_heal(self.drilled, self.hole_faces)
        self.assertTrue(filled.is_valid)
        self.assertEqual(len(filled.solids()), 1)
        self.assertAlmostEqual(filled.volume, 4000.)
        self.assertEqual(len(filled.faces()), 6)
        self.assertFalse(any(f.geom_type == cad.GeomType.CYLINDER for f in filled.faces()))

    def test_selected_face_owners_validate_the_whole_model_once(self):
        from UI.model import transforms

        other = cad.Solid.make_box(4, 5, 6).translate((31, 0, 0))
        pair = cad.Part([*self.drilled.solids(), other])
        indices = tuple(range(len(pair.faces())))
        expected = {transforms.body_index_for_face(pair, i) for i in indices}
        with patch.object(transforms, '_require_solid', wraps=transforms._require_solid) as check:
            self.assertEqual(transforms.bodies_for_faces(pair, indices), expected)
            check.assert_called_once_with(pair)
        self.assertEqual(expected, {0, 1})
        self.assertEqual(transforms.bodies_for_faces(pair, (*self.hole_faces, -1, True)), {0, None})

    def test_unrelated_body_keeps_exact_handle_and_order(self):
        other = cad.Solid.make_box(5, 6, 8, plane=cad.Plane(origin=(30, 0, 0)))
        pair = cad.Part([other, self.drilled])
        wanted = [self.drilled.faces()[i] for i in self.hole_faces]
        indices = [i for i, face in enumerate(pair.faces()) if any(face.is_same(old) for old in wanted)]
        filled = delete_face_heal(pair, indices)
        self.assertTrue(filled.solids()[0].is_same(pair.solids()[0]))
        self.assertAlmostEqual(filled.solids()[1].volume, 4000.)

    def test_failed_or_partial_native_heal_is_never_an_applied_result(self):
        exterior = next(i for i, face in enumerate(self.drilled.faces()) if face.normal_at().Z < -.99 and face.area > 100)
        with self.assertRaisesRegex(ValueError, 'removed and healed'):
            delete_face_heal(self.drilled, [*self.hole_faces, exterior])
        with self.assertRaisesRegex(ValueError, 'distinct solid faces'):
            delete_face_heal(self.drilled, [*self.hole_faces, self.hole_faces[0]])
        self.assertAlmostEqual(self.drilled.volume, 4000. - 80. * math.pi)
