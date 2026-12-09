"""CAD sample provenance survives VTK changes without becoming mesh curvature."""
from pathlib import Path
import sys
import unittest

import build123d as cad
import numpy as np
import pyvista as pv

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.ModelConverter import CAD_NODE, b123d_to_pro_mesh
from UI.model.curvature_mesh import curvature_field
from UI.model.comb_references import make_comb_reference, resolve_comb_reference
from UI.model.surface_analysis import CombSettings, CurvatureSettings, SurfaceBook


class CurvatureMeshTest(unittest.TestCase):
    def test_sphere_exact_values_and_stale_points_go_invalid(self):
        shape = cad.Sphere(4.).moved(cad.Pos(4., 7., -3.))
        mesh = b123d_to_pro_mesh(shape, .1, .3, capture_parameters=True)
        field = curvature_field(shape, mesh)
        self.assertIn(CAD_NODE, mesh.point_data)
        self.assertEqual(len(field), mesh.n_points)
        valid = field[:, 3] == 1.
        self.assertGreater(valid.sum(), 100)
        np.testing.assert_allclose(field[valid, :3], np.tile([.25, .25, .0625], (valid.sum(), 1)),
                                   rtol=2e-6, atol=1e-8)
        bad = mesh.copy(deep=True)
        bad.points += np.array([3, 0, 0], dtype=bad.points.dtype)
        self.assertFalse(curvature_field(shape, bad)[:, 3].any())

    def test_subset_keeps_gaussian_sign_and_unknown_does_not_count_as_flat(self):
        shape = cad.Torus(8., 2.)
        mesh = b123d_to_pro_mesh(shape, .08, .3, capture_parameters=True)
        subset = mesh.extract_cells(np.arange(0, mesh.n_cells, 2)).extract_surface(algorithm='dataset_surface')
        curvature = curvature_field(shape, subset)
        valid = curvature[:, 3].astype(bool)
        self.assertTrue(valid.any())
        self.assertLess(float(curvature[valid, 2].min()), -.07)
        self.assertGreater(float(curvature[valid, 2].max()), .04)
        self.assertFalse(curvature_field(shape, pv.Sphere())[:, 3].any())

    def test_comb_persistence_uses_lineage_and_legacy_refuses_changes(self):
        solid = cad.Cylinder(4., 8.).solids()[0]
        index = next(i for i, edge in enumerate(solid.edges()) if edge.geom_type == cad.GeomType.CIRCLE)
        stable = make_comb_reference(solid, index, ('stable-cylinder',))
        self.assertEqual(stable['edge']['version'], 3)
        shifted = solid.moved(cad.Pos(8., 2., 4.))
        self.assertEqual(resolve_comb_reference(stable, shifted, ('stable-cylinder',)), index)
        untracked = make_comb_reference(solid, index, ())
        with self.assertRaises(ValueError):
            resolve_comb_reference(untracked, shifted, ())
        mixed = (SurfaceBook().add('curvature', ('stable-cylinder',), CurvatureSettings(bands=True))
                 .add('comb', (stable,), CombSettings(13, 35., True)))
        self.assertEqual(SurfaceBook.load(mixed.serialize()), mixed)
        self.assertIn('edges', mixed.serialize()['entries'][1])
