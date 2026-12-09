"""Model grid spacing stays bounded and does not change sketch snaps."""
import os
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtWidgets
import pyvista as pv
import vtk

from UI.main.layout_grid import LayoutGridDialog, LayoutGridOverlay, SnapIncrementDialog
from UI.model.document_view import validate_document_view
from UI.model.layout_grid import DEFAULT_LAYOUT_GRID, MAX_GRID_LINES, plan_grid, validate_layout_grid


class LayoutGridTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_defaults_are_independent_and_legacy_view_is_supported(self):
        old = {'grid': True, 'axes': True, 'display': 'wireframe'}
        data = validate_document_view(old)
        self.assertTrue(data['grid'])
        self.assertNotIn('layout_grid', data)
        first = validate_layout_grid(None)
        first['mode'] = 'fixed'
        self.assertEqual(validate_layout_grid(None), DEFAULT_LAYOUT_GRID)

    def test_dimensioned_grid_data_validates_and_round_trips(self):
        grid = dict(mode='fixed', major_mm=25.4, subdivisions=4)
        self.assertEqual(validate_document_view({'layout_grid': grid})['layout_grid'], grid)
        for arguments in (dict(mode='bad'), dict(major_mm=-1), dict(major_mm=float('inf')),
                          dict(subdivisions=True), dict(subdivisions=21)):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                validate_document_view({'layout_grid': {**grid, **arguments}})

    def test_adaptive_units_and_cache_use_world_space(self):
        options = dict(center=(.5, 1.), half_size=(140., 100.), pixel_height=700)
        metric = plan_grid(DEFAULT_LAYOUT_GRID, **options)
        imperial = plan_grid(DEFAULT_LAYOUT_GRID, **options, unit_scale=25.4)
        self.assertAlmostEqual(imperial.step * imperial.major_every / 25.4, 1.)
        self.assertNotEqual(imperial.step, metric.step)
        move = plan_grid(DEFAULT_LAYOUT_GRID, **{**options, 'center': (2., 2.)})
        self.assertEqual(move, metric)
        distant = plan_grid(DEFAULT_LAYOUT_GRID, **{**options, 'center': (1000., 1000.)})
        self.assertNotEqual(distant, metric)
        self.assertGreater(distant.left * distant.step, 500.)

    def test_fixed_grid_suppresses_tiny_lines_without_losing_alignment(self):
        grid = dict(mode='fixed', major_mm=10., subdivisions=5)
        close = plan_grid(grid, (0., 0.), (30., 25.), 900)
        self.assertEqual(close.step, 2.)
        self.assertTrue(any(not major for _, _, major in close.segments()))
        for factor in (100., 1e4, 1e7):
            far = plan_grid(grid, (0., 0.), (factor, factor / 2), 500)
            lines = list(far.segments())
            self.assertLessEqual(len(lines), MAX_GRID_LINES)
            self.assertTrue(all(major for _, _, major in lines))
            self.assertEqual(far.step % 10, 0)
            self.assertTrue(any(start[0] == end[0] == 0 for start, end, _ in lines))
        self.assertIsNone(plan_grid(grid, (0., 0.), (0., 1.), 100))

    def test_dialog_inputs_keep_mm_in_storage(self):
        dialog = LayoutGridDialog(dict(mode='fixed', major_mm=25.4, subdivisions=4), 'in')
        self.addCleanup(dialog.close)
        self.assertAlmostEqual(dialog.major.value(), 1.)
        dialog.major.setValue(2.)
        self.assertEqual(dialog.settings(), dict(mode='fixed', major_mm=50.8, subdivisions=4))
        dialog.mode.setCurrentIndex(dialog.mode.findData('adaptive'))
        self.assertFalse(dialog.major.isEnabled())
        self.assertFalse(dialog.minor.isEnabled())
        self.assertEqual(dialog.settings()['major_mm'], 50.8)

    def test_sketch_increment_dialog_can_override_or_inherit_in_document_units(self):
        dialog = SnapIncrementDialog(None, 25.4, 'in')
        self.addCleanup(dialog.close)
        self.assertAlmostEqual(dialog.increment.value(), 1.)
        self.assertFalse(dialog.increment.isEnabled())
        self.assertIsNone(dialog.value())
        dialog.inherit.setChecked(False)
        dialog.increment.setValue(.5)
        self.assertEqual(dialog.value(), 12.7)
        dialog.inherit.setChecked(True)
        self.assertIsNone(dialog.value())
        for invalid in (False, 0, float('nan'), 1e7):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_document_view({'sketch_snap_mm': invalid})

    def test_overlay_tracks_scale_and_pan_but_reuses_mesh_for_cached_plan(self):
        window = QtWidgets.QMainWindow()
        self.addCleanup(window.close)
        renderer = vtk.vtkRenderer()
        render_window = vtk.vtkGenericOpenGLRenderWindow()
        render_window.AddRenderer(renderer)
        render_window.SetSize(850, 580)
        camera = renderer.GetActiveCamera()
        camera.ParallelProjectionOn()
        camera.SetParallelScale(100.)
        actors = {}

        def add_mesh(mesh, **options):
            actor = pv.Actor()
            actor.SetVisibility(True)
            actors[options['name']] = actor
            return actor

        def remove_actor(name, **_):
            actors.pop(name, None)

        plotter = SimpleNamespace(actors=actors, renderer=renderer, camera=camera,
                                  add_mesh=Mock(side_effect=add_mesh), remove_actor=remove_actor, render=Mock())
        manager = SimpleNamespace(document_units='mm', sketch_editing=False, grid_step=2.,
                                  snap_to_grid=True, snap_to_points=True)
        owner = SimpleNamespace(window=window, plotter=plotter, action_manager=manager)
        state = SimpleNamespace(grid=True, layout_grid=DEFAULT_LAYOUT_GRID.copy())
        overlay = LayoutGridOverlay(owner, state)
        self.assertTrue(overlay.refresh())
        initial = overlay.last
        self.assertEqual(plotter.add_mesh.call_count, 2)
        for name, actor in actors.items():
            self.assertFalse(actor.GetUseBounds(), name)
        self.assertFalse(overlay.refresh())
        self.assertEqual(plotter.add_mesh.call_count, 2)
        camera.SetParallelScale(220.)
        self.assertTrue(overlay.pending.isActive())
        overlay.refresh_and_render()
        self.assertNotEqual(overlay.last, initial)
        self.assertEqual(plotter.add_mesh.call_count, 4)
        manager.sketch_editing = True
        self.assertTrue(overlay.refresh())
        self.assertTrue(all(not actor.GetVisibility() for actor in actors.values()))
        self.assertTrue(manager.snap_to_grid)
        self.assertTrue(manager.snap_to_points)
        self.assertEqual(manager.grid_step, 2.)


if __name__ == '__main__':
    unittest.main()
