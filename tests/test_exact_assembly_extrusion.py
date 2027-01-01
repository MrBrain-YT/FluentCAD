"""Keep exact references, solid checks and display order on large assemblies."""
import unittest
from unittest.mock import patch

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.TopLoc import TopLoc_Location

from UI.model import assembly_boolean as boolean, geometry_references as refs
from UI.model.display_splice import assembled_mesh
from UI.model.extrude_cut_scope import scoped_boolean
from UI.model.ModelConverter import DisplayMesh


class ExactAssemblyExtrusionTest(unittest.TestCase):
    def test_overlap_retry_integrates_each_operand_once_and_preserves_material(self):
        first = cad.Box(2, 2, 2).solid()
        second = cad.Pos(3, 0, 0) * cad.Box(6, 4, 4).solid()
        tool = cad.Pos(-1, 0, 0) * cad.Box(2, 2, 2).solid()
        lost = cad.Box(1, 1, 1).solid()
        reads = []
        volume = cad.Solid.volume.fget

        def measure(body):
            reads.append(body)
            return volume(body)

        with patch.object(cad.Solid, 'volume', property(measure)):
            result = boolean._checked_join(lost, {1: first, 3: second}, tool)
        for operand in (tool, first, second):
            self.assertEqual(sum(body is operand for body in reads), 1)
        self.assertTrue(result.is_valid)
        self.assertAlmostEqual(result.volume, 104.)
        for operand in (tool, first, second):
            self.assertAlmostEqual(result.intersect(operand).volume, operand.volume)

    def test_placed_body_reference_preserves_exact_bounds_and_existing_mesh(self):
        torus = cad.Torus(4, 1).solid()
        hollow = cad.Box(20, 20, 20).solid().cut(torus)
        for body in (hollow, torus):
            placed = body.moved(cad.Pos(4, 2, 6) * cad.Rot(20, 10, 5))
            expected = placed.bounding_box().wrapped.Get()
            placed.mesh(.01, .2)
            faces = placed.faces()
            before = [BRep_Tool.Triangulation_s(f.wrapped, TopLoc_Location()) for f in faces]
            self.assertTrue(all(before))
            np.testing.assert_array_equal(refs._solid_bounds(placed).wrapped.Get(), expected)
            after = [BRep_Tool.Triangulation_s(f.wrapped, TopLoc_Location()) for f in faces]
            self.assertEqual(before, after)

    def test_face_reference_wraps_only_selected_assembly_face(self):
        seed = cad.Box(3, 4, 5).solid()
        part = cad.Compound([seed.moved(cad.Pos(8*i, 0, 0)) for i in range(10)])
        names = [str(i) for i in range(10)]
        expected = part.faces()
        batch = refs.GeometryReferenceBatch(part)
        with patch.object(part, 'faces', side_effect=AssertionError('wrapped every assembly face')):
            record = refs.make_reference('stock', part, 'face', 43, names, _lookup=batch)
            index = refs.resolve_reference(record, part, 'stock', body_names=names, _lookup=batch)
        self.assertEqual(record['body_id'], '7')
        self.assertEqual(index, 43)
        self.assertEqual(list(batch.entities('face').items), [index])
        self.assertTrue(batch.entities('face')[index].wrapped.IsEqual(expected[index].wrapped))
        self.assertIs(batch.entities('face')[index].topo_parent, part)
        self.assertEqual(refs.resolve_reference(record, part, 'stock', body_names=names), index)

    def test_reviewed_cut_skips_validation_only_for_verified_unchanged_bodies(self):
        bodies = [cad.Pos(6*i, 0, 0) * cad.Box(4, 4, 4).solid() for i in range(10)]
        stock = cad.Compound(bodies)
        tool = cad.Pos(12, 0, 2) * cad.Box(2, 2, 2).solid()
        for verified, expected in ((stock, 1), (cad.Compound(bodies), 10)):
            token = boolean.verified_stock.set(verified)
            try:
                with patch.object(boolean, 'valid_assembly', wraps=boolean.valid_assembly) as validate:
                    result = scoped_boolean(stock, tool, list(range(10)), 'cut')
            finally:
                boolean.verified_stock.reset(token)
            self.assertEqual(validate.call_args.args[1], expected)
            self.assertEqual(result.touched, (2,))
            self.assertEqual(result.source_indices, tuple(range(10)))
            self.assertAlmostEqual(result.shape.volume, 636.)

    def test_splice_enumerates_each_assembly_once_and_retains_arrays(self):
        seed = cad.Box(3, 4, 5).solid()
        bodies = [seed.moved(cad.Pos(8*i, 0, 0)) for i in range(10)]
        stock = cad.Compound(bodies)
        previous = DisplayMesh(stock).mesh
        current = cad.Compound([cad.Cylinder(2, 3).solid(), *bodies[3:], *bodies[1:3]])
        with patch.object(stock, 'entities', wraps=stock.entities) as old, \
                patch.object(current, 'entities', wraps=current.entities) as new:
            mesh = assembled_mesh(current, (stock, previous))
        for calls in (old, new):
            self.assertEqual(sum(call.args == ('Face',) for call in calls.call_args_list), 1)
        full = DisplayMesh(current).mesh
        np.testing.assert_array_equal(mesh.points, full.points)
        np.testing.assert_array_equal(mesh.faces, full.faces)
        for attr in ('cell_data', 'point_data'):
            for key, array in getattr(full, attr).items():
                np.testing.assert_array_equal(getattr(mesh, attr)[key], array)
