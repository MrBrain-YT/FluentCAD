"""Refinement and copying of indexed face groups without changing source faces."""
from dataclasses import replace
import unittest

import numpy as np

from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.document_mesh_groups import copy_mesh_group_region, split_face_group


def source_mesh():
    # Two oriented triangles meeting at 90 degrees, and a separate triangle.
    points = np.asarray([(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1),
                         (5, 0, 0), (5, 1, 0), (5, 0, 1)], dtype='<f8')
    faces = np.asarray([(0, 1, 2), (1, 0, 3), (4, 5, 6)], dtype='<u4')
    return MeshBody('a' * 32, 'Grouped', TriangleGeometry(points.tobytes(), faces.tobytes()),
                    face_groups=np.asarray([0, 0, 1], dtype='<u4').tobytes())


class MeshGroupRegionTest(unittest.TestCase):
    def test_refine_angle_does_not_change_other_groups_or_geometry(self):
        source = source_mesh()
        labels = split_face_group(source, 0, 25.)
        refined = replace(source, face_groups=labels)
        self.assertIs(refined.geometry, source.geometry)
        self.assertEqual(refined.group_labels[2], 1)
        self.assertEqual(set(refined.group_labels[:2]), {0, 2})
        self.assertEqual(source.group_labels.tolist(), [0, 0, 1])
        with self.assertRaisesRegex(ValueError, 'does not split'):
            split_face_group(source, 0, 120.)
        self.assertIsNone(split_face_group(source, 0, 25., cancelled=lambda: True))

    def test_keeps_exact_facet_positions_and_winding_in_each_copy(self):
        source = source_mesh()
        for exclude, rows in ((False, [0, 1]), (True, [2])):
            result, groups = copy_mesh_group_region(source, (0,), exclude=exclude)
            np.testing.assert_array_equal(result.points[result.faces],
                                          source.geometry.points[source.geometry.faces[rows]])
            self.assertEqual(np.frombuffer(groups, dtype='<u4').tolist(), [0] * len(rows))
        self.assertEqual(source.geometry.triangle_count, 3)

    def test_refuses_all_groups_invalid_input_and_cancellation(self):
        source = source_mesh()
        for ids in ((-1,), (2,), (), (0.5,), (True,)):
            with self.assertRaisesRegex(ValueError, 'valid face groups'):
                copy_mesh_group_region(source, ids)
        with self.assertRaisesRegex(ValueError, 'fewer than all'):
            copy_mesh_group_region(source, (0, 1), exclude=True)
        self.assertIsNone(copy_mesh_group_region(source, (0,), cancelled=lambda: True))
