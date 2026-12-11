"""Regression coverage for Move / Copy drawing-only transforms."""
import os
from pathlib import Path
import sys
import unittest

import build123d as cad
import numpy as np
import pyvista as pv

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.body_coloring import COLOR_ARRAY, configure_body_coloring
from UI.main.move_display_preview import MoveDisplayPreview, move_display_matrix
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
