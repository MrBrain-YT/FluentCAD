"""Boolean meshes are closed, volume-checked native topology, not display proxies."""
from dataclasses import replace
import unittest
from uuid import uuid4

import build123d as cad
import numpy as np

from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.document_mesh_boolean import mesh_boolean
from UI.model.document_mesh_tessellate import tessellate_solid_groups
from UI.model.mesh_attachment import IDENTITY_MESH_FRAME, MeshAttachment
from UI.model.mesh_diagnostics import diagnose_mesh


def box_mesh(position=(0., 0., 0.), dims=(4., 5., 6.), *, name='Stock', angle=0.):
    solid = cad.Box(*dims).moved(cad.Pos(*position) * cad.Rot(0., 0., angle))
    geometry, groups = tessellate_solid_groups(solid, 0, 'standard')
    return MeshBody(uuid4().hex, name, geometry, face_groups=groups)


class NativeMeshBooleanTest(unittest.TestCase):
    def assert_closed(self, result, volume):
        self.assertAlmostEqual(result.output_volume, volume, places=5)
        for part in result.parts:
            self.assertFalse(diagnose_mesh(part.geometry).issues)
            self.assertEqual(len(part.face_groups), part.geometry.triangle_count * 4)

    def test_exact_planar_union_difference_and_common_verify_volumes(self):
        a, b = box_mesh(), box_mesh((2., 0., 0.), name='Cut mesh')
        original = a.geometry.pack(), b.geometry.pack()
        for op, volume in (('union', 180.), ('subtract', 60.), ('intersect', 60.)):
            with self.subTest(operation=op):
                result = mesh_boolean(a, b, op)
                self.assertEqual(len(result.parts), 1)
                self.assertAlmostEqual(result.overlap_volume, 60.)
                self.assert_closed(result, volume)
        self.assertEqual((a.geometry.pack(), b.geometry.pack()), original)

    def test_cut_produces_two_closed_parts_and_no_zero_thickness_stock(self):
        a = box_mesh()
        b = box_mesh((0., 0., 0.), (1., 9., 10.), name='Divider')
        outcome = mesh_boolean(a, b, 'subtract')
        self.assertEqual(len(outcome.parts), 2)
        self.assert_closed(outcome, 90.)
        extrema = [float(part.geometry.points[:, 0].mean()) for part in outcome.parts]
        self.assertLess(extrema[0], 0.)
        self.assertGreater(extrema[1], 0.)
        touch = box_mesh((4., 0., 0.))
        with self.assertRaisesRegex(ValueError, 'no remaining closed volume'):
            mesh_boolean(a, touch, 'intersect')
        joined = mesh_boolean(a, touch, 'union')
        self.assert_closed(joined, 240.)
        self.assertEqual(len(joined.parts), 1)

    def test_disjoint_and_contained_meshes_report_their_actual_scope(self):
        near, far = box_mesh(), box_mesh((30., 0., 0.))
        union = mesh_boolean(near, far, 'union')
        self.assertEqual(len(union.parts), 2)
        self.assertEqual(union.overlap_volume, 0.)
        self.assert_closed(union, 240.)
        with self.assertRaisesRegex(ValueError, 'does not remove'):
            mesh_boolean(near, far, 'subtract')
        with self.assertRaisesRegex(ValueError, 'no remaining closed volume'):
            mesh_boolean(near, box_mesh(dims=(9., 9., 9.)), 'subtract')
        with self.assertRaisesRegex(ValueError, 'nested'):
            mesh_boolean(near, box_mesh(dims=(1., 1., 1.)), 'subtract')
        self.assert_closed(mesh_boolean(near, box_mesh(dims=(1., 1., 1.)), 'intersect'), 1.)

    def test_rejects_open_and_unresolved_inputs_and_honors_cancel(self):
        mesh = box_mesh(name='A')
        opened = replace(mesh, identity=uuid4().hex, face_groups=b'', geometry=TriangleGeometry(
            mesh.geometry.coordinates, mesh.geometry.faces[1:].tobytes()))
        with self.assertRaisesRegex(ValueError, 'watertight'):
            mesh_boolean(mesh, opened, 'intersect')
        unresolved = replace(opened, attachment=MeshAttachment(uuid4().hex, IDENTITY_MESH_FRAME))
        with self.assertRaisesRegex(ValueError, 'world coordinates'):
            mesh_boolean(mesh, unresolved, 'intersect')
        self.assertIsNone(mesh_boolean(mesh, opened, 'union', cancelled=lambda: True))

    def test_large_world_rotated_shell_preserves_world_bounding_box_and_volume(self):
        p = (250000., 74000., 100.)
        a = box_mesh(p, angle=27.)
        b = box_mesh(p, dims=(18., 18., 18.))
        result = mesh_boolean(a, b, 'intersect')
        self.assert_closed(result, 120.)
        copy, = result.parts
        np.testing.assert_allclose(copy.geometry.points.min(axis=0), a.geometry.points.min(axis=0), atol=1e-7)
        np.testing.assert_allclose(copy.geometry.points.max(axis=0), a.geometry.points.max(axis=0), atol=1e-7)
