"""Cell locators never survive incompatible CAD topology or prop changes."""
from pathlib import Path
import sys
import unittest

import pyvista as pv
from vtkmodules.vtkCommonCore import vtkIntArray
from vtkmodules.vtkRenderingCore import vtkCellPicker

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.cad_pick_locator import CADPickLocators


class CADPickLocatorsTest(unittest.TestCase):
    def test_geometry_version_changes_cache_but_colors_do_not(self):
        cache = CADPickLocators(minimum_cells=10)
        mesh = pv.Sphere()
        before = cache.locator(mesh)
        ids = vtkIntArray()
        ids.SetName('color changes do not affect a spatial locator')
        ids.SetNumberOfTuples(mesh.n_cells)
        mesh.GetCellData().AddArray(ids)
        self.assertIs(cache.locator(mesh), before)
        mesh.points = mesh.points + [1., 0., 0.]
        self.assertIsNot(cache.locator(mesh), before)

    def test_small_mesh_and_bounded_lifetime(self):
        cache = CADPickLocators(capacity=1, minimum_cells=50)
        self.assertIsNone(cache.locator(pv.Plane(i_resolution=1, j_resolution=1)))
        a, b = pv.Sphere(), pv.Sphere()
        old = cache.locator(a)
        cache.locator(b)
        self.assertIsNot(cache.locator(a), old)
        picker = vtkCellPicker()
        cache.bind(picker, (None, a, a, b))
        cache.bind(picker, ())
        cache.clear()
        self.assertEqual(len(cache._data), 0)
