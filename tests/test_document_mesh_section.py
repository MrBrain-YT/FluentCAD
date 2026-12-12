import unittest

import build123d as cad
import numpy as np

from UI.model.document_mesh import TriangleGeometry
from UI.model.document_mesh_section import mesh_section_paths, mesh_section_segments
from UI.model.document_mesh_tessellate import tessellate_solid_mesh


class MeshSectionKernelTest(unittest.TestCase):
    def test_closed_paths_all_axes_collapse_straight_seams(self):
        geometry = tessellate_solid_mesh(cad.Box(8, 10, 14).moved(cad.Location((35, 77, -24))), 0, 'standard')
        encoded = geometry.pack()
        for plane, offset, bounds in (('XY', -22., ([31, 72], [39, 82])),
                                      ('XZ', 77.2, ([31, -31], [39, -17])),
                                      ('YZ', 33.8, ([72, -31], [82, -17]))):
            with self.subTest(plane=plane):
                paths = mesh_section_paths(geometry, plane, offset)
                self.assertEqual(len(paths), 1)
                contour = paths[0]
                self.assertEqual(contour.shape, (5, 2))
                np.testing.assert_allclose(contour[0], contour[-1])
                np.testing.assert_allclose(contour.min(axis=0), bounds[0])
                np.testing.assert_allclose(contour.max(axis=0), bounds[1])
        self.assertEqual(geometry.pack(), encoded)
        with self.assertRaisesRegex(ValueError, 'coincides'):
            mesh_section_paths(geometry, 'XY', -31.)
        with self.assertRaisesRegex(ValueError, 'intersects'):
            mesh_section_paths(geometry, 'XY', 2.)

    def test_hole_is_preserved_as_a_separate_closed_contour(self):
        part = cad.Box(12., 10., 8.) - cad.Box(4., 2., 12.)
        geometry = tessellate_solid_mesh(part, 0, 'standard')
        paths = mesh_section_paths(geometry, 'XY', .73)
        self.assertEqual(len(paths), 2)
        extents = []
        for path in paths:
            self.assertEqual(len(path), 5)
            np.testing.assert_allclose(path[0], path[-1])
            extents.append(tuple(np.ptp(path, axis=0)))
        self.assertEqual(sorted(extents), [(4., 2.), (12., 10.)])

    def test_open_mesh_yields_only_new_chord_and_cancel_is_clean(self):
        points = np.asarray([(1., 1., -2.), (3., 1., 2.), (2., 4., 2.)], dtype='<f8')
        faces = np.asarray([(0, 1, 2)], dtype='<u4')
        geometry = TriangleGeometry(points.tobytes(), faces.tobytes())
        raw = mesh_section_segments(geometry, 'XY', 0.)
        path, = mesh_section_paths(geometry, 'XY', 0.)
        self.assertEqual(path.shape, (2, 2))
        self.assertEqual(set(map(tuple, path)), {(1.5, 2.5), (2., 1.)})
        self.assertEqual(set(map(tuple, raw[0])), set(map(tuple, path)))
        self.assertIsNone(mesh_section_paths(geometry, 'XY', 0., lambda: True))

    def test_tilted_reference_offset_and_sketch_are_in_same_world_plane(self):
        from UI.model.document_mesh_cut import DatumCutFrame
        from UI.model.document_mesh_section import mesh_section_features
        from UI.model.feature_graph import FeatureGraph

        normal = np.asarray([1., 0., 1.]) / np.sqrt(2.)
        center = np.asarray([30., -17., 42.])
        frame = DatumCutFrame(tuple(center), (0., 1., 0.), tuple(normal))
        geometry = tessellate_solid_mesh(cad.Box(10, 8, 8).moved(cad.Location(tuple(center))), 0, 'standard')
        encoded = geometry.pack()
        path, = mesh_section_paths(geometry, frame, .8)
        self.assertEqual(path.shape, (5, 2))
        np.testing.assert_array_equal(path[0], path[-1])
        origin, basis = frame.basis()
        xyz = origin + path @ basis[:, :2].T + .8 * basis[:, 2]
        np.testing.assert_allclose((xyz - center) @ normal, .8)
        np.testing.assert_allclose((xyz - center)[:, 1:].min(axis=0), [-4., .8 * np.sqrt(2.) - 5.])
        np.testing.assert_allclose((xyz - center)[:, 1:].max(axis=0), [4., 4.])
        datum, sketch = mesh_section_features('Tilted section', frame, .8, (path,))
        graph = FeatureGraph([datum, sketch])
        actual_plane = graph.results[datum.id]
        for uv, point in zip(path, xyz):
            actual = actual_plane.from_local_coords((float(uv[0]), float(uv[1]), 0.))
            np.testing.assert_allclose(tuple(actual), point)
        self.assertFalse(graph.results[sketch.id].profiles)
        self.assertEqual(geometry.pack(), encoded)

    def test_tilted_reference_rejects_invalid_basis(self):
        from UI.model.document_mesh_cut import DatumCutFrame

        geometry = tessellate_solid_mesh(cad.Box(10, 8, 8), 0, 'standard')
        with self.assertRaisesRegex(ValueError, 'valid construction plane'):
            mesh_section_paths(geometry, DatumCutFrame((0., 0., 0.), (1., 0., 0.), (1., 0., 0.)), 0.)
