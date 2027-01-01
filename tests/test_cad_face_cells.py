"""Canonical CAD cell masks remain stable through visibility and styling edits."""
from pathlib import Path
import sys
import unittest

import numpy as np
import pyvista as pv

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.cad_face_cells import CADFaceCache


def model():
    data = pv.Plane(i_resolution=3, j_resolution=3).triangulate()
    data.cell_data['face_id'] = np.arange(data.n_cells, dtype=np.int32) % 4
    data.cell_data['test_original'] = np.arange(data.n_cells)
    data.cell_data['color'] = np.array([3, 5, 6] * data.n_cells).reshape(-1, 3)
    return data


class CADFaceCacheTest(unittest.TestCase):
    def test_hover_compacts_only_referenced_triangles_without_poisoning_model_data(self):
        cache, mesh = CADFaceCache(), model()
        preview = cache.extract(mesh, {3, 0}, geometry_only=True)
        self.assertIs(cache.extract(mesh, {0, 3}, geometry_only=True), preview)
        self.assertLess(preview.n_points, mesh.n_points)
        self.assertFalse(preview.cell_data.keys())
        part = cache.extract(mesh, {0, 3})
        self.assertIn('test_original', part.cell_data)
        np.testing.assert_array_equal(preview.points[preview.regular_faces], part.points[part.regular_faces])
        mesh.points = mesh.points + [0., 0., 1.]
        updated = cache.extract(mesh, {3, 0}, geometry_only=True)
        np.testing.assert_allclose(updated.points, preview.points + [0., 0., 1.])

    def test_hover_keeps_nontriangular_faces(self):
        mesh = pv.Plane(i_resolution=2, j_resolution=1)
        mesh.cell_data['face_id'] = [0, 1]
        preview = CADFaceCache().extract(mesh, {1}, geometry_only=True)
        self.assertEqual(preview.n_cells, 1)
        self.assertEqual(preview.n_points, 4)

    def test_exact_membership_order_and_attributes_match_original_extraction(self):
        cache = CADFaceCache()
        mesh = model()
        wanted = {0, 3}
        original = mesh.extract_cells(np.flatnonzero(np.isin(mesh.cell_data['face_id'], tuple(wanted))))
        original = original.extract_surface(algorithm='dataset_surface')
        extracted = cache.extract(mesh, (3, 0, 0))
        for key in ('face_id', 'test_original', 'color'):
            np.testing.assert_array_equal(extracted.cell_data[key], original.cell_data[key])
        np.testing.assert_array_equal(extracted.points, original.points)
        np.testing.assert_array_equal(extracted.faces, original.faces)
        self.assertIs(cache.extract(mesh, {0, 3}), extracted)
        self.assertEqual(set(cache.present_faces(mesh)), {0, 1, 2, 3})
        self.assertEqual(cache.extract(mesh, set()).n_cells, 0)

    def test_mutated_color_keeps_index_but_never_returns_stale_subset(self):
        cache = CADFaceCache()
        mesh = model()
        a = cache.extract(mesh, {0, 1})
        cached_index = next(iter(cache._indices.values()))[1]
        updated = np.array([8, 3, 6] * mesh.n_cells).reshape(-1, 3)
        mesh.cell_data['color'] = updated
        b = cache.extract(mesh, {0, 1})
        new_index = next(iter(cache._indices.values()))[1]
        self.assertIsNot(a, b)
        self.assertIs(cached_index, new_index)
        self.assertTrue(np.all(b.cell_data['color'][:, 0] == 8))
        mesh.cell_data['face_id'] = np.full(mesh.n_cells, 7, dtype=np.int32)
        self.assertTrue(cache.has_single_face(mesh))
        self.assertEqual(cache.extract(mesh, {0, 1}).n_cells, 0)
        self.assertEqual(cache.extract(mesh, {7}).n_cells, mesh.n_cells)

    def test_sorted_runs_and_bounded_lifetime(self):
        cache = CADFaceCache(datasets=1, subsets=2, budget_kib=512)
        mesh = model()
        mesh.cell_data['face_id'] = np.sort(mesh.cell_data['face_id'])
        for key in range(4):
            cached = cache.extract(mesh, [key])
            expected = np.flatnonzero(mesh.cell_data['face_id'] == key)
            np.testing.assert_array_equal(cached.cell_data['test_original'], expected)
        self.assertLessEqual(len(cache._subsets), 2)
        cache.extract(model(), [0])
        self.assertEqual(len(cache._indices), 1)
        self.assertEqual(len(cache._subsets), 1)
        cache.clear()
        self.assertEqual(cache._used_kib, 0)
