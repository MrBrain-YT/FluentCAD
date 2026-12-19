"""One exact prism cap translation preserves connectivity and face groups."""
import unittest
from dataclasses import replace

import numpy as np

from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.document_mesh_prism_offset import _signed_volume, translate_prism_cap_copy


def prism():
    points = np.asarray([(0., 0., 0.), (3., 0., 0.), (3., 4., 0.), (0., 4., 0.),
                         (0., 0., 5.), (3., 0., 5.), (3., 4., 5.), (0., 4., 5.)],
                        dtype='<f8')
    points = points @ np.asarray([[1, 0, 0], [0, .6, -.8], [0, .8, .6]]).T
    faces = np.asarray([(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7),
                        (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5),
                        (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)], dtype='<u4')
    return MeshBody('a'*32, 'Prism', TriangleGeometry(points.astype('<f8').tobytes(), faces.tobytes()),
                    face_groups=np.asarray([0, 0, 1, 1] + [2]*8, dtype='<u4').tobytes())


class MeshPrismCapOffsetTest(unittest.TestCase):
    def test_exact_signed_offsets_of_a_tilted_prism(self):
        mesh = prism()
        for distance in (2., -2.):
            with self.subTest(distance=distance):
                geometry, labels = translate_prism_cap_copy(mesh, 1, distance)
                self.assertEqual(geometry.indices, mesh.geometry.indices)
                self.assertEqual(labels, mesh.face_groups)
                np.testing.assert_array_equal(geometry.points[:4], mesh.geometry.points[:4])
                np.testing.assert_allclose(geometry.points[4:] - mesh.geometry.points[4:],
                                           np.tile(np.asarray([0., -.8, .6])*distance, (4, 1)),
                                           atol=1e-12)
                self.assertAlmostEqual(_signed_volume(geometry.points, geometry.faces, geometry.points[0]),
                                       12.*(5.+distance))

    def test_rejects_nonprism_partial_cap_and_collapse(self):
        mesh = prism()
        points = mesh.geometry.points.copy()
        points[4, 0] += .2
        tapered = replace(mesh, geometry=TriangleGeometry(points.tobytes(), mesh.geometry.indices))
        with self.assertRaisesRegex(ValueError, 'straight closed convex prism'):
            translate_prism_cap_copy(tapered, 1, 1.)
        partial = replace(mesh, face_groups=np.asarray([0, 0, 1, 2] + [2]*8, dtype='<u4').tobytes())
        with self.assertRaisesRegex(ValueError, 'complete planar cap'):
            translate_prism_cap_copy(partial, 1, 1.)
        with self.assertRaisesRegex(ValueError, 'collapse'):
            translate_prism_cap_copy(mesh, 1, -5.)
        self.assertIsNone(translate_prism_cap_copy(mesh, 1, 1., cancelled=lambda: True))

    def test_combine_only_exact_coincident_opposing_caps(self):
        from UI.model.document_mesh_prism_offset import combine_prism_caps_copy
        from UI.model.mesh_diagnostics import diagnose_mesh

        first = prism()
        pts = first.geometry.points.copy()
        pts[:4] = pts[4:]
        pts[4:] += np.asarray([0., -4., 3.])
        second = replace(first, identity='b'*32,
                         geometry=TriangleGeometry(pts.tobytes(), first.geometry.indices))
        result, tags = combine_prism_caps_copy(first, 1, second, 0)
        self.assertEqual((result.point_count, result.triangle_count), (12, 20))
        self.assertFalse(diagnose_mesh(result).issues)
        self.assertAlmostEqual(_signed_volume(result.points, result.faces, result.points[0]), 120.)
        original = first.geometry.points[first.geometry.faces[[0, 1, *range(4, 12)]]]
        np.testing.assert_array_equal(result.points[result.faces[:10]], original)
        self.assertEqual(np.bincount(np.frombuffer(tags, dtype='<u4')).tolist(), [2, 8, 2, 8])
        with self.assertRaisesRegex(ValueError, 'opposing prism caps'):
            combine_prism_caps_copy(first, 1, second, 1)
        pts[:, 0] += .125
        shifted = replace(second, geometry=TriangleGeometry(pts.tobytes(), second.geometry.indices))
        with self.assertRaisesRegex(ValueError, 'exactly matching'):
            combine_prism_caps_copy(first, 1, shifted, 0)
