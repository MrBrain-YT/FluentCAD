"""Deviation needs an upper bound for entire triangles in both directions."""
import unittest

import numpy as np

from UI.model.document_mesh import TriangleGeometry
from UI.model.mesh_surface_error import certify_surface_deviation


def square(height=0., *, flip=False, inset=0.):
    vertices = np.asarray([(inset, inset, height), (10. - inset, inset, height),
                           (10. - inset, 10. - inset, height), (inset, 10. - inset, height)], dtype='<f8')
    faces = [(0, 1, 3), (1, 2, 3)] if flip else [(0, 1, 2), (0, 2, 3)]
    return TriangleGeometry(vertices.tobytes(), np.asarray(faces, dtype='<u4').tobytes())


class MeshSurfaceDeviationTest(unittest.TestCase):
    def test_parallel_mesh_distance_including_exact_boundaries(self):
        before, after = square(), square(.25)
        receipt = certify_surface_deviation(before, after, .26)
        self.assertAlmostEqual(receipt.maximum, .25, places=9)
        with self.assertRaisesRegex(ValueError, 'surface deviation'):
            certify_surface_deviation(before, after, .24)

    def test_bidirectional_certificate_catches_missing_strip(self):
        before, after = square(), square(inset=1.)
        with self.assertRaisesRegex(ValueError, 'surface deviation'):
            certify_surface_deviation(after, before, .5)
        receipt = certify_surface_deviation(after, before, 1.5)
        self.assertGreater(receipt.result_to_source, receipt.source_to_result)

    def test_coplanar_retriangulation_can_certify_without_moving_surface(self):
        before, after = square(), square(flip=True)
        self.assertLessEqual(certify_surface_deviation(before, after, .2).maximum, .2)
        self.assertEqual(certify_surface_deviation(before, before, 1.e-6).maximum, 0.)
        self.assertIsNone(certify_surface_deviation(before, after, .2, cancelled=lambda: True))
