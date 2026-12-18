"""Use the real VTK framebuffer and PNG writer for Capture Image."""
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6 import QtWidgets
from PIL import Image
import pyvista as pv

from UI.main.capture_image import CaptureImageDialog, capture_canvas


class CaptureImageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _hosted_owner(self):
        from unittest.mock import Mock

        from UI.main.content import LayoutManager
        from UI.main.surface_body_scene import SurfaceBodyScene
        from UI.model.ActionManager import ActionManager
        from test_parts_list import host_viewport_forms
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        host_viewport_forms(owner)
        owner.plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(owner.plotter.close)
        owner.action_manager = ActionManager(owner.plotter)
        owner.report_status = Mock()
        owner.update_tool_state = Mock()
        owner.settings = None
        owner.surface_body_scene = SurfaceBodyScene(owner.plotter)

        def refresh():
            owner.model_browser.refresh(owner.action_manager)
            owner.surface_body_scene.sync(owner.action_manager.parametric_graph)

        owner.action_manager.timeline_callback = refresh
        return owner

    def test_scaled_transparent_png_keeps_camera_canvas_and_background(self):
        plotter = pv.Plotter(off_screen=True, window_size=(242, 180))
        self.addCleanup(plotter.close)
        plotter.add_mesh(pv.Sphere(), color='orange')
        plotter.show(auto_close=False)
        camera = tuple(plotter.camera_position)
        size = plotter.ren_win.GetSize()
        prior = plotter.image_transparent_background
        prior_image = plotter.last_image
        dialog = CaptureImageDialog(SimpleNamespace(plotter=plotter, window=None))
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.scale.itemText(1), '484 × 360 px')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'canvas.png'
            capture_canvas(plotter, path, scale=2, transparent=True)
            with Image.open(path) as image:
                self.assertEqual(image.size, (484, 360))
                self.assertEqual(image.mode, 'RGBA')
                self.assertEqual(image.getpixel((4, 4))[-1], 0)
                self.assertGreater(image.getpixel((242, 180))[-1], 200)
            capture_canvas(plotter, path)
            with Image.open(path) as image:
                self.assertEqual(image.size, (242, 180))
                self.assertEqual(image.mode, 'RGB')
        self.assertEqual(tuple(plotter.camera_position), camera)
        self.assertEqual(plotter.ren_win.GetSize(), size)
        self.assertEqual(plotter.image_transparent_background, prior)
        self.assertIs(plotter.last_image, prior_image)
