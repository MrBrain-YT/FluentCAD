"""Adaptive target length refines only selected regions and necessary stitches."""
import unittest
from uuid import uuid4

import numpy as np

from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.document_mesh_remesh import remesh_edge_length_copy, subdivide_mesh_copy
from UI.model.mesh_diagnostics import diagnose_mesh


def source_mesh():
    points = np.asarray([(0, 0, 0), (4, 0, 0), (0, 3, 0), (2, -1, 1),
                         (10, 0, 0), (10.5, 0, 0), (10, .5, 0)], dtype='<f8')
    triangles = np.asarray([(0, 1, 2), (1, 0, 3), (4, 5, 6)], dtype='<u4')
    geometry = TriangleGeometry(points.tobytes(), triangles.tobytes())
    return MeshBody(uuid4().hex, 'Three groups', geometry,
                    face_groups=np.arange(3, dtype='<u4').tobytes())


class AdaptiveMeshRemeshTest(unittest.TestCase):
    def test_local_scope_stitches_adjacent_face_and_preserves_detached_original(self):
        source = source_mesh()
        original = source.geometry.pack()
        geometry, groups = remesh_edge_length_copy(source, 1.6, group=0)
        labels = np.frombuffer(groups, dtype='<u4')
        self.assertGreater(np.count_nonzero(labels == 0), 4)
        self.assertGreater(np.count_nonzero(labels == 1), 1)
        np.testing.assert_array_equal(geometry.faces[labels == 2], [[4, 5, 6]])
        self.assertEqual(source.geometry.pack(), original)
        parent = source.geometry.points
        np.testing.assert_array_equal(geometry.points[:len(parent)], parent)
        edges = geometry.points[geometry.faces[labels == 0]]
        maximum = np.linalg.norm(edges - np.roll(edges, 1, axis=1), axis=2).max()
        self.assertLessEqual(maximum, 1.6 + 1.e-12)
        report = diagnose_mesh(geometry)
        self.assertEqual(report.non_manifold_edges, 0)
        self.assertEqual(report.inconsistent_edges, 0)
        self.assertAlmostEqual(report.area_mm2, diagnose_mesh(source.geometry).area_mm2)

    def test_target_changes_density_without_global_uniform_subdivision(self):
        source = source_mesh()
        coarse, _ = remesh_edge_length_copy(source, 3.1)
        dense, _ = remesh_edge_length_copy(source, 1.5)
        self.assertGreater(dense.triangle_count, coarse.triangle_count)
        self.assertLess(coarse.triangle_count, 12)
        with self.assertRaisesRegex(ValueError, 'already meets'):
            remesh_edge_length_copy(source, 10.)
        self.assertIsNone(remesh_edge_length_copy(source, 1., cancelled=lambda: True))
        with self.assertRaisesRegex(ValueError, 'limit|depth'):
            remesh_edge_length_copy(source, 1.e-6)

    def test_uniform_subdivision_keeps_groups_and_has_one_vertex_per_shared_midpoint(self):
        source = source_mesh()
        original = source.geometry.pack()
        geometry, groups = subdivide_mesh_copy(source, 2)
        self.assertEqual(geometry.triangle_count, 48)
        labels = np.frombuffer(groups, dtype='<u4')
        np.testing.assert_array_equal(np.bincount(labels), (16, 16, 16))
        np.testing.assert_array_equal(geometry.points[:source.geometry.point_count], source.geometry.points)
        self.assertEqual(np.count_nonzero(np.all(geometry.points == (2., 0., 0.), axis=1)), 1)
        before, after = diagnose_mesh(source.geometry), diagnose_mesh(geometry)
        self.assertEqual(after.boundary_edges, 4 * before.boundary_edges)
        self.assertEqual(after.non_manifold_edges, 0)
        self.assertEqual(after.inconsistent_edges, 0)
        self.assertAlmostEqual(after.area_mm2, before.area_mm2)
        self.assertEqual(source.geometry.pack(), original)
        self.assertIsNone(subdivide_mesh_copy(source, 2, cancelled=lambda: True))
        with self.assertRaisesRegex(ValueError, 'subdivision levels'):
            subdivide_mesh_copy(source, 4)
