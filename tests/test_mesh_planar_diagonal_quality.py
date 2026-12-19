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

    def test_maximum_length_refines_shared_edges_without_splitting_small_islands(self):
        points = np.asarray(((0., 0., 0.), (4., 0., 0.), (2., .5, 0.), (2., -.5, 0.),
                             (10., 0., 1.), (11., 0., 1.), (10., 1., 1.)))
        facets = np.asarray(((0, 1, 2), (1, 0, 3), (4, 5, 6)), dtype=np.int64)
        # Uniform refinement requires twelve facets. The single shared edge
        # can be bisected with five facets and a single canonical midpoint.
        for mode in ('stl-binary', 'stl-ascii', '3mf'):
            encoded, result = constrain_triangles(points, facets, mode, 2.5, None, 5)
            self.assertEqual(len(result), 5)
            np.testing.assert_array_equal(result[-1], facets[-1])
            np.testing.assert_array_equal(encoded[-1], (2., 0., 0.))
            self.assertEqual(np.count_nonzero(result == 7), 4)
            self.assertLessEqual(_measure(encoded, result)[0].max(), 2.5)
            triangles = encoded[result]
            self.assertTrue(np.all(np.cross(triangles[:, 1] - triangles[:, 0],
                                            triangles[:, 2] - triangles[:, 0])[:, 2] > 0.))
        with self.assertRaisesRegex(ValueError, 'triangle export budget'):
            constrain_triangles(points, facets, 'stl-binary', 2.5, None, 4)

    def test_output_precision_rejects_unsplittable_edges(self):
        base = 2. ** 24
        points = np.asarray(((base, 0., 0.), (base + 2., 0., 0.), (base, 1., 0.)))
        facets = np.asarray(((0, 1, 2),), dtype=np.int64)
        with self.assertRaisesRegex(ValueError, 'at the output precision'):
            constrain_triangles(points, facets, 'stl-binary', 1.5, None, 100)
        encoded, result = constrain_triangles(points, facets, 'stl-ascii', 1.5, None, 100)
        self.assertLessEqual(_measure(encoded, result)[0].max(), 1.5)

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
