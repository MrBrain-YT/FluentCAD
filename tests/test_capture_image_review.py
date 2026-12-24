"""The PNG is the actual reviewed framebuffer, not a second capture."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.capture_image import (CaptureImageDialog, capture_image_command, prepare_canvas_capture,
                                   save_canvas_capture)
from UI.model.feature_graph import Feature, FeatureGraph


class VisiblePlotter(pv.Plotter):
    def isVisible(self):
        return True


class CaptureImageReviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def test_prepared_pixels_are_independent_and_qsavefile_refuses_concurrent_replacement(self):
        plotter = VisiblePlotter(off_screen=True, window_size=(243, 181))
        self.addCleanup(plotter.close)
        plotter.add_mesh(pv.Sphere(), color='orange')
        plotter.set_background('#33455a', top='#d0d5da')
        plotter.show(auto_close=False)
        previous = plotter.image_transparent_background, plotter.last_image
        alpha = plotter.renderer.GetBackgroundAlpha()
        self.assertTrue(plotter.renderer.GetGradientBackground())
        prepared = prepare_canvas_capture(plotter, scale=2, transparent=True)
        self.assertEqual(prepared.image.size(), QtCore.QSize(486, 362))
        self.assertEqual(prepared.image.pixelColor(0, 0).alpha(), 0)
        self.assertGreater(prepared.image.pixelColor(243, 181).alpha(), 200)
        self.assertEqual(plotter.image_transparent_background, previous[0])
        self.assertIs(plotter.last_image, previous[1])
        self.assertEqual(plotter.renderer.GetBackgroundAlpha(), alpha)
        self.assertTrue(plotter.renderer.GetGradientBackground())
        plotter.camera_position = 'xy'
        plotter.render()
        destination = self.directory / 'capture.png'
        destination.write_bytes(b'old frame')

        def reject():
            self.assertEqual(destination.read_bytes(), b'old frame')
            destination.write_bytes(b'another export won')
            raise ValueError('destination changed')

        with self.assertRaisesRegex(ValueError, 'destination changed'):
            save_canvas_capture(destination, prepared, before_commit=reject)
        self.assertEqual(destination.read_bytes(), b'another export won')
        self.assertEqual(list(self.directory.iterdir()), [destination])
        save_canvas_capture(destination, prepared)
        self.assertEqual(destination.read_bytes(), prepared.png)
        with Image.open(destination) as saved:
            self.assertEqual(saved.mode, 'RGBA')
            self.assertEqual(saved.getpixel((243, 181)), prepared.image.pixelColor(243, 181).getRgb())

    def test_resolution_or_transparency_change_retires_frame_before_save_and_recaptures(self):
        plotter = VisiblePlotter(off_screen=True, window_size=(210, 135))
        self.addCleanup(plotter.close)
        plotter.add_mesh(pv.Cube(), color='blue')
        plotter.show(auto_close=False)
        dialog = CaptureImageDialog(SimpleNamespace(plotter=plotter, window=None))
        self.addCleanup(dialog.reject)
        dialog.show()
        save = dialog.buttons.button(QtWidgets.QDialogButtonBox.Save)
        self.assertFalse(save.isEnabled())
        dialog.preview_button.click()
        self.assertTrue(save.isEnabled(), dialog.summary.text())
        first = dialog.frame
        self.assertFalse(first.transparent)
        dialog.transparent.click()
        self.assertIsNone(dialog.frame)
        self.assertFalse(save.isEnabled())
        self.assertFalse(dialog.paper.isVisible())
        dialog.accept()
        self.assertNotEqual(dialog.result(), QtWidgets.QDialog.Accepted)
        dialog.scale.setCurrentIndex(dialog.scale.findData(3))
        dialog.preview_button.click()
        self.assertTrue(save.isEnabled(), dialog.summary.text())
        self.assertIsNot(dialog.frame, first)
        self.assertTrue(dialog.frame.transparent)
        self.assertEqual(dialog.frame.image.size(), QtCore.QSize(630, 405))

    def test_frame_is_never_written_into_a_different_active_document(self):
        plotter = VisiblePlotter(off_screen=True, window_size=(210, 135))
        self.addCleanup(plotter.close)
        plotter.add_mesh(pv.Cube(), color='blue')
        plotter.show(auto_close=False)
        window = QtWidgets.QMainWindow()
        self.addCleanup(window.close)
        owner = SimpleNamespace(plotter=plotter, window=window, documents=SimpleNamespace(current=object()))
        destination = self.directory / 'different.png'

        def approve(_owner, dialog):
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.frame)
            dialog.accept()
            return dialog.result()

        def chooser(*args, **kwargs):
            owner.documents.current = object()
            return str(destination), 'PNG'

        with patch('UI.main.capture_image.run_viewport_tool', side_effect=approve), \
                patch.object(QtWidgets.QFileDialog, 'getSaveFileName', side_effect=chooser), \
                patch('UI.main.capture_image.viewport_notice') as notice:
            self.assertFalse(capture_image_command(owner))
        self.assertIn('design changed', notice.call_args.args[2])
        self.assertFalse(destination.exists())

    def test_hosted_capture_preserves_actual_pixels_across_file_dialog_navigation(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Hosted native capture needs a dedicated test display.')
        from UI.main.content import LayoutManager

        self.assertEqual(self.app.platformName(), 'xcb')
        prefs = QtCore.QSettings(str(self.directory / 'preferences.ini'), QtCore.QSettings.IniFormat)
        window, pane = QtWidgets.QMainWindow(), QtWidgets.QWidget()
        with patch('PySide6.QtCore.QSettings', return_value=prefs):
            owner = LayoutManager(window, pane)
        owner.shell_language.locale = 'Russian'
        window.setCentralWidget(pane)
        window.resize(1150, 760)
        window.show()
        manager, view = owner.action_manager, owner.plotter
        store = Feature.create('Stamped box', 'primitive', {
            'type': 'box', 'dimensions': [7., 13., 4.], 'position': [3., 5., 7.],
        })
        graph = FeatureGraph([store])
        manager.install_parametric_graph(graph, reset_history=True)
        self.app.processEvents()
        view.camera_position = 'iso'
        view.render()
        model = manager.current_part
        selected = manager.project_selection.keys()
        main_actor = view.actors['main_part']
        sizes = []
        output = self.directory / 'reviewed.png'
        output.write_bytes(b'prior image')
        calls, errors, expected = [], [], []

        def review():
            dialog = owner.panel_inputs.active_dialog
            try:
                self.assertIsInstance(dialog, CaptureImageDialog)
                self.assertFalse(dialog.isWindow())
                self.assertTrue(dialog.preview_button.isVisible())
                self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Save).isEnabled())
                dialog.transparent.click()
                physical_size = tuple(view.ren_win.GetSize())
                camera = tuple(tuple(point) for point in view.camera_position)
                actors = tuple(view.actors)
                background = (view.renderer.GetBackgroundAlpha(), view.renderer.GetGradientBackground(),
                              view.renderer.GetTexturedBackground())
                QtTest.QTest.mouseClick(dialog.preview_button, QtCore.Qt.LeftButton)
                self.assertIsNotNone(dialog.frame, dialog.summary.text())
                self.assertIn('Кадр:', dialog.summary.text())
                self.assertIs(dialog.frame, dialog.paper.frame)
                self.assertTrue(dialog.paper.isVisible())
                self.assertEqual(dialog.frame.image.size(), QtCore.QSize(*physical_size))
                self.assertEqual(tuple(view.ren_win.GetSize()), physical_size)
                self.assertEqual(tuple(tuple(point) for point in view.camera_position), camera)
                self.assertEqual((view.renderer.GetBackgroundAlpha(), view.renderer.GetGradientBackground(),
                                  view.renderer.GetTexturedBackground()), background)
                expected.append(dialog.frame)
                sizes.append(physical_size)
                self.assertEqual(output.read_bytes(), b'prior image')
                self.assertIs(manager.current_part, model)
                self.assertEqual(tuple(view.actors), actors)
                owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Save).click()
            except BaseException as exc:
                errors.append(exc)
                dialog.reject()

        def overwrite(confirm):
            dialog = owner.panel_inputs.active_dialog
            try:
                self.assertEqual(dialog.objectName(), 'captureImageOverwriteReview')
                self.assertEqual(dialog.windowTitle(), 'Заменить снимок модели?')
                self.assertEqual(output.read_bytes(), b'prior image')
                buttons = owner.operation_panel.hosted_buttons[2]
                role = QtWidgets.QDialogButtonBox.AcceptRole if confirm else QtWidgets.QDialogButtonBox.RejectRole
                next(button for button in buttons.buttons() if buttons.buttonRole(button) == role).click()
            except BaseException as exc:
                errors.append(exc)
                dialog.reject()

        try:
            from UI.main import capture_image as module
            capture = module.prepare_canvas_capture
            for confirm in (False, True):
                def files(*args, **kwargs):
                    # The next file write must use the previous reviewed
                    # image, not the now-different live camera orientation.
                    view.camera_position = 'xy'
                    view.render()
                    calls.append(tuple(tuple(point) for point in view.camera_position))
                    QtCore.QTimer.singleShot(100, lambda: overwrite(confirm))
                    return str(output.with_suffix('')), 'PNG'

                view.camera_position = 'iso'
                view.render()
                def failed(_owner, _title, error, **kwargs):
                    errors.append(AssertionError(error))

                with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', side_effect=files), \
                        patch.object(module, 'prepare_canvas_capture', wraps=capture) as recorder, \
                        patch.object(module, 'viewport_notice', side_effect=failed):
                    QtCore.QTimer.singleShot(100, review)
                    result = capture_image_command(owner)
                if errors:
                    raise errors[0]
                self.assertEqual(result, confirm)
                recorder.assert_called_once()
                self.assertEqual(tuple(tuple(point) for point in view.camera_position), calls[-1])
                self.assertIs(view.actors['main_part'], main_actor)
                self.assertIs(manager.current_part, model)
                self.assertIs(manager.parametric_graph, graph)
                self.assertEqual(manager.project_selection.keys(), selected)
                self.assertFalse(manager.graph_undo)
                if not confirm:
                    self.assertEqual(output.read_bytes(), b'prior image')
            self.assertEqual(output.read_bytes(), expected[-1].png)
            with Image.open(output) as image:
                self.assertEqual(image.mode, 'RGBA')
                self.assertEqual(image.size, sizes[-1])
                array = np.asarray(image)
                self.assertEqual(int(array[0, 0, 3]), 0)
                self.assertGreater(int(array[:, :, 3].max()), 200)
        finally:
            owner.recovery.timer.stop()
            window.removeEventFilter(owner.recovery)
            self.app.processEvents()
            view.close()
            window.close()
