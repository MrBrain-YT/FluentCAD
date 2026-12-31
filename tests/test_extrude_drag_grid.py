"""Drag the Extrude arrows through a real VTK projection without rendering."""
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import numpy as np
import pyvista as pv
from PySide6 import QtWidgets
import vtk

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.extrude_handle import ExtrudeHandle
from UI.main.layout_grid import LayoutGridOverlay


class ExtrudeDragGridTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.window = QtWidgets.QMainWindow()
        self.addCleanup(self.window.close)
        plotter = QtWidgets.QWidget(self.window)
        plotter.devicePixelRatioF = lambda: 1.
        plotter.ren_win = vtk.vtkGenericOpenGLRenderWindow()
        plotter.renderer = vtk.vtkRenderer()
        plotter.ren_win.AddRenderer(plotter.renderer)
        plotter.ren_win.SetSize(1000, 1000)
        self.camera = plotter.camera = pv.Camera()
        plotter.renderer.SetActiveCamera(self.camera)
        self.camera.position = (0., 0., 100.)
        self.camera.focal_point = (0., 0., 0.)
        self.camera.ParallelProjectionOn()
        self.camera.parallel_scale = 50.  # 0.1 mm per pixel
        self.manager = SimpleNamespace(plotter=plotter, document_units='mm', sketch_editing=False)
        self.first, self.second = ExpressionSpinBox(), ExpressionSpinBox()
        for field in (self.first, self.second):
            field.setDecimals(3)
            field.setRange(-1000. if field is self.first else 0., 1000.)
        self.mode, self.whole = 'one', False
        handle = self.handle = ExtrudeHandle.__new__(ExtrudeHandle)
        handle.dialog = SimpleNamespace(manager=self.manager, distance=self.first, second_distance=self.second,
                                        direction=SimpleNamespace(currentData=lambda: self.mode),
                                        distance_scale=lambda: .5 if self.whole else 1.)
        handle.plotter, handle.value_editors, handle.sync = plotter, {}, Mock()
        handle.normal = np.array([1., 0., 0.])
        handle.representations = {key: SimpleNamespace(GetWorldPosition=lambda: (0., 0., 0.))
                                  for key in ('primary', 'opposite')}
        handle._background_render_timer = None

    def start(self, key='primary'):
        self.handle._pointer_position = (500., 500.)
        self.handle.start_drag(key)

    def move(self, pixels, y=0.):
        self.handle._pointer_position = (500. + pixels, 500. + y)
        self.handle.drag(self.handle.drag_start[0])

    def test_signed_absolute_ticks_and_no_repeat_within_one_division(self):
        self.start()
        self.move(45.37)
        self.assertEqual(self.first.value(), 5.)
        self.move(49.)
        self.handle.sync.assert_called_once()
        for pixels, expected in ((45., 5.), (44., 4.), (-3., 0.), (-45., -5.), (-45.37, -5.)):
            self.move(pixels)
            self.assertEqual(self.first.value(), expected)

    def test_zoom_and_display_scale_change_step_on_next_gesture(self):
        self.start()
        self.move(13.)
        self.assertEqual(self.first.value(), 1.)
        self.handle.end_drag()
        self.camera.parallel_scale = 5.
        self.start()
        self.move(13.)
        self.assertEqual(self.first.value(), 1.1)
        self.handle.end_drag()
        self.handle.plotter.devicePixelRatioF = lambda: 2.
        self.start()
        self.move(18.)
        self.assertEqual(self.first.value(), 1.2)

    def test_perspective_uses_depth_of_picked_arrow(self):
        self.camera.ParallelProjectionOff()
        self.camera.view_angle = 90.
        self.start()
        self.move(13.)  # 2.6 mm at the focal plane, with a 2 mm step
        self.assertEqual(self.first.value(), 2.)
        self.handle.end_drag()
        self.handle.representations['primary'].GetWorldPosition = lambda: (0., 0., 90.)
        self.start()
        self.move(13.)  # 0.26 mm at one tenth of the camera distance
        self.assertEqual(self.first.value(), 2.2)

    def test_inches_snap_in_document_units_and_store_millimeters(self):
        self.manager.document_units = 'in'
        self.first.set_length_unit('in')
        self.start()
        self.move(45.37)
        self.assertAlmostEqual(self.first.value(), .2 * 25.4)
        self.move(-45.37)
        self.assertAlmostEqual(self.first.value(), -.2 * 25.4)

    def test_close_zoom_uses_an_inch_division_the_field_can_store(self):
        self.manager.document_units = 'in'
        self.first.set_length_unit('in')
        self.camera.parallel_scale = 2.
        self.start()
        self.move(21.)  # 0.084 mm, less than one 0.005 in division
        self.assertAlmostEqual(self.first.value() / 25.4, .005)

    def test_two_sides_and_whole_symmetric_distance(self):
        self.mode = 'two'
        self.first.setValue(2.135)
        self.start('opposite')
        self.move(-45.37)
        self.assertEqual(self.second.value(), 5.)
        self.assertEqual(self.first.value(), 2.135)
        self.move(15.)
        self.assertEqual(self.second.value(), 0.)
        self.handle.end_drag()
        self.mode, self.whole = 'symmetric', True
        self.first.setValue(0.)
        self.start('opposite')
        self.move(-45.37)
        self.assertEqual(self.first.value(), 10.)
        self.move(45.37)
        self.assertEqual(self.first.value(), -10.)
        self.assertEqual(self.second.value(), 0.)

    def test_click_perpendicular_motion_and_typed_or_loaded_values(self):
        self.first.load_parameter('4 + 0.537', {})
        self.start()
        self.move(0.)
        self.move(0., 30.)
        self.handle.end_drag()
        self.assertEqual(self.first.stored_expression(), '4 + 0.537')
        self.assertEqual(self.first.value(), 4.537)
        self.start()
        self.move(12.)
        self.assertEqual(self.first.value(), 6.)
        self.handle.end_drag()
        self.assertTrue(self.first.apply_input('-2.135'))
        self.assertEqual(self.first.value(), -2.135)

    def test_explicit_increment_preserves_entered_baseline(self):
        self.manager.move_increments = dict(enabled=True, distance_mm=.5, angle_deg=5.)
        self.first.setValue(2.135)
        self.start()
        self.move(4.)
        self.assertEqual(self.first.value(), 2.635)
        self.move(-4.)
        self.assertEqual(self.first.value(), 1.635)

    def test_visible_grid_and_grid_lock_override_automatic_spacing(self):
        owner = SimpleNamespace(window=self.window, plotter=self.handle.plotter, action_manager=self.manager)
        state = SimpleNamespace(grid=True, layout_grid=dict(mode='fixed', major_mm=12., subdivisions=4),
                                grid_lock_mm=None)
        overlay = LayoutGridOverlay(owner, state)
        self.start()
        self.move(45.37)
        self.assertEqual(self.first.value(), 6.)
        self.handle.end_drag()
        overlay.state.grid = False
        overlay.state.grid_lock_mm = .25
        self.start()
        self.move(-14.)
        self.assertEqual(self.first.value(), 4.5)


if __name__ == '__main__':
    unittest.main()
