"""Directed physical trim owners for bounded model-face sections."""
from unittest import TestCase

import build123d as cad
from OCP.BRep import BRep_Tool

from UI.model.generic_section_branch_owners import directed_open_branch_owners, section_trim_catalog
from UI.model.sketch_surface_intersections import intersect_trimmed_faces


def vertical_wire(x0, x1, z0, z1):
    return cad.Wire.make_polygon(((x0, 0., z0), (x1, 0., z0), (x1, 0., z1), (x0, 0., z1)), close=True)


def split_rails():
    cylinder = cad.Solid.make_cylinder(2., 10.).rotate(cad.Axis.Z, 37.)
    face, = (face for face in cylinder.faces() if face.geom_type == cad.GeomType.CYLINDER)
    plate = cad.Face(vertical_wire(-4., 4., -1., 11.), (vertical_wire(1.5, 2.5, 3., 6.),))
    return face, plate


class GenericSectionBranchOwnersTest(TestCase):
    def setUp(self):
        self.faces = split_rails()
        self.catalogs = tuple(section_trim_catalog(face) for face in self.faces)
        self.pieces = intersect_trimmed_faces(*self.faces)

    def test_exact_native_rails_keep_ordered_physical_ends_on_both_sources(self):
        self.assertEqual(len(self.pieces), 3)
        self.assertEqual(len(self.catalogs[0]), 2)
        self.assertEqual(len(self.catalogs[1]), 8)
        self.assertTrue(any(BRep_Tool.IsClosed_s(edge.wrapped, self.faces[0].wrapped)
                            for edge in self.faces[0].edges()))
        result = directed_open_branch_owners(self.pieces, self.catalogs)
        ranges = sorted((round(item.edge.center().X), tuple(sorted(round(item.edge.position_at(t).Z) for t in (0., 1.))))
                        for item in result)
        self.assertEqual(ranges, [(-2, (0, 10)), (2, (0, 3)), (2, (6, 10))])
        for branch in result:
            self.assertEqual(branch.edge.geom_type, cad.GeomType.LINE)
            for endpoint, (operand, slot) in zip((branch.edge.position_at(0.), branch.edge.position_at(1.)),
                                                 (branch.role.start, branch.role.end), strict=True):
                owner = self.catalogs[operand][slot]
                self.assertLess(owner.distance_to(cad.Vertex(*endpoint)), 1.e-7)
                self.assertEqual(operand, 1 if round(endpoint.Z) in (3, 6) else 0)

    def test_kernel_piece_reordering_is_not_owner_reordering_but_reversal_is(self):
        reviewed = directed_open_branch_owners(self.pieces, self.catalogs)
        expected = tuple(branch.role for branch in reviewed)
        replay = directed_open_branch_owners(self.pieces[::-1], self.catalogs, expected=expected)
        self.assertEqual(tuple(branch.role for branch in replay), expected)
        for actual, old in zip(replay, reviewed, strict=True):
            self.assertTrue(actual.edge.is_same(old.edge))
        with self.assertRaisesRegex(ValueError, 'original ordered directed'):
            directed_open_branch_owners((self.pieces[0].reversed(), *self.pieces[1:]), self.catalogs,
                                        expected=expected)
        with self.assertRaisesRegex(ValueError, 'original ordered directed'):
            directed_open_branch_owners(self.pieces[1:], self.catalogs, expected=expected)

    def test_physically_ambiguous_pairs_and_interior_endpoints_are_not_pinned(self):
        cylinder, _ = self.faces
        unpierced = cad.Face(vertical_wire(-4., 4., -1., 11.))
        originals = intersect_trimmed_faces(cylinder, unpierced)
        self.assertEqual(len(originals), 2)
        with self.assertRaisesRegex(ValueError, 'different directed physical trim pairs'):
            directed_open_branch_owners((originals[0], originals[0]), self.catalogs)
        stub = cad.Edge.make_line((-2., 0., 2.), (-2., 0., 8.))
        with self.assertRaisesRegex(ValueError, 'interior physical trim owner'):
            directed_open_branch_owners((stub,), self.catalogs)
        closed = cad.Edge.make_circle(2., cad.Plane.XY)
        with self.assertRaisesRegex(ValueError, 'open native'):
            directed_open_branch_owners((closed,), self.catalogs)
