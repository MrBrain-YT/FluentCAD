from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.replace_face import replace_planar_faces


class ReplaceFaceTest(unittest.TestCase):
    def setUp(self):
        self.body = cad.Solid.make_box(10, 8, 6)
        self.top = next(i for i, face in enumerate(self.body.faces()) if face.normal_at().Z > .99)

    def test_inward_and_outward_replacement_preserve_cross_section(self):
        for height in (4., 9.):
            with self.subTest(height=height):
                plane = cad.Plane(origin=(0, 0, height))
                result = replace_planar_faces(self.body, [self.top], plane)
                self.assertAlmostEqual(result.volume, 80. * height)
                self.assertAlmostEqual(result.bounding_box().max.Z, height)
                self.assertEqual(len(result.faces()), 6)

    def test_oblique_plane_moves_both_ends_with_exact_integrated_volume(self):
        plane = cad.Plane(origin=(0, 0, 4), z_dir=(-.2, 0., 1.))
        result = replace_planar_faces(self.body, [self.top], plane)
        self.assertAlmostEqual(result.volume, 400.)
        related = [f for f in result.faces() if f.normal_at().dot(plane.z_dir) > 1. - 1e-8]
        face, = related
        for vertex in face.vertices():
            self.assertAlmostEqual(plane.to_local_coords(vertex.center()).Z, 0.)
        points = [v.center() for v in face.vertices()]
        self.assertAlmostEqual(min(p.Z for p in points), 4.)
        self.assertAlmostEqual(max(p.Z for p in points), 6.)

    def test_trimmed_surface_has_coverage_or_explicit_extension(self):
        small = cad.Face.make_rect(2, 2, plane=cad.Plane(origin=(5, 4, 9)))
        with self.assertRaisesRegex(ValueError, 'does not cover'):
            replace_planar_faces(self.body, [self.top], small)
        self.assertAlmostEqual(replace_planar_faces(self.body, [self.top], small, extend=True).volume, 720.)

    def test_coplanar_target_supports_on_two_bodies_leave_third_identical(self):
        other = self.body.translate((15, 0, 0))
        untouched = self.body.translate((40, 0, 0))
        stock = cad.Part([other, untouched, self.body])
        indices = [i for i, face in enumerate(stock.faces()) if face.normal_at().Z > .99 and face.center().X < 30.]
        result = replace_planar_faces(stock, indices, cad.Plane(origin=(0, 0, 7)))
        self.assertAlmostEqual(result.solids()[0].volume, 560.)
        self.assertTrue(result.solids()[1].is_same(stock.solids()[1]))
        self.assertAlmostEqual(result.solids()[2].volume, 560.)

    def test_supports_cannot_collapse_or_silently_remove_a_concavity(self):
        with self.assertRaisesRegex(ValueError, 'do not enclose|no longer bound'):
            replace_planar_faces(self.body, [self.top], cad.Plane(origin=(0, 0, -1)))
        cut = self.body.cut(cad.Solid.make_box(2, 2, 4, plane=cad.Plane(origin=(1, 1, 3))))
        top = next(i for i, face in enumerate(cut.faces()) if face.normal_at().Z > .99 and face.center().Z > 5)
        with self.assertRaisesRegex(ValueError, 'convex'):
            replace_planar_faces(cut, [top], cad.Plane(origin=(0, 0, 7)))

    def test_paired_supports_are_replaced_on_the_same_native_solid(self):
        from UI.model.replace_face import replace_planar_support_sets

        side = next(i for i, face in enumerate(self.body.faces()) if face.normal_at().X > .99)
        sets = [([self.top], cad.Plane(origin=(0., 0., 8.)), False),
                ([side], cad.Plane(origin=(12., 0., 0.), z_dir=(1., 0., 0.)), False)]
        result = replace_planar_support_sets(self.body, sets)
        self.assertAlmostEqual(result.volume, 12. * 8. * 8.)
        self.assertAlmostEqual(result.bounding_box().max.X, 12.)
        self.assertAlmostEqual(result.bounding_box().max.Z, 8.)
        with self.assertRaisesRegex(ValueError, 'distinct solid faces'):
            replace_planar_support_sets(self.body, [*sets, sets[0]])
