"""The viewport mesh retains CAD face IDs and winding after batch meshing."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import build123d as cad
import numpy as np
import pyvista as pv
from pyvista.plotting._plotting import prepare_smooth_shading

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.ActionManager import ActionManager
from UI.model.ModelConverter import CAD_NODE, CAD_UV, b123d_to_pro_mesh


class ModelConverterTest(unittest.TestCase):
    def test_batch_meshing_preserves_face_ids_locations_and_cavity_normals(self):
        offset = np.array([43., -17., 5.])
        base = cad.Box(20, 10, 4) - cad.Cylinder(3, 4)
        part = cad.Compound(children=[base, cad.Pos(*offset) * base])

        with patch.object(part, 'mesh', wraps=part.mesh) as meshing:
            mesh = b123d_to_pro_mesh(part, tol=.002, ang=.07)
        meshing.assert_called_once_with(.002, .07)

        self.assertTrue(mesh.is_all_triangles)
        np.testing.assert_array_equal(mesh.cell_data['original_cell_ids'], np.arange(mesh.n_cells))
        face_ids = mesh.cell_data['face_id']
        faces = part.faces()
        np.testing.assert_array_equal(np.unique(face_ids), np.arange(len(faces)))
        centers = mesh.cell_centers().points
        normals = mesh.cell_normals
        for index, face in enumerate(faces):
            selected = face_ids == index
            if face.geom_type == cad.GeomType.PLANE:
                normal = np.asarray(tuple(face.normal_at()))
                np.testing.assert_allclose(normals[selected] @ normal, 1., atol=1e-6)
                origin = np.asarray(tuple(face.center()))
                np.testing.assert_allclose((centers[selected] - origin) @ normal, 0., atol=1e-5)
            else:
                radial = centers[selected, :2].copy()
                if radial[:, 0].mean() > 20.:
                    radial -= offset[:2]
                radial /= np.linalg.norm(radial, axis=1, keepdims=True)
                self.assertTrue(np.all(np.sum(normals[selected, :2] * radial, axis=1) < -.99))

    def test_tighter_linear_and_angular_tolerances_match_fresh_meshing(self):
        def model():
            return cad.Box(20, 10, 4) - cad.Cylinder(3, 4)

        part = model()
        coarse = b123d_to_pro_mesh(part, .01, .4)
        refined = b123d_to_pro_mesh(part, .001, .05)
        fresh = b123d_to_pro_mesh(model(), .001, .05)
        self.assertGreater(refined.n_cells, coarse.n_cells)
        np.testing.assert_array_equal(np.bincount(refined.cell_data['face_id']),
                                      np.bincount(fresh.cell_data['face_id']))

    def test_main_view_reuses_normals_without_losing_cad_provenance(self):
        bored = cad.Box(20, 10, 4) - cad.Cylinder(3, 4)
        rounded = cad.fillet(cad.Box(4, 5, 6).edges(), .4)
        part = cad.Compound([bored, cad.Pos(25, 0, 0) * rounded])
        raw = b123d_to_pro_mesh(part, .001, .05, capture_parameters=True)
        old, _ = prepare_smooth_shading(mesh=raw, scalars=None, texture=None, split_sharp_edges=True,
                                        feature_angle=30., preference='cell')
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        with patch.object(pv.PolyData, 'compute_normals', autospec=True,
                          side_effect=pv.PolyData.compute_normals) as normals:
            manager.display_result(part, fit_camera=False)
        self.assertEqual(normals.call_count, 1)
        mesh = plotter.actors['main_part'].mapper.dataset
        np.testing.assert_array_equal(mesh.points, old.points)
        np.testing.assert_array_equal(mesh.faces, old.faces)
        for key in ('face_id', 'original_cell_ids'):
            np.testing.assert_array_equal(mesh.cell_data[key], old.cell_data[key])
        self.assertIsNotNone(mesh.point_data.active_normals)
        for key in ('Normals', CAD_NODE, CAD_UV):
            np.testing.assert_array_equal(mesh.point_data[key], old.point_data[key])

    def test_face_only_shape_and_non_surface_shape(self):
        mesh = b123d_to_pro_mesh(cad.Face.make_rect(2, 1))
        self.assertEqual(mesh.n_cells, 2)
        np.testing.assert_array_equal(mesh.cell_data['face_id'], [0, 0])
        with self.assertRaisesRegex(ValueError, 'no tessellated faces'):
            b123d_to_pro_mesh(cad.Edge.make_line((0, 0, 0), (1, 0, 0)))
