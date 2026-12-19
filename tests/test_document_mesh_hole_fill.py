"""Planar end cap keeps original vertices, edge indices, winding and per-face groups."""
import unittest

import numpy as np

from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.document_mesh_hole_fill import fill_planar_mesh_hole_copy, mesh_boundary_loops
from UI.model.mesh_diagnostics import diagnose_mesh


def open_box(*, tilt=False, bump=False, bottom=True):
    points = np.asarray([(0, 0, 0), (3, 0, 0), (3, 4, 0), (0, 4, 0),
                         (0, 0, 5), (3, 0, 5), (3, 4, 5), (0, 4, 5)], dtype='<f8')
    sides = [(0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5),
             (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    if bottom:
        sides += [(0, 2, 1), (0, 3, 2)]
    if bump:
        points[4, 2] += .2
    if tilt:
        points = points @ np.asarray([[1, 0, 0], [0, .6, -.8], [0, .8, .6]]).T
    geometry = TriangleGeometry(points.astype('<f8').tobytes(), np.asarray(sides, dtype='<u4').tobytes())
    return MeshBody('a' * 32, 'Box without lid', geometry,
                    face_groups=np.zeros(len(sides), dtype='<u4').tobytes())


class PlanarMeshHoleFillTest(unittest.TestCase):
    def test_tilted_open_end_is_closed_without_new_points(self):
        source = open_box(tilt=True)
        loop, = mesh_boundary_loops(source.geometry)
        self.assertEqual(len(loop), 4)
        filled, groups = fill_planar_mesh_hole_copy(source, loop)
        self.assertEqual(filled.coordinates, source.geometry.coordinates)
        self.assertEqual(filled.triangle_count, 12)
        self.assertFalse(diagnose_mesh(filled).issues)
        self.assertEqual(filled.indices[:len(source.geometry.indices)], source.geometry.indices)
        np.testing.assert_array_equal(np.frombuffer(groups, dtype='<u4'), [0]*10 + [1]*2)

    def test_only_the_selected_end_is_closed_and_nonplanar_rim_refused(self):
        source = open_box(bottom=False)
        lower, upper = mesh_boundary_loops(source.geometry)
        filled, groups = fill_planar_mesh_hole_copy(source, lower)
        self.assertEqual(mesh_boundary_loops(filled), (upper,))
        changed = open_box(bump=True)
        with self.assertRaisesRegex(ValueError, 'planar mesh opening'):
            fill_planar_mesh_hole_copy(changed, mesh_boundary_loops(changed.geometry)[0])
        self.assertIsNone(fill_planar_mesh_hole_copy(source, lower, cancelled=lambda: True))
