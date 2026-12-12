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

    def test_section_through_shared_edge_and_crossing_yields_one_triangle(self):
        points = np.asarray([(0., 0., 0.), (5., 0., 0.), (1., 4., 2.), (3., 4., -2.)], dtype='<f8')
        faces = np.asarray([(0, 1, 2), (0, 3, 1), (1, 3, 2), (0, 2, 3)], dtype='<u4')
        geometry = TriangleGeometry(points.tobytes(), faces.tobytes())
        raw = mesh_section_segments(geometry, 'XY', 0.)
        self.assertEqual(len(raw), 3)
        path, = mesh_section_paths(geometry, 'XY', 0.)
        self.assertEqual(path.shape, (4, 2))
        np.testing.assert_array_equal(path[0], path[-1])
        self.assertEqual(set(map(tuple, path)), {(0., 0.), (5., 0.), (2., 4.)})

    def test_exact_shared_edges_without_straddling_triangles_form_rectangle(self):
        stock = cad.Box(12, 10, 8)
        top = tessellate_solid_mesh(cad.split(stock, bisect_by=cad.Plane.XY, keep=cad.Keep.TOP), 0, 'standard')
        bottom = tessellate_solid_mesh(cad.split(stock, bisect_by=cad.Plane.XY, keep=cad.Keep.BOTTOM), 0, 'standard')
        all_points = np.concatenate((top.points, bottom.points))
        points, mapping = np.unique(all_points, axis=0, return_inverse=True)
        upper = top.faces[(top.points[top.faces][:, :, 2] != 0.).any(axis=1)]
        lower = bottom.faces[(bottom.points[bottom.faces][:, :, 2] != 0.).any(axis=1)] + len(top.points)
        faces = mapping[np.concatenate((upper, lower))]
        geometry = TriangleGeometry(points.astype('<f8').tobytes(), faces.astype('<u4').tobytes())
        path, = mesh_section_paths(geometry, 'XY', 0.)
        self.assertEqual(set(map(tuple, path)), {(-6., -5.), (6., -5.), (6., 5.), (-6., 5.)})
        self.assertEqual(len(path), 5)

    def test_tangent_edge_does_not_generate_a_section_and_open_edge_is_rejected(self):
        points = np.asarray([(0., 0., 0.), (5., 0., 0.), (1., 4., 2.), (3., 3., 3.)], dtype='<f8')
        closed_faces = [(0, 1, 2), (0, 3, 1), (1, 3, 2), (0, 2, 3)]
        for faces, phrase in ((closed_faces, 'intersects'), (closed_faces[:1], 'open mesh edge')):
            with self.subTest(phrase=phrase):
                geometry = TriangleGeometry(points.tobytes(), np.asarray(faces, dtype='<u4').tobytes())
                with self.assertRaisesRegex(ValueError, phrase):
                    mesh_section_paths(geometry, 'XY', 0.)
