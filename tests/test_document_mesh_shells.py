"""Lossless mesh shell split and normal reversal."""
from dataclasses import replace
import unittest

import numpy as np

from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.document_mesh_shells import (orient_closed_shells_copy, remove_small_shells_copy, reverse_mesh_copy, separate_mesh_copy)


def source_mesh():
    # The third face shares only a vertex with the first two faces.
    points = np.asarray([(0, 0, 0), (3, 0, 0), (0, 3, 0), (1, -3, 0),
                         (-2, -2, 1), (-2, -2, 2), (17, 18, 19)], dtype='<f8')
    faces = np.asarray([(0, 1, 2), (1, 0, 3), (0, 4, 5)], dtype='<u4')
    return MeshBody('a' * 32, 'Test shells', TriangleGeometry(points.tobytes(), faces.tobytes()),
                    face_groups=np.asarray([0, 1, 0], dtype='<u4').tobytes())


class MeshShellCopyTest(unittest.TestCase):
    def test_components_by_edge_compact_vertices_and_preserve_local_group_labels(self):
        source = source_mesh()
        first, second = separate_mesh_copy(source)
        self.assertEqual((first[0].triangle_count, second[0].triangle_count), (2, 1))
        self.assertEqual((first[0].point_count, second[0].point_count), (4, 3))
        np.testing.assert_array_equal(np.frombuffer(first[1], dtype='<u4'), [0, 1])
        np.testing.assert_array_equal(np.frombuffer(second[1], dtype='<u4'), [0])
        assembled = [*first[0].points[first[0].faces], *second[0].points[second[0].faces]]
        np.testing.assert_array_equal(assembled, source.geometry.points[source.geometry.faces])
        self.assertEqual(source.geometry.point_count, 7)

    def test_separation_by_groups_keeps_disconnected_faces_with_the_same_label(self):
        source = source_mesh()
        first, second = separate_mesh_copy(source, scope='groups')
        np.testing.assert_array_equal(first[0].points[first[0].faces],
                                      source.geometry.points[source.geometry.faces[[0, 2]]])
        self.assertEqual(second[0].triangle_count, 1)
        np.testing.assert_array_equal(np.frombuffer(second[1], dtype='<u4'), [0])
        with self.assertRaisesRegex(ValueError, 'document mesh limit'):
            separate_mesh_copy(source, limit=1)
        self.assertIsNone(separate_mesh_copy(source, cancelled=lambda: True))

    def test_reverse_preserves_vertices_labels_and_all_face_positions(self):
        source = source_mesh()
        reversed_geometry, labels = reverse_mesh_copy(source)
        self.assertEqual(reversed_geometry.coordinates, source.geometry.coordinates)
        self.assertEqual(labels, source.face_groups)
        np.testing.assert_array_equal(reversed_geometry.faces, source.geometry.faces[:, (0, 2, 1)])
        again, _ = reverse_mesh_copy(replace(source, geometry=reversed_geometry))
        self.assertEqual(again.indices, source.geometry.indices)

    def test_outward_orientation_repairs_mixed_winding_and_keeps_face_order(self):
        points = np.asarray([(0, 0, 0), (3, 0, 0), (0, 3, 0), (0, 0, 3)], dtype='<f8')
        outward = np.asarray([(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)], dtype='<u4')
        mixed = outward.copy()
        mixed[[0, 1, 3]] = outward[[0, 1, 3]][:, (0, 2, 1)]
        vertices = np.concatenate((points, points + (8, 0, 0)))
        faces = np.concatenate((mixed, outward[:, (0, 2, 1)] + 4))
        labels = np.tile(np.array([0, 1, 0, 1], dtype='<u4'), 2).tobytes()
        source = MeshBody('b' * 32, 'Two tetrahedra', TriangleGeometry(vertices.tobytes(), faces.tobytes()),
                          face_groups=labels)
        oriented, groups = orient_closed_shells_copy(source)
        np.testing.assert_array_equal(oriented.faces, np.concatenate((outward, outward + 4)))
        self.assertEqual(groups, labels)
        self.assertEqual(oriented.coordinates, source.geometry.coordinates)
        self.assertTrue(np.array_equal(source.geometry.faces, faces))
        with self.assertRaisesRegex(ValueError, 'already'):
            orient_closed_shells_copy(replace(source, geometry=oriented))
        nested = np.concatenate((points, .2 + points * .15))
        with self.assertRaisesRegex(ValueError, 'bounds touch or overlap'):
            orient_closed_shells_copy(replace(source, geometry=TriangleGeometry(nested.tobytes(), faces.tobytes())))
        with self.assertRaisesRegex(ValueError, 'closed, manifold'):
            orient_closed_shells_copy(source_mesh())

    def test_removal_compares_surface_area_not_face_counts(self):
        source = source_mesh()
        original = source.geometry.pack()
        geometry, labels, removed = remove_small_shells_copy(source, 20.)
        self.assertEqual(removed, 1)
        self.assertEqual(geometry.triangle_count, 2)
        np.testing.assert_array_equal(geometry.points[geometry.faces],
                                      source.geometry.points[source.geometry.faces[:2]])
        np.testing.assert_array_equal(np.frombuffer(labels, dtype='<u4'), [0, 1])
        self.assertEqual(source.geometry.pack(), original)
        with self.assertRaisesRegex(ValueError, 'No shell'):
            remove_small_shells_copy(source, 1.)

    def test_uniform_and_axis_scale_preserve_indices_and_center(self):
        from UI.model.document_mesh_commands import scale_mesh_copy

        source = source_mesh()
        geometry = source.geometry
        pivot = (geometry.points.min(axis=0) + geometry.points.max(axis=0)) / 2.
        transformed = scale_mesh_copy(geometry, (2., .5, 3.))
        np.testing.assert_allclose(transformed.points, pivot + (geometry.points - pivot) * (2., .5, 3.))
        self.assertEqual(transformed.indices, geometry.indices)
        grounded = scale_mesh_copy(geometry, (2., 2., 2.), center='origin', ground=True)
        self.assertEqual(grounded.points[:, 2].min(), 0.)
        np.testing.assert_array_equal(grounded.points, 2. * geometry.points)
        with self.assertRaisesRegex(ValueError, 'positive'):
            scale_mesh_copy(geometry, (-1., 1., 1.))
