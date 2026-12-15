"""Regression coverage for Move / Copy drawing-only transforms."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import build123d as cad
import numpy as np
import pyvista as pv

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.body_coloring import COLOR_ARRAY, configure_body_coloring
from UI.main.finish_rendering import build_finish_layer, set_finish_texture
from UI.main.move_display_preview import MoveDisplayPreview, move_display_matrix
from UI.main.move_mesh_subset import move_mesh_subset
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.ActionManager import ActionManager
from UI.model.transforms import move_copy


class MoveDisplayPreviewTest(unittest.TestCase):
    def test_preview_transform_matches_exact_occ_including_rotated_nonzero_pivot(self):
        shape = cad.Box(1, 2, 3).moved(cad.Pos(4, -2, 1))
        value = (3.4, -7, 2), (25, -59, 38), (3, 5, -4)
        matrix = move_display_matrix(*value)
        got = matrix.MultiplyPoint((*tuple(shape.center()), 1.))
        want = move_copy(shape, *value).center()
        np.testing.assert_allclose(got[:3], tuple(want), atol=1e-10)

    def test_native_subset_preserves_ordered_winding_normals_rgba_and_picking_ids(self):
        filleted = cad.Box(10., 8., 6.)
        filleted = cad.fillet(filleted.edges(), .7).solids()[0]
        part = cad.Part([filleted.moved(cad.Pos(i * 15., 0, 0)) for i in range(3)])
        source = b123d_to_pro_mesh(part, .04, .2, capture_parameters=True)
        rgba = np.c_[np.full((source.n_cells, 3), (12, 42, 63), dtype=np.uint8),
                     np.linspace(20, 240, source.n_cells, dtype=np.uint8)]
        source.cell_data[COLOR_ARRAY] = rgba
        mask = np.asarray(source.cell_data['face_id']) % 3 != 1
        for selected in (mask, ~mask):
            expected = source.extract_cells(selected).extract_surface(algorithm='dataset_surface')
            result = move_mesh_subset(source, selected)
            a, b = [m.faces.reshape(-1, 4)[:, 1:] for m in (expected, result)]
            np.testing.assert_array_equal(result.points[b], expected.points[a])
            for name in source.point_data:
                np.testing.assert_array_equal(result.point_data[name][b], expected.point_data[name][a])
            for name in source.cell_data:
                np.testing.assert_array_equal(result.cell_data[name], expected.cell_data[name])
            np.testing.assert_array_equal(result.GetBounds(), expected.GetBounds())
            self.assertEqual(result.GetCellData().GetNormals().GetName(), source.GetCellData().GetNormals().GetName())
            self.assertEqual(result.GetPointData().GetNormals().GetName(), source.GetPointData().GetNormals().GetName())
            self.assertEqual(result.GetCellData().GetScalars().GetName(), source.GetCellData().GetScalars().GetName())
            np.testing.assert_array_equal(result.cell_data['vtkOriginalCellIds'], np.flatnonzero(selected))
        np.testing.assert_array_equal(source.cell_data[COLOR_ARRAY], rgba)

    def test_mixed_cell_display_uses_original_filter_without_losing_types(self):
        source = pv.PolyData(np.array([(0., 0., 0.), (1., 0., 0.), (0., 1., 0.), (1., 1., 0.)]),
                             faces=[3, 0, 1, 2], lines=[2, 1, 3])
        source.cell_data['identity'] = [31, 49]
        for mask in (np.array([True, False]), np.array([False, True])):
            expected = source.extract_cells(mask).extract_surface(algorithm='dataset_surface')
            result = move_mesh_subset(source, mask)
            np.testing.assert_array_equal(result.lines, expected.lines)
            np.testing.assert_array_equal(result.faces, expected.faces)
            np.testing.assert_array_equal(result.cell_data['identity'], expected.cell_data['identity'])

    def test_multiple_colored_bodies_render_identically_to_previous_preview(self):
        plotter = pv.Plotter(off_screen=True, window_size=(520, 360))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        shape = cad.Part([cad.Box(2, 3, 4).moved(cad.Pos(i * 6, 0, 0)) for i in range(3)])
        manager.display_result(shape)
        source = plotter.actors['main_part']
        owners = manager._cached_solid_topology()[1]
        configure_body_coloring(source, owners, {0: '#aa3355', 1: '#449977', 2: '#dd9955'}, opacities={2: 75})
        plotter.camera_position = [(25., -35., 28.), (7., 0., 0.), (0., 0., 1.)]
        preview = MoveDisplayPreview(manager)
        self.addCleanup(preview.close)
        original = lambda mesh, mask: mesh.extract_cells(mask).extract_surface(algorithm='dataset_surface')
        for copying in (False, True):
            images = []
            for implementation in (original, move_mesh_subset):
                with patch('UI.main.move_display_preview.move_mesh_subset', implementation):
                    self.assertTrue(preview.update(source, (0, 2), (0., 5., 1.), (12, -9, 8), (2, 1, 0), copying))
                    plotter.render()
                    images.append(plotter.screenshot(return_img=True).copy())
                    preview.close()
            np.testing.assert_array_equal(*images)
            self.assertTrue(source.GetVisibility())
            self.assertIs(manager.current_part, shape)

    def test_textured_move_preview_retains_uv_and_owns_texture_reference(self):
        plotter = pv.Plotter(off_screen=True, window_size=(360, 240))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        shape = cad.Part([cad.Box(2, 3, 4), cad.Box(2, 3, 4).moved(cad.Pos(6, 0, 0))])
        manager.display_result(shape)
        source = plotter.actors['main_part']
        mesh = source.mapper.dataset
        owners = manager._cached_solid_topology()[1]
        layer, texture = build_finish_layer(mesh, {i: (20, 60) for i, owner in enumerate(owners) if owner == 0})
        source.GetMapper().SetInputData(layer)
        set_finish_texture(source, texture, enabled=True)
        configure_body_coloring(source, owners, {0: '#aa3355', 1: '#449977'})
        preview = MoveDisplayPreview(manager)
        self.addCleanup(preview.close)
        plotter.show(auto_close=False)
        before_count = texture.GetReferenceCount()
        self.assertTrue(preview.prepare_display(source, (0,)))
        self.assertGreaterEqual(texture.GetReferenceCount(), before_count + 2)
        for actor in preview.actors.values():
            self.assertEqual(actor.GetProperty().GetTexture('materialTex'), texture)
            self.assertIsNotNone(pv.wrap(actor.GetMapper().GetInput()).active_texture_coordinates)
        plotter.render()
        preview.close()
        del actor
        self.assertTrue(source.GetVisibility())
        self.assertEqual(source.GetProperty().GetTexture('materialTex'), texture)
        plotter.render()

    def test_selected_actor_reuses_mesh_and_copy_restores_original_visibility(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        shape = cad.Part([cad.Box(2, 3, 4).moved(cad.Pos(i * 6, 0, 0)) for i in range(3)])
        manager.display_result(shape)
        source = plotter.actors['main_part']
        owners = manager._cached_solid_topology()[1]
        configure_body_coloring(source, owners, {0: '#aa3355', 1: '#449977', 2: '#dd9955'})
        original = source.mapper.dataset
        preview = MoveDisplayPreview(manager)
        self.addCleanup(preview.close)
        self.assertTrue(preview.update(source, (0, 2), (3., 4., 5.), (0, 0, 0), (0, 0, 0), False))
        moving, stationary = preview.actors['moving'], preview.actors['stationary']
        moving_mesh, stationary_mesh = moving.GetMapper().GetInput(), stationary.GetMapper().GetInput()
        self.assertFalse(source.GetVisibility())
        self.assertFalse(moving.GetPickable())
        self.assertTrue(moving.GetMapper().GetScalarVisibility())
        self.assertEqual(pv.wrap(moving_mesh).n_cells + pv.wrap(stationary_mesh).n_cells, original.n_cells)
        self.assertIn(COLOR_ARRAY, pv.wrap(moving_mesh).cell_data)
        for i in range(8):
            self.assertTrue(preview.update(source, (0, 2), (i, i * .2, .5), (0, 0, i * 5), (1, 0, 0), False))
            self.assertIs(preview.actors['moving'], moving)
            self.assertIs(preview.actors['stationary'], stationary)
            self.assertIs(moving.GetMapper().GetInput(), moving_mesh)
            self.assertIs(stationary.GetMapper().GetInput(), stationary_mesh)
            self.assertIs(manager.current_part, shape)
        self.assertTrue(preview.update(source, (1,), (2., 4., 1.), (0, 0, 0), (0, 0, 0), True))
        self.assertTrue(source.GetVisibility())
        self.assertEqual(list(preview.actors), ['moving'])
        preview.close()
        self.assertTrue(source.GetVisibility())
        self.assertFalse(any(key.startswith('fluent_move_preview_') for key in plotter.actors))
