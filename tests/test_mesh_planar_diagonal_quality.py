import unittest

import numpy as np

from UI.model.mesh_export_quality import _measure, constrain_triangles


class MeshPlanarDiagonalQualityTest(unittest.TestCase):
    def test_coplanar_convex_pair_flips_only_its_interior_diagonal(self):
        points = np.asarray(((0., 0., 0.), (4., 0., 0.), (3., .5, 0.), (1., -.5, 0.)))
        facets = np.asarray(((0, 1, 2), (1, 0, 3)), dtype=np.int64)
        raw = facets.copy()
        for mode in ('stl-binary', 'stl-ascii', '3mf'):
            encoded, result = constrain_triangles(points, facets, mode, 4., 5., 100)
            np.testing.assert_array_equal(encoded, points)
            np.testing.assert_array_equal(result, ((2, 3, 1), (3, 2, 0)))
            self.assertLessEqual(_measure(encoded, result)[1].max(), 5.)
        np.testing.assert_array_equal(facets, raw)

    def test_crease_is_never_replaced_by_a_flattening_diagonal(self):
        points = np.asarray(((0., 0., 0.), (4., 0., 0.), (3., .5, 0.), (1., -.5, .5)))
        facets = np.asarray(((0, 1, 2), (1, 0, 3)), dtype=np.int64)
        with self.assertRaisesRegex(ValueError, 'Aspect ratio limit exceeded'):
            constrain_triangles(points, facets, 'stl-binary', None, 5., 100)

    def test_document_group_optimization_keeps_other_group_and_exact_coordinates(self):
        from UI.model.document_mesh import MeshBody, TriangleGeometry
        from UI.model.document_mesh_planar_quality import optimize_planar_group_copy, refine_planar_group_copy

        points = np.asarray(((0., 0., 0.), (4., 0., 0.), (3., .5, 0.), (1., -.5, 0.),
                             (10., 0., 1.), (11., 0., 1.), (11., 1., 1.)), dtype='<f8')
        original = np.asarray(((0, 1, 2), (1, 0, 3), (4, 5, 6)), dtype='<u4')
        labels = np.asarray([0, 0, 1], dtype='<u4').tobytes()
        source = MeshBody('a'*32, 'Test', TriangleGeometry(points.tobytes(), original.tobytes()), face_groups=labels)
        better, tags = optimize_planar_group_copy(source, 0)
        self.assertEqual(tags, labels)
        self.assertEqual(better.coordinates, source.geometry.coordinates)
        np.testing.assert_array_equal(better.faces, ((2, 3, 1), (3, 2, 0), (4, 5, 6)))
        refined, refined_tags = refine_planar_group_copy(source, 0, 2.)
        self.assertGreater(refined.triangle_count, source.geometry.triangle_count)
        np.testing.assert_array_equal(refined.faces[np.frombuffer(refined_tags, dtype='<u4') == 1],
                                      original[2:3])
        self.assertIsNone(optimize_planar_group_copy(source, 0, cancelled=lambda: True))
