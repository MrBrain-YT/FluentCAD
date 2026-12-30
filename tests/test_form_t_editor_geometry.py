"""Authored topology, combined control transformations and depth-aware hit tests."""

from collections import Counter
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np
import pyvista as pv
from PySide6 import QtCore
from scipy.spatial.transform import Rotation

from UI.main.form_t_mesh_editor import cage_faces, selected_anchors, split_face, transform_selection
from UI.main.form_t_mesh_editor_input import hit_element
from UI.main.form_t_mesh_preview import TMeshPreview
from UI.model.form_plane import build_form_plane, form_chart
from UI.model.form_plane_t_mesh import FORM_PLANE_T_MESH, edit_t_mesh_segments
from test_form_plane_t_mesh import base, SEGMENTS


class ControlCageTest(TestCase):
    def test_rendered_t_markers_survive_shallow_clipping_only_in_cage_and_frame(self):
        plot = pv.Plotter(off_screen=True, window_size=(360, 320))
        self.addCleanup(plot.close)
        plot.set_background('#162634')
        args = edit_t_mesh_segments(base(edited=True), SEGMENTS)
        args = transform_selection(args, (((4, 5), (5, 5)),), [0., 0., 1.5])
        preview = TMeshPreview(plot, 'render-test')
        self.addCleanup(preview.reset)
        preview.show(build_form_plane(args).face, args, None, 'cage')
        plot.view_xy()
        plot.camera.elevation = -30
        plot.camera.azimuth = -15
        frames = []
        for mode in ('cage', 'frame', 'smooth'):
            preview.set_mode(mode)
            plot.reset_camera_clipping_range()
            plot.render()
            pixels = plot.screenshot(return_img=True)
            frames.append(pixels.copy())
            red, green, blue = pixels[:, :, :3].astype(float).transpose(2, 0, 1)
            cyan = (blue - red > 45) & (green - red > 45) & (blue > 135)
            if mode == 'smooth':
                self.assertFalse(cyan.any())
                self.assertGreater((red > 125).sum(), 5000)
            else:
                self.assertGreater(cyan.sum(), 25)
        self.assertGreater(np.count_nonzero(frames[0] != frames[1]), 5000)

    def test_faces_tile_original_edges_and_include_every_clamped_strip_and_t_vertex(self):
        for axis in ('u', 'v'):
            recipe = {'origin': [0., 0., 0.], 'span': [12., 15.], 'heights': [0.] * 44,
                      'spans': [8, 1] if axis == 'u' else [1, 8]}
            lines = [dict(axis=axis, at=t, **{'from': k/8, 'to': (k+1)/8})
                     for t in (.05, .12, .4, .6, .87, .94, .98) for k in (0, 2, 4, 6)]
            chart = form_chart(edit_t_mesh_segments(recipe, lines))
            mesh = chart.t_mesh
            faces = cage_faces(mesh.edges)
            self.assertEqual(len(faces), len(mesh.edges) - mesh.authored_count + 1)
            self.assertEqual(set(selected_anchors(faces)), {a.index for a in mesh.anchors})
            counts = Counter(tuple(sorted((a, b))) for face in faces for a, b in zip(face, face[1:] + face[:1]))
            self.assertEqual(set(counts), set(mesh.edges))
            self.assertEqual(set(counts.values()), {1, 2})
            cells = []
            for face in faces:
                u, v = zip(*face)
                if (chart.u_knots[min(u)] != chart.u_knots[max(u)]
                        and chart.v_knots[min(v)] != chart.v_knots[max(v)]):
                    cells.append((min(u), max(u), min(v), max(v)))
                else:
                    with self.assertRaises(ValueError):
                        split_face(chart, face, axis)
            self.assertEqual(tuple(sorted(cells)), mesh.cells)
            self.assertGreater(max(map(len, faces)), 8)

    def test_shared_anchors_transformed_once_about_actual_local_centroid(self):
        recipe = edit_t_mesh_segments(base(edited=True), SEGMENTS)
        chart = form_chart(recipe)
        faces = cage_faces(chart.t_mesh.edges)
        group = [face for face in faces if (4, 5) in face]
        self.assertEqual(len(group), 3)
        keys = set(selected_anchors(group))
        recipe = transform_selection(recipe, group, [0., 0., .08])
        original = deepcopy(recipe)
        self.assertEqual(len(recipe[FORM_PLANE_T_MESH]['offsets_xyz']), len(keys))
        self.assertTrue(all(entry['delta'] == [0., 0., .08] for entry in recipe[FORM_PLANE_T_MESH]['offsets_xyz']))
        points = {a.index: a.point for a in form_chart(recipe).t_mesh.anchors}
        center = np.mean([points[key] for key in keys], axis=0)
        for axis in 'xyz':
            result = transform_selection(recipe, group, [.01, -.02, .04], axis=axis, degrees=3., factor=.98)
            rotation = Rotation.from_euler(axis, 3., degrees=True)
            after = form_chart(result).t_mesh
            self.assertEqual(chart.t_mesh.edges, after.edges)
            for anchor in after.anchors:
                prior = points[anchor.index]
                if anchor.index in keys:
                    target = center + .98 * rotation.apply(prior - center) + [.01, -.02, .04]
                    np.testing.assert_allclose(anchor.point, target, atol=1.e-10, rtol=0.)
                else:
                    self.assertEqual(anchor.point, prior)
        with self.assertRaises(ValueError):
            transform_selection(recipe, group, [120., 0., 0.], factor=1.1)
        self.assertEqual(recipe, original)

    def test_screen_frontmost_face_hidden_vertices_no_internal_diagonal_and_smooth_miss(self):
        near = ((2, 2), (3, 2), (3, 3), (2, 3))
        far = ((4, 2), (5, 2), (5, 3), (4, 3))
        sites = {key: np.array([x, y, z]) for ring, z, offset in ((near, .2, 0), (far, .7, 15))
                 for key, x, y in zip(ring, [10+offset, 90+offset, 90+offset, 10+offset],
                                      [10+offset, 10+offset, 90+offset, 90+offset])}
        edges = tuple((a, b) for ring in (near, far) for a, b in zip(ring, ring[1:] + ring[:1]))
        preview = SimpleNamespace(mode='cage', sites=sites,
                                  elements={'vertex': tuple((key,) for key in sites), 'edge': edges, 'face': (near, far)},
                                  triangles=[(face, tri) for face in (near, far)
                                             for tri in (face[:3], (face[0], *face[2:]))])
        view = SimpleNamespace(rect=lambda: QtCore.QRect(0, 0, 120, 120), width=lambda: 120, height=lambda: 120)

        def hit(kind, x, y, blocker=None):
            return hit_element(view, preview, kind, QtCore.QPointF(x, y), blocker)

        with patch('UI.main.form_t_mesh_editor_input.project', side_effect=lambda _, p: p):
            self.assertEqual(hit('face', 50., 50.), near)
            self.assertEqual(hit('face', 97., 97.), far)
            self.assertIsNone(hit('edge', 50., 50.))
            self.assertIsNone(hit('vertex', 25., 25.))
            self.assertIsNone(hit('edge', 50., 25.))
            self.assertIsNone(hit('edge', 10., 10.))
            self.assertEqual(hit('vertex', 10., 10.), (near[0],))
            self.assertIsNone(hit('vertex', 10., 10., lambda x, y, z: True))
            preview.mode = 'frame'
            self.assertEqual(hit('edge', 50., 25.), far[:2])
            preview.mode = 'smooth'
            self.assertIsNone(hit('face', 50., 50.))
