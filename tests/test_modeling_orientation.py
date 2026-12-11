"""Document camera conventions through real Qt tabs, ViewCube and FCAD storage."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.camera_transition import CameraTransition
from UI.main.content import LayoutManager
from UI.main.document_tabs import Documents
from UI.main.model_browser import ModelBrowser
from UI.main.navigation_cube import NavigationCube
from UI.main.preferences import preference_values
from UI.main.view_controls import ViewControls
from UI.model.ActionManager import ActionManager
from UI.model.document_view import validate_document_view
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.multi_view_scene import MultiViewScene
from UI.model.snapshot import load_snapshot, save_snapshot


class _OffscreenPlotter(pv.Plotter):
    def isVisible(self):
        return False


class ModelingOrientationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        ui = self.ui = LayoutManager.__new__(LayoutManager)
        ui.window = QtWidgets.QMainWindow()
        self.addCleanup(ui.window.close)
        ui.viewport = QtWidgets.QWidget(ui.window)
        ui.viewport.resize(640, 480)
        ui.plotter = _OffscreenPlotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(ui.plotter.close)
        ui.action_manager = ActionManager(ui.plotter)
        ui.model_browser = ModelBrowser(ui.window)
        ui.model_browser.refresh(ui.action_manager)
        ui.action_manager.timeline_callback = lambda: ui.model_browser.refresh(ui.action_manager)
        ui.view_menu = QtWidgets.QMenu(ui.window)
        ui.view_menu.addAction('Fit')
        ui.model_origin_axes = ui.plotter.add_axes_at_origin(labels_off=True)
        ui.camera_transition = CameraTransition(ui.window, ui.plotter, ui.action_manager)
        ui.camera_transition.animations_enabled = False
        ui.navigation_cube = NavigationCube(ui.viewport, ui.plotter.camera, ui.camera_transition.home)
        ui.navigation_cube.viewRequested.connect(ui.camera_transition.orient)
        ui.settings = QtCore.QSettings(str(self.folder / 'prefs.ini'), QtCore.QSettings.IniFormat)
        ui.preferences = preference_values(ui.settings)
        ui.panel_inputs = Mock(active_dialog=None)
        ui.report_status = Mock()
        ui.timeline_groups = []
        ui.selection_sets = Mock(sets={})
        ui.apply_timeline_groups = Mock()
        ui.history_preview_action = Mock()
        ui.set_navigation_mode = Mock()
        ui.disable_active_tool = Mock()
        ui.set_document_path = Mock()
        ui.update_tool_state = Mock()
        ui.recovery = Mock(directory=None, path=None, last=None)
        ui.view_controls = ViewControls(ui)
        ui.view_controls.viewport_scene = MultiViewScene(ui.plotter, before_activate=ui.camera_transition.stop)
        self.addCleanup(ui.view_controls.close_viewport_layout)
        ui.document_tabs = QtWidgets.QTabBar(ui.window)
        ui.documents = Documents(ui, ui.document_tabs)
        ui.plotter.show(auto_close=False)
        self.addCleanup(QtCore.QCoreApplication.sendPostedEvents, None, QtCore.QEvent.DeferredDelete)

    def assert_axes(self, vector, up, camera=None):
        camera = camera or self.ui.plotter.camera
        vector = np.array(vector, dtype=float)
        np.testing.assert_allclose(camera.GetDirectionOfProjection(), -vector / np.linalg.norm(vector), atol=1e-8)
        np.testing.assert_allclose(camera.GetViewUp(), up, atol=1e-8)

    def test_preference_only_affects_new_tabs_and_reopen_retains_pose_without_moving_world_geometry(self):
        ui = self.ui
        self.assertEqual(ui.preferences['modeling_orientation'], 'Z up')
        base = Feature.create('Asymmetric stock', 'primitive',
                              {'type': 'box', 'dimensions': [7, 13, 4], 'position': [8, 17, 2]})
        ui.action_manager.install_parametric_graph(FeatureGraph([base]))
        ui.set_standard_view('front')
        self.assert_axes((0, -1, 0), (0, 0, 1))
        ui.settings.setValue('preferences/modeling_orientation', 'Y up')
        ui.preferences = preference_values(ui.settings)
        self.assertEqual(ui.action_manager.modeling_orientation, 'Z up')
        self.assert_axes((0, -1, 0), (0, 0, 1))
        self.assertTrue(ui.documents.new())
        self.assertEqual(ui.action_manager.modeling_orientation, 'Y up')
        self.assertTrue(ui.plotter.camera.GetParallelProjection())
        ui.action_manager.install_parametric_graph(FeatureGraph([base]))
        self.assertEqual(tuple(ui.action_manager.current_part.center()), (8., 17., 2.))
        np.testing.assert_allclose(ui.plotter.camera.GetDirectionOfProjection(),
                                   -np.array((1., 1., -1.)) / np.sqrt(3), atol=1e-8)
        # Camera front/top differ by document, but stored model XYZ do not.
        ui.set_standard_view('front')
        self.assert_axes((0, 0, 1), (0, 1, 0))
        ui.set_standard_view('top')
        self.assert_axes((0, 1, 0), (0, 0, -1))
        ui.document_tabs.setCurrentIndex(0)
        self.assertEqual(ui.action_manager.modeling_orientation, 'Z up')
        self.assert_axes((0, -1, 0), (0, 0, 1))
        ui.document_tabs.setCurrentIndex(1)
        self.assertEqual(ui.action_manager.modeling_orientation, 'Y up')
        self.assert_axes((0, 1, 0), (0, 0, -1))

        path = self.folder / 'Y-up.fcad'
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(path), '')):
            self.assertTrue(ui.documents.save())
        with ZipFile(path) as archive:
            self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 20)
        *_, orientation_view = load_snapshot(path, include_view=True)
        self.assertEqual(orientation_view['modeling_orientation'], 'Y up')
        ui.documents.close(1)
        ui.settings.setValue('preferences/modeling_orientation', 'Z up')
        ui.preferences = preference_values(ui.settings)
        self.assertTrue(ui.documents.open_file(path=str(path)))
        self.assertEqual(ui.action_manager.modeling_orientation, 'Y up')
        self.assert_axes((0, 1, 0), (0, 0, -1))
        bounds = ui.action_manager.current_part.bounding_box()
        np.testing.assert_allclose(tuple(bounds.size), (7, 13, 4), atol=1e-8)
        self.assertTrue(ui.documents.new())
        self.assertEqual(ui.action_manager.modeling_orientation, 'Z up')

    def test_y_up_cube_native_hit_and_quad_presets_and_legacy_archive(self):
        ui = self.ui
        ui.settings.setValue('preferences/modeling_orientation', 'Y up')
        ui.preferences = preference_values(ui.settings)
        self.assertTrue(ui.documents.new())
        ui.set_standard_view('front')
        cube = ui.navigation_cube
        clicks = QtTest.QSignalSpy(cube.viewRequested)
        point = QtCore.QRectF(cube.canvas).center().toPoint()
        self.assertEqual(cube._target_at(QtCore.QPointF(point)), ((0, 0, 1), 'Front'))
        QtTest.QTest.mouseClick(cube, QtCore.Qt.LeftButton, pos=point)
        self.assert_axes((0, 0, 1), (0, 1, 0))
        ui.set_standard_view('top')
        self.assertEqual(cube._target_at(QtCore.QPointF(point)), ((0, 1, 0), 'Top'))
        QtTest.QTest.mouseClick(cube, QtCore.Qt.LeftButton, pos=point)
        self.assert_axes((0, 1, 0), (0, 0, -1))
        self.assertEqual(clicks.count(), 2)
        self.assertEqual(clicks.at(1)[0], (0, 1, 0))
        ui.view_controls.viewport_scene.set_layout('quad')
        scene = ui.view_controls.viewport_scene
        self.assert_axes((0, 1, 0), (0, 0, -1), scene.cameras['top'])
        self.assert_axes((0, 0, 1), (0, 1, 0), scene.cameras['front'])
        ui.camera_transition.home()
        direction = np.array(ui.plotter.camera.GetDirectionOfProjection())
        np.testing.assert_allclose(direction, -np.array((1., 1., -1.)) / np.sqrt(3), atol=1e-8)

        old = self.folder / 'legacy.fcad'
        box = Feature.create('Legacy', 'primitive', {'type': 'box', 'dimensions': [2, 3, 4]})
        graph = FeatureGraph([box])
        current = ui.camera_transition.snapshot()
        save_snapshot(old, graph.latest_solid, [], [], feature_graph=graph,
                      view={'camera': current, 'named': {'Existing custom pose': current}, 'home': current})
        self.assertTrue(ui.documents.open_file(path=str(old)))
        self.assertEqual(ui.action_manager.modeling_orientation, 'Z up')
        np.testing.assert_allclose(ui.plotter.camera.GetDirectionOfProjection(), direction, atol=1e-8)
        self.assertEqual(ui.view_controls.named['Existing custom pose'], current)
        self.assertEqual(ui.camera_transition.home_pose, current)
        ui.set_standard_view('top')
        self.assert_axes((0, 0, 1), (0, 1, 0))
        with self.assertRaisesRegex(ValueError, 'Invalid modeling orientation'):
            validate_document_view({'modeling_orientation': 'X up'})
