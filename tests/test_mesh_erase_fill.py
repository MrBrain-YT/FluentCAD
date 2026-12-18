"""Replace one indexed planar-rim bump without changing other mesh faces."""
import unittest

import numpy as np

from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.document_mesh_hole_fill import (
    erase_fill_mesh_group_copy, reduce_planar_mesh_group_copy,
)
from UI.model.mesh_diagnostics import diagnose_mesh


def bipyramid(*, open_base=False, twisted_rim=False, disconnected=False):
    points = [(-1., -1., 0.), (1., -1., 0.), (1., 1., .2 if twisted_rim else 0.),
              (-1., 1., 0.), (0., 0., 1.), (0., 0., -1.)]
    top = [(i, (i + 1) % 4, 4) for i in range(4)]
    bottom = [((i + 1) % 4, i, 5) for i in range(4)]
    facets = top + (bottom[1:] if open_base else bottom)
    tags = [0] * 4 + [1] * (len(facets) - 4)
    if disconnected:
        tags[:4] = [0, 1, 0, 1]
    geometry = TriangleGeometry(np.asarray(points, dtype='<f8').tobytes(),
                                np.asarray(facets, dtype='<u4').tobytes())
    return MeshBody('b' * 32, 'Test', geometry, face_groups=np.asarray(tags, dtype='<u4').tobytes())


class MeshEraseFillTest(unittest.TestCase):
    def test_patch_drops_only_the_bump_and_remains_closed(self):
        source = bipyramid()
        result, groups = erase_fill_mesh_group_copy(source, 0)
        self.assertEqual(source.geometry.triangle_count, 8)
        self.assertEqual(result.triangle_count, 6)
        self.assertEqual(result.point_count, 5)
        self.assertFalse(diagnose_mesh(result).issues)
        np.testing.assert_array_equal(result.points[result.faces[:4]],
                                      source.geometry.points[source.geometry.faces[4:]])
        np.testing.assert_array_equal(result.points[result.faces[4:]][:, :, 2], np.zeros((2, 3)))
        self.assertEqual(np.frombuffer(groups, dtype='<u4').tolist(), [1, 1, 1, 1, 0, 0])

    def test_rejects_nonplanar_rim_disconnected_or_exposed_group(self):
        with self.assertRaisesRegex(ValueError, 'planar mesh opening'):
            erase_fill_mesh_group_copy(bipyramid(twisted_rim=True), 0)
        with self.assertRaisesRegex(ValueError, 'connected face group'):
            erase_fill_mesh_group_copy(bipyramid(disconnected=True), 0)
        with self.assertRaisesRegex(ValueError, 'surrounded'):
            erase_fill_mesh_group_copy(bipyramid(open_base=True), 0)
        self.assertIsNone(erase_fill_mesh_group_copy(bipyramid(), 0, cancelled=lambda: True))

    def test_multiple_interior_vertices_on_raised_patch_are_removed(self):
        source = bipyramid()
        points = source.geometry.points
        faces = source.geometry.faces
        points = np.vstack((points, points[faces[0]].mean(axis=0)))
        faces = np.vstack(([(0, 1, 6), (1, 4, 6), (4, 0, 6)], faces[1:]))
        source = MeshBody(source.identity, source.name,
                          TriangleGeometry(points.astype('<f8').tobytes(), faces.astype('<u4').tobytes()),
                          face_groups=np.asarray([0]*6 + [1]*4, dtype='<u4').tobytes())
        result, labels = erase_fill_mesh_group_copy(source, 0)
        self.assertEqual((result.point_count, result.triangle_count), (5, 6))
        self.assertFalse(diagnose_mesh(result).issues)
        np.testing.assert_array_equal(result.points[result.faces[:4]], points[faces[-4:]])
        self.assertEqual(np.frombuffer(labels, dtype='<u4').tolist(), [1, 1, 1, 1, 0, 0])

    def test_reduce_a_planar_disk_without_touching_its_rim(self):
        source = bipyramid()
        points = source.geometry.points.copy()
        points[4, 2] = 0.
        region = MeshBody(source.identity, source.name,
                          TriangleGeometry(points.astype('<f8').tobytes(), source.geometry.indices),
                          face_groups=source.face_groups)
        result, labels = reduce_planar_mesh_group_copy(region, 0)
        self.assertEqual(result.triangle_count, 6)
        np.testing.assert_array_equal(result.points[result.faces[:4]], points[source.geometry.faces[4:]])
        self.assertEqual(np.frombuffer(labels, dtype='<u4').tolist(), [1, 1, 1, 1, 0, 0])
        with self.assertRaisesRegex(ValueError, 'planar face group'):
            reduce_planar_mesh_group_copy(source, 0)
