"""Planar reference alignment is rigid, preserves groups, and refuses bad references."""
import unittest

import numpy as np

from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.document_mesh_align import align_mesh_group_copy


def source_mesh(points, groups=(0, 1)):
    faces = np.array([(0, 1, 2), (1, 0, 3)], dtype='<u4')
    geometry = TriangleGeometry(np.asarray(points, dtype='<f8').tobytes(), faces.tobytes())
    return MeshBody('b' * 32, 'Test', geometry, face_groups=np.asarray(groups, dtype='<u4').tobytes())


def normal(geometry):
    a, b, c = geometry.points[geometry.faces[0]]
    cross = np.cross(b - a, c - a)
    return cross / np.linalg.norm(cross)


class MeshAlignGroupTest(unittest.TestCase):
    def test_tilted_group_centers_on_target_without_deforming_other_faces(self):
        points = [(1., 0., 2.), (3., 0., 2.), (1., 3., 4.), (1., 0., 7.)]
        mesh = source_mesh(points)
        copy, groups = align_mesh_group_copy(mesh, 0, 'YZ', 5.)
        np.testing.assert_allclose(copy.points[:3, 0], np.full(3, 5.), atol=1e-10)
        np.testing.assert_allclose(copy.points[:3, 1:].mean(axis=0),
                                   np.asarray(points)[:3, 1:].mean(axis=0), atol=1e-10)
        np.testing.assert_allclose(normal(copy), (1., 0., 0.), atol=1e-10)
        def pairwise(geometry):
            return np.linalg.norm(geometry.points[:, None] - geometry.points[None, :], axis=2)
        np.testing.assert_allclose(pairwise(copy), pairwise(mesh.geometry), atol=1e-10)
        self.assertEqual(copy.indices, mesh.geometry.indices)
        self.assertEqual(groups, mesh.face_groups)
        np.testing.assert_array_equal(mesh.geometry.points, points)

    def test_exact_half_turn_reverses_normal_but_not_winding_or_offset_sign(self):
        mesh = source_mesh([(0., 0., 0.), (2., 0., 0.), (0., 2., 0.), (0., 0., 1.)])
        copy, _ = align_mesh_group_copy(mesh, 0, 'XY', 3., flip=True)
        np.testing.assert_allclose(normal(copy), (0., 0., -1.), atol=1e-10)
        np.testing.assert_allclose(copy.points[:, 2], (3., 3., 3., 2.), atol=1e-10)
        self.assertEqual(copy.indices, mesh.geometry.indices)
        with self.assertRaisesRegex(ValueError, 'already aligned'):
            align_mesh_group_copy(mesh, 0, 'XY', 0.)

    def test_nonplanar_group_invalid_selection_and_cancellation(self):
        mesh = source_mesh([(0., 0., 0.), (2., 0., 0.), (0., 2., 0.), (0., 0., 1.)], (0, 0))
        with self.assertRaisesRegex(ValueError, 'planar face group'):
            align_mesh_group_copy(mesh, 0, 'XY', 0.)
        with self.assertRaisesRegex(ValueError, 'existing face group'):
            align_mesh_group_copy(mesh, 1, 'XY', 0.)
        self.assertIsNone(align_mesh_group_copy(mesh, 0, 'XZ', 0., cancelled=lambda: True))
