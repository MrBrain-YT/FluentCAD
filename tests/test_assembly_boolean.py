"""Local extrusion must preserve the native whole-assembly history order."""
import unittest
from unittest.mock import patch

import build123d as cad
from build123d.topology import SkipClean

from UI.model import assembly_boolean, solid_operations


class AssemblyBooleanTest(unittest.TestCase):
    def setUp(self):
        body = cad.Box(2, 2, 2).solid()
        self.bodies = [body.moved(cad.Pos(i * 5, 0, 0)) for i in range(10)]
        self.stock = cad.Compound(self.bodies, label='Assembly')

    def compare(self, face, distance, operation, selected):
        normal = tuple(face.normal_at())
        tool = solid_operations.build_extrusion(face, normal, distance)
        with patch.object(assembly_boolean, '_local_result', wraps=assembly_boolean._local_result) as local, \
                patch.object(solid_operations, 'combine_solid', side_effect=AssertionError('unexpected fallback')):
            result = solid_operations.build_extrusion(face, normal, distance, operation, self.stock)
        self.assertEqual(list(local.call_args.args[1]), selected)
        reference = solid_operations.combine_solid(tool, operation, self.stock)
        self.assertEqual(result.label, reference.label)
        self.assertTrue(result.is_valid)
        self.assertAlmostEqual(result.volume, reference.volume)
        for actual, expected in zip(result.solids(), reference.solids(), strict=True):
            self.assertAlmostEqual(actual.volume, expected.volume)
            self.assertLess((actual.center() - expected.center()).length, 1e-8)
        for actual, expected in zip(result.faces(), reference.faces(), strict=True):
            self.assertEqual(actual.geom_type, expected.geom_type)
            self.assertAlmostEqual(actual.area, expected.area)
            self.assertLess((actual.center() - expected.center()).length, 1e-8)
            self.assertEqual(actual.wrapped.Orientation(), expected.wrapped.Orientation())
        return result

    def test_join_face_contact_and_remote_seam_cleanup(self):
        with SkipClean():
            split = self.bodies[0].fuse(cad.Pos(-2, 0, 0) * cad.Box(2, 2, 2).solid())
        self.assertGreater(len(split.faces()), 6)
        self.stock = cad.Compound([split, *self.bodies[1:]], label='Assembly')
        top = self.bodies[6].faces().sort_by(cad.Axis.Z)[-1]
        result = self.compare(top, 1, 'join', [6])
        self.assertEqual(len(result.solids()[1].faces()), 6)

    def test_join_bridges_several_bodies_and_keeps_instances_in_order(self):
        face = cad.Face.make_rect(12, 2, cad.Plane(origin=(20, 0, 1)))
        self.assertEqual(len(self.compare(face, 1, 'join', [3, 4, 5]).solids()), 8)

    def test_cut_splits_or_removes_a_body_in_place(self):
        for width, count in [(1, 11), (3, 9)]:
            with self.subTest(width=width):
                face = cad.Face.make_rect(width, 3, cad.Plane(origin=(15, 0, 1)))
                self.assertEqual(len(self.compare(face, -3, 'cut', [3]).solids()), count)

    def test_cut_preserves_rotated_instance_and_face_order(self):
        body = self.bodies[0].moved(cad.Pos(15, 0, 0) * cad.Rot(20, 40, 0))
        self.stock = cad.Compound([*self.bodies[:3], body, *self.bodies[4:]])
        top = body.faces().sort_by(cad.Axis.Z)[-1]
        self.compare(top, -.5, 'cut', [3])

    def test_nonflat_and_duplicate_stock_and_separate_tools_use_full_path(self):
        tool = cad.Pos(10, 0, 2) * cad.Box(2, 2, 2)
        for item in (self.bodies[0], cad.Compound([self.bodies[0].moved(cad.Pos(70, 0, 0))]), tool.faces()[0]):
            stock = cad.Compound([*self.bodies, item])
            self.assertIsNone(assembly_boolean.local_extrusion(stock, tool, 'join'))
        pair = cad.Compound([tool.solid(), tool.solid().moved(cad.Pos(5, 0, 0))])
        self.assertIsNone(assembly_boolean.local_extrusion(self.stock, pair, 'join'))

    def test_shared_shell_cannot_be_separated_from_its_other_solid(self):
        shell = self.bodies[0].shells()[0]
        other = cad.Solid(shell)
        self.assertFalse(other.is_same(self.bodies[0]))
        self.assertTrue(other.shells()[0].is_same(shell))
        stock = cad.Compound([*self.bodies, other])
        tool = cad.Pos(10, 0, 2) * cad.Box(2, 2, 2)
        with patch.object(assembly_boolean, '_local_result', side_effect=AssertionError('shared topology')):
            self.assertIsNone(assembly_boolean.local_extrusion(stock, tool, 'join'))

    def test_affected_bodies_do_not_use_local_history(self):
        face = self.bodies[3].faces().sort_by(cad.Axis.Z)[-1]
        with patch.object(assembly_boolean, 'local_extrusion', side_effect=AssertionError('explicit scope')):
            result = solid_operations.build_extrusion(face, (0, 0, 1), -1, 'cut', self.stock, affected=[3])
        self.assertAlmostEqual(result.solids()[-1].volume, 4)

    def test_rejected_local_geometry_retries_whole_assembly(self):
        face = self.bodies[4].faces().sort_by(cad.Axis.Z)[-1]
        with patch.object(assembly_boolean, 'valid_assembly', return_value=False) as validate, \
                patch.object(solid_operations, 'combine_solid', wraps=solid_operations.combine_solid) as full:
            result = solid_operations.build_extrusion(face, (0, 0, 1), 1, 'join', self.stock)
        validate.assert_called_once()
        full.assert_called_once()
        self.assertAlmostEqual(result.volume, 84)

    def test_disjoint_extrusions_retain_original_errors(self):
        face = cad.Face.make_rect(2, 2, cad.Plane(origin=(100, 0, 1)))
        for op, message in [('join', 'must touch'), ('cut', 'does not remove')]:
            with self.assertRaisesRegex(ValueError, message):
                solid_operations.build_extrusion(face, (0, 0, 1), 1, op, self.stock)
