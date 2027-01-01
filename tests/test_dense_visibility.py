"""Dense body filtering and native pick indices, without a render window."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
import pyvista as pv
from vtkmodules.vtkCommonCore import reference
from vtkmodules.vtkCommonDataModel import vtkGenericCell, vtkPlane

from UI.main.body_coloring import COLOR_ARRAY, configure_body_coloring
from UI.main.model_browser import ModelBrowser
from UI.model.cad_pick_locator import CADPickLocators
from UI.model.visible_triangles import visible_triangles


class DenseVisibilityTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('UI.model.visible_triangles.DENSE_CELLS', 1))

    def test_runs_and_interleaved_cells_cross_block_boundaries(self):
        # A split vertex is just another point. Never weld equal positions,
        # and don't carry unused vertices into the displayed bounds.
        n = 50_003
        triangles = np.arange(3 * n, dtype=np.int64).reshape(-1, 3)
        xyz = np.zeros((3 * n + 1, 3), dtype=np.float64)
        xyz[1::3, 0] = 1.
        xyz[2::3, 1] = 1.
        xyz[-1] = 100.
        mesh = pv.PolyData.from_regular_faces(xyz, triangles, deep=True)
        mesh.point_data['node'] = np.arange(mesh.n_points, dtype=np.int32)
        mesh.cell_data['rgba'] = np.arange(4 * n, dtype=np.uint8).reshape(-1, 4)
        for ids in (np.arange(n) // 20_000, np.arange(n) % 3):
            mesh.cell_data['face_id'] = ids
            subset = visible_triangles(mesh, np.array([True, False, True]))
            cells = np.flatnonzero(ids != 1)
            points = triangles[cells].ravel()
            np.testing.assert_array_equal(subset.point_data['vtkOriginalPointIds'], points)
            np.testing.assert_array_equal(subset.cell_data['vtkOriginalCellIds'], cells)
            np.testing.assert_array_equal(points[subset.regular_faces], triangles[cells])
            np.testing.assert_array_equal(subset.points, mesh.points[points])
            np.testing.assert_array_equal(subset.point_data['node'], points)
            np.testing.assert_array_equal(subset.cell_data['rgba'], mesh.cell_data['rgba'][cells])
            self.assertEqual(subset.points.dtype, mesh.points.dtype)
            self.assertFalse(np.shares_memory(mesh.points, subset.points))

    def test_full_index_survives_multiple_masks_and_mappers_follow_clipping(self):
        mesh = pv.Plane(i_size=6., j_size=2., i_resolution=3, j_resolution=1).triangulate()
        mesh.cell_data['face_id'] = np.repeat(np.arange(3), 2)
        actor = pv.Actor(mapper=pv.DataSetMapper(dataset=mesh))
        full = actor.mapper
        full.ScalarVisibilityOff()
        cache = CADPickLocators(capacity=2, minimum_cells=1)
        tree = SimpleNamespace(_body_actor=actor, _body_mesh=mesh, _last_visibility_mesh=None,
                               _visibility_mappers=None, appearance_finish_texture=None,
                               manager=SimpleNamespace(_hover_locators=cache))

        def display(shown=None):
            data = mesh if shown is None else ModelBrowser._visible_subset(tree, np.array(shown))
            ModelBrowser._set_body_display_mesh(tree, data)
            actor.mapper.Update()
            self.assertIs(actor.mapper.dataset, data)
            return cache.locator(data)

        def hit(locator, x):
            cell = reference(-1)
            ok = locator.IntersectWithLine((x, .3, -1.), (x, .3, 1.), 1e-8, reference(0.),
                                           [0.] * 3, [0.] * 3, reference(0), cell, vtkGenericCell())
            return int(locator.GetDataSet().cell_data['face_id'][int(cell)]) if ok else -1

        original = display()
        stamp = full.GetMTime()
        first = display([True, False, True])
        partial = actor.mapper
        self.assertIsNot(partial, full)
        self.assertEqual([hit(first, x) for x in (-2., 0., 2.)], [0, -1, 2])
        self.assertIs(display(), original)
        self.assertIs(actor.mapper, full)
        self.assertEqual(full.GetMTime(), stamp)
        self.assertIs(display([True, False, True]), first)
        self.assertIs(actor.mapper, partial)
        second = display([False, True, True])
        self.assertEqual([hit(second, x) for x in (-2., 0., 2.)], [-1, 1, 2])
        self.assertIs(display(), original)
        display([False, True, True])
        actor.mapper.AddClippingPlane(vtkPlane())
        self.assertIs(display(), original)
        self.assertEqual(actor.mapper.GetNumberOfClippingPlanes(), 1)

    def test_face_color_inherits_opacity_and_unchanged_palette_keeps_mtime(self):
        mesh = pv.Plane(i_resolution=3, j_resolution=1).triangulate()
        mesh.cell_data['face_id'] = [-1, 2, 0, 1, 2, 99]
        actor = pv.Actor(mapper=pv.DataSetMapper(dataset=mesh))
        owners = np.array([0, -1, 1])

        def paint():
            configure_body_coloring(actor, owners, {0: '#aabbcc'}, opacities={1: 50},
                                    face_colors={2: '#ffeedd', 99: '#808080'})

        paint()
        stamp = mesh.GetMTime()
        paint()
        self.assertEqual(mesh.GetMTime(), stamp)
        colors = mesh.cell_data[COLOR_ARRAY]
        np.testing.assert_array_equal(colors[[1, 4]], [[255, 238, 221, 128]] * 2)
        np.testing.assert_array_equal(colors[2], [170, 187, 204, 255])
        np.testing.assert_array_equal(colors[[0, 5]], [colors[3]] * 2)

    def test_removing_color_on_subset_also_clears_restored_full_display(self):
        from test_body_appearance import AppearancePanelTest

        AppearancePanelTest.setUpClass()
        fixture = AppearancePanelTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        tree = fixture.browser
        full = tree._body_mesh
        tree.set_body_appearances([{'body': tree._current_body_ids()[1], 'color': '#aabbcc'}])
        self.assertIn(COLOR_ARRAY, full.cell_data)
        tree.set_object_visibility({('body', 0): False})
        tree.set_body_appearances([])
        tree.set_object_visibility({('body', 0): True})
        self.assertIs(fixture.actor.mapper.dataset, full)
        self.assertNotIn(COLOR_ARRAY, full.cell_data)
        self.assertFalse(fixture.actor.mapper.GetScalarVisibility())
