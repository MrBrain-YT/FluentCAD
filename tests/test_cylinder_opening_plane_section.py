"""Analytic ellipse arcs split twice by one strictly internal cylinder window."""
import math
from unittest import TestCase

import build123d as cad

from UI.model.exact_cylinder_opening_plane_section import exact_cylinder_opening_plane_sections
from UI.model.exact_cylinder_plane_section import exact_cylinder_plane_sections
from test_planar_patch_surface import _brep
from test_round_guide_path_sweep import cylinder
from test_sketch_cylindrical_point_projection import polar
from test_spline_projection_openings import with_openings


def window(*, u=(.1, 2.9), v=(5.5, 6.3), sector=False):
    return with_openings(cylinder((0., 3.1)) if sector else cylinder(), ((*u, *v),))


def inclined(center=5., orientation=1.5, amplitude=2., width=30.):
    x, y = polar(amplitude / 5., orientation, 0.).X, polar(amplitude / 5., orientation, 0.).Y
    frame = cad.Plane(origin=(0., 0., center), x_dir=(1., 0., x), z_dir=(-x, -y, 1.))
    return cad.Face.make_rect(width, width, frame)


class CylinderOpeningPlaneSectionsTest(TestCase):
    def assert_branches(self, sections, center, amplitude, limits, *, phase=1.5, pose=None):
        low, high = (math.acos((level - center) / amplitude) for level in limits)
        expected = ((phase - high, phase + high), (phase + low, phase - low + math.tau))
        for (a, b), item in zip(expected, sections, strict=True):
            self.assertFalse(item.edge.is_closed)
            self.assertEqual(item.edge.geom_type, cad.GeomType.ELLIPSE)
            for u, fraction in ((a, 0.), (b, 1.)):
                point = polar(5., u, center + amplitude * math.cos(u - phase))
                if pose is not None:
                    point = cad.Vertex(*point).moved(pose).center()
                self.assertLess((point - item.edge.position_at(fraction)).length, 2.e-6)

    def test_two_exact_branches_cover_retained_material_and_leave_two_real_gaps(self):
        wall, plate = window(), inclined()
        before = _brep(wall), _brep(plate)
        with self.assertRaisesRegex(ValueError, 'one unambiguous exact ellipse'):
            exact_cylinder_plane_sections(wall, plate)
        sections = exact_cylinder_opening_plane_sections(wall, plate)
        self.assertEqual([item.role for item in sections], ['top-island', 'bottom-around'])
        self.assert_branches(sections, 5., 2., (5.5, 6.3))
        for item in sections:
            for fraction in (0., .18, .39, .66, .83, 1.):
                vertex = cad.Vertex(*item.edge.position_at(fraction))
                self.assertLess(wall.distance_to(vertex), 2.e-6)
                self.assertLess(plate.distance_to(vertex), 2.e-6)
        for sign in (-1, 1):
            u = 1.5 + sign * 1.1
            point = cad.Vertex(*polar(5., u, 5. + 2. * math.cos(u - 1.5)))
            self.assertGreater(min(point.distance_to(item.edge) for item in sections), .5)
        self.assertEqual((_brep(wall), _brep(plate)), before)

    def test_placement_face_order_and_reversal_preserve_native_arc_direction(self):
        pose = cad.Pos(30., 12., -15.) * cad.Rot(21., -40., 38.)
        wall, plate = (piece.moved(pose) for piece in (window(), inclined()))
        for a, b in ((wall, plate), (-plate, -wall)):
            self.assert_branches(exact_cylinder_opening_plane_sections(a, b), 5., 2., (5.5, 6.3), pose=pose)

    def test_shift_of_plane_moves_ends_without_switching_branch_identity(self):
        wall = window(u=(.04, 3.0))
        for center, amplitude in ((4.9, 2.1), (5., 2.), (5.05, 2.1)):
            with self.subTest(center=center, amplitude=amplitude):
                actual = exact_cylinder_opening_plane_sections(wall, inclined(center, amplitude=amplitude))
                self.assertEqual([item.role for item in actual], ['top-island', 'bottom-around'])
                self.assert_branches(actual, center, amplitude, (5.5, 6.3))

    def test_negative_height_island_has_distinct_trim_ownership(self):
        wall, plate = window(u=(.1, 2.9), v=(3.7, 4.5)), inclined(5., orientation=1.5 + math.pi)
        result = exact_cylinder_opening_plane_sections(wall, plate)
        self.assertEqual([item.role for item in result], ['bottom-island', 'top-around'])
        self.assert_branches(result, 5., -2., (4.5, 3.7))

    def test_rejects_tangent_merge_angular_contact_missing_window_or_insufficient_plate(self):
        for wall, plate, message in (
            (window(v=(5.5, 7.)), inclined(), 'two separate transverse'),
            (window(u=(.4, 2.7)), inclined(), 'two separate transverse'),
            (window(sector=True), inclined(), 'complete cylindrical band'),
            (cylinder(), inclined(), 'rectangular UV opening'),
            (window(), inclined(width=9.), 'strictly contain'),
            (window(), inclined(center=9.), 'strictly between'),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                exact_cylinder_opening_plane_sections(wall, plate)
