"""Constrained mesh smoothing preserves indexed topology and fixed vertices."""
import unittest

import numpy as np

from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.document_mesh_smooth import smooth_mesh_copy


def fan(groups=(0, 0, 0, 0), faces=None):
    points = np.asarray([(-2., -2., 0.), (2., -2., 0.), (2., 2., 0.),
                         (-2., 2., 0.), (0., 0., 1.)], dtype='<f8')
    if faces is None:
        faces = [(0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4)]
    geometry = TriangleGeometry(points.tobytes(), np.asarray(faces, dtype='<u4').tobytes())
    return MeshBody('d' * 32, 'Fan', geometry, face_groups=np.asarray(groups, dtype='<u4').tobytes())


class SmoothMeshTest(unittest.TestCase):
    def test_limit_is_total_and_boundary_and_faces_are_unchanged(self):
        source = fan()
        result, groups = smooth_mesh_copy(source, 8, 180., .2)
        np.testing.assert_array_equal(result.points[:4], source.geometry.points[:4])
        np.testing.assert_allclose(result.points[4], (0., 0., .8))
        self.assertEqual(source.geometry.points[4, 2], 1.)
        self.assertEqual(result.indices, source.geometry.indices)
        self.assertEqual(groups, source.face_groups)
        result, _ = smooth_mesh_copy(source, 1, 180., 2.)
        np.testing.assert_allclose(result.points[4], (0., 0., .5))

    def test_scope_leaves_every_other_group_vertex_exactly_unchanged(self):
        first = fan().geometry
        shifted = first.points + (10., 0., 0.)
        points = np.vstack((first.points, shifted))
        faces = np.vstack((first.faces, first.faces + first.point_count))
        geometry = TriangleGeometry(points.astype('<f8').tobytes(), faces.astype('<u4').tobytes())
        source = MeshBody('d' * 32, 'Both fans', geometry,
                          face_groups=np.asarray([0] * 4 + [1] * 4, dtype='<u4').tobytes())
        result, groups = smooth_mesh_copy(source, 1, 180., 2., group=1)
        np.testing.assert_array_equal(result.points[:5], first.points)
        np.testing.assert_array_equal(result.points[5:9], shifted[:4])
        np.testing.assert_allclose(result.points[9], (10., 0., .5))
        self.assertEqual(groups, source.face_groups)
        with self.assertRaisesRegex(ValueError, 'existing face group'):
            smooth_mesh_copy(source, 1, 180., 2., group=2)

    def test_scope_pins_vertex_only_contacts_to_unselected_faces(self):
        region = fan().geometry
        points = np.vstack((region.points, [(4., 0., 0.), (4., 1., 0.)]))
        faces = np.vstack((region.faces, [(4, 5, 6)]))
        geometry = TriangleGeometry(points.astype('<f8').tobytes(), faces.astype('<u4').tobytes())
        source = MeshBody('d' * 32, 'Contact at one point', geometry,
                          face_groups=np.asarray([0] * 4 + [1], dtype='<u4').tobytes())
        with self.assertRaisesRegex(ValueError, 'no movable vertices'):
            smooth_mesh_copy(source, 1, 180., 2., group=0)

    def test_face_group_seams_and_sharp_edges_are_fixed(self):
        for source, angle in ((fan((0, 0, 1, 1)), 180.), (fan(), 0.)):
            with self.assertRaisesRegex(ValueError, 'no movable vertices'):
                smooth_mesh_copy(source, 5, angle, 1.)

    def test_refuses_bad_winding_or_invalid_options_and_honors_cancel(self):
        broken = fan(faces=[(1, 0, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4)])
        with self.assertRaisesRegex(ValueError, 'winding'):
            smooth_mesh_copy(broken, 2, 180., 1.)
        with self.assertRaisesRegex(ValueError, 'movement limit'):
            smooth_mesh_copy(fan(), 2, 180., 0.)
        self.assertIsNone(smooth_mesh_copy(fan(), 2, 180., 1., cancelled=lambda: True))
