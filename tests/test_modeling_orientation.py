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
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.camera_transition import CameraTransition
from UI.main.content import LayoutManager
from UI.main.document_tabs import Documents
from UI.main.model_browser import ModelBrowser
from UI.main.navigation_cube import NavigationCube
from UI.main.preferences import PreferencesDialog, preference_values
from UI.main.view_controls import ViewControls
from UI.model.ActionManager import ActionManager
from UI.model.document_view import validate_document_view
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.modeling_orientation import (
    ORIENTED_VIEWCUBE_ARCHIVE_VERSION, equivalent_cube_front, from_world,
    front_from_camera, standard_axes, to_world, validate_cube_front, world_up,
)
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


    def test_default_units_only_new_designs_and_native_primitive_uses_display_unit(self):
        ui = self.ui
        manager = ui.action_manager
        ui.shortcut_registry = {}
        ui.refresh_repeat_shortcut = Mock()
        ui.selection_summary = Mock()
        ui.mouse_navigation = Mock()
        ui.sync_orbit_presentation = Mock()
        ui.view_controls.graphics.apply_preferences = Mock()
        ui.default_recovery_directory = self.folder
        ui.default_font_size = 10.
        ui.add_style = Mock()
        ui.shell_language = Mock(text=lambda text: text)
        ui.configure_ribbon_pins = Mock()
        ui.update_ribbon_height = Mock()

        class PrintingStub(QtWidgets.QWidget):
            operation = None

            def __init__(self, owner):
                super().__init__(owner.window)

            def text(self, label):
                return label

            def apply_transfer_policy(self):
                pass

        def apply_default(unit):
            with patch('UI.main.slicer_preferences.SlicerPreferencesPage', PrintingStub):
                dialog = PreferencesDialog(ui)
            units = dialog.fields['units']
            units.setCurrentIndex(units.findData(unit))
            self.assertTrue(dialog.apply())
            self.assertEqual(preference_values(ui.settings)['units'], unit)
            dialog.deleteLater()

        self.assertEqual(manager.document_units, 'mm')
        apply_default('cm')
        self.assertEqual(manager.document_units, 'mm')  # Already open, though blank.
        observed = []
        manager.timeline_callback = lambda: (observed.append(manager.document_units), ui.model_browser.refresh(manager))
        self.assertTrue(ui.documents.new())
        self.assertEqual(manager.document_units, 'cm')
        self.assertTrue(observed and set(observed) == {'cm'})
        ui.document_tabs.setCurrentIndex(0)
        self.assertEqual(manager.document_units, 'mm')
        ui.document_tabs.setCurrentIndex(1)
        self.assertEqual(manager.document_units, 'cm')

        # Use the actual parametric native command entry and confirmation.
        manager.install_parametric_graph(FeatureGraph(), reset_history=True, allow_empty=True)
        ui.tool_tabs = QtWidgets.QTabWidget(ui.window)
        ui.operation_panel = QtWidgets.QWidget(ui.window)
        ui.operation_content = QtWidgets.QWidget(ui.operation_panel)
        group = QtWidgets.QVBoxLayout(ui.operation_content)
        ui.show_operation_panel = lambda dialog: group.addWidget(dialog)
        ui.shortcuts = []
        self.assertTrue(ui.open_primitive_command('box'))
        primitive = ui.active_operation_dialog
        for field, text in zip(primitive.dimensions + primitive.position, ('2', '3', '4', '1', '-2', '3')):
            self.assertEqual(field.suffix(), ' cm')
            self.assertTrue(field.apply_input(text))
        primitive.flush_preview()
        ok = primitive.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.assertTrue(ok.isEnabled(), primitive.message.text())
        QtTest.QTest.mouseClick(ok, QtCore.Qt.LeftButton)
        self.assertIsNone(ui.active_operation_dialog)
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        parameters = manager.parametric_graph.features[-1].parameters
        self.assertEqual(parameters['dimensions'], [20., 30., 40.])
        self.assertEqual(parameters['position'], [10., -20., 30.])
        geometry = manager.current_part
        camera = ui.camera_transition.snapshot()
        apply_default('in')
        self.assertEqual(manager.document_units, 'cm')
        self.assertIs(manager.current_part, geometry)
        self.assertEqual(ui.camera_transition.snapshot(), camera)
        np.testing.assert_allclose(tuple(geometry.bounding_box().size), (20, 30, 40), atol=1e-8)

        path = self.folder / 'cm-design.fcad'
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(path), '')):
            self.assertTrue(ui.documents.save())
        self.assertEqual(load_snapshot(path, include_units=True)[-1], 'cm')
        ui.documents.close(1)
        self.assertTrue(ui.documents.open_file(path=str(path)))
        self.assertEqual(manager.document_units, 'cm')
        np.testing.assert_allclose(tuple(manager.current_part.center()), (10, -20, 30), atol=1e-8)
        self.assertTrue(ui.documents.new())
        self.assertEqual(manager.document_units, 'in')


    def _cube_menu_click(self, action):
        ui = self.ui
        cube = ui.navigation_cube
        local = cube.rect().center()
        event = QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Mouse, local, cube.mapToGlobal(local))
        self.app.sendEvent(cube, event)
        self.app.processEvents()
        menu = ui.view_controls.cube_menu
        self.assertTrue(menu.isVisible())
        self.assertTrue(action.isEnabled())
        target = menu.actionGeometry(action).center()
        QtTest.QTest.mouseClick(menu, QtCore.Qt.LeftButton, pos=target)
        menu.hide()

    def test_z_up_assign_front_in_native_cube_and_rotate_canonical_navigation(self):
        ui = self.ui
        feature = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [4, 7, 11]})
        graph = FeatureGraph([feature])
        ui.action_manager.install_parametric_graph(graph)
        original = ui.action_manager.current_part
        ui.plotter.enable_parallel_projection()
        ui.set_standard_view('right')
        original_pose = ui.camera_transition.snapshot()
        prior_home = ui.camera_transition.home_pose = dict(original_pose)
        ui.view_controls.named['Pinned world camera'] = dict(original_pose)

        self._cube_menu_click(ui.view_controls.set_front_action)
        self.assertEqual(ui.action_manager.cube_front, 1)
        self.assertEqual(ui.camera_transition.snapshot(), original_pose)
        self.assertEqual(ui.camera_transition.home_pose, prior_home)
        self.assertEqual(ui.view_controls.named['Pinned world camera'], original_pose)
        self.assertIs(ui.action_manager.current_part, original)
        self.assertFalse(ui.action_manager.graph_undo)
        ui.set_standard_view('front')
        self.assert_axes((1, 0, 0), (0, 0, 1))
        cube = ui.navigation_cube
        center = QtCore.QRectF(cube.canvas).center().toPoint()
        self.assertEqual(cube._target_at(QtCore.QPointF(center)), ((1, 0, 0), 'Front'))
        hit = QtTest.QSignalSpy(cube.viewRequested)
        QtTest.QTest.mouseClick(cube, QtCore.Qt.LeftButton, pos=center)
        self.assertEqual(hit.count(), 1)
        self.assertEqual(hit.at(0)[0], (1, 0, 0))
        ui.set_standard_view('right')
        self.assert_axes((0, 1, 0), (0, 0, 1))
        ui.set_standard_view('top')
        self.assert_axes((0, 0, 1), (-1, 0, 0))
        self.assertEqual(cube._target_at(QtCore.QPointF(center)), ((0, 0, 1), 'Top'))

        scene = ui.view_controls.viewport_scene
        scene.set_layout('quad')
        self.assert_axes((1, 0, 0), (0, 0, 1), scene.cameras['front'])
        self.assert_axes((0, 1, 0), (0, 0, 1), scene.cameras['right'])
        self.assert_axes((0, 0, 1), (-1, 0, 0), scene.cameras['top'])
        ui.camera_transition.home()
        self.assert_axes((1, 0, 0), (0, 0, 1))  # explicit Home unchanged
        ui.view_controls.reset_home()
        ui.camera_transition.home()
        np.testing.assert_allclose(ui.plotter.camera.GetDirectionOfProjection(),
                                   -np.array((-1., 1., 1.)) / np.sqrt(3), atol=1e-8)
        before_reset = ui.camera_transition.snapshot()
        self._cube_menu_click(ui.view_controls.reset_front_action)
        self.assertEqual(ui.action_manager.cube_front, 0)
        self.assertEqual(ui.camera_transition.snapshot(), before_reset)
        self.assertNotIn('cube_front', ui.view_controls.snapshot())
        self.assertTrue(scene.reset_from_current())
        self.assert_axes((0, -1, 0), (0, 0, 1), scene.cameras['front'])

    def test_y_up_cardinal_front_saved_per_tab_and_perspective_is_refused(self):
        ui = self.ui
        ui.set_standard_view('front')  # Existing tab A remains Z up/default Front.
        ui.preferences['modeling_orientation'] = 'Y up'
        self.assertTrue(ui.documents.new())
        feature = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [4, 5, 7]})
        ui.action_manager.install_parametric_graph(FeatureGraph([feature]))
        ui.set_standard_view('right')
        ui.plotter.disable_parallel_projection()
        self.assertFalse(ui.view_controls.set_current_view_as_front())
        self.assertFalse(ui.view_controls.set_current_view_as_top())
        ui.plotter.enable_parallel_projection()
        self.assertEqual(ui.action_manager.cube_front, 0)
        ui.set_standard_view('back')
        self._cube_menu_click(ui.view_controls.set_front_action)
        self.assertEqual(ui.action_manager.cube_front, 2)
        ui.set_standard_view('front')
        self.assert_axes((0, 0, -1), (0, 1, 0))
        ui.set_standard_view('right')
        self.assert_axes((-1, 0, 0), (0, 1, 0))
        ui.set_standard_view('top')
        self.assert_axes((0, 1, 0), (0, 0, 1))
        ui.document_tabs.setCurrentIndex(0)
        self.assertEqual(ui.action_manager.cube_front, 0)
        self.assert_axes((0, -1, 0), (0, 0, 1))
        ui.document_tabs.setCurrentIndex(1)
        self.assertEqual(ui.action_manager.cube_front, 2)
        self.assert_axes((0, 1, 0), (0, 0, 1))

        path = self.folder / 'custom-front.fcad'
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(path), '')):
            self.assertTrue(ui.documents.save())
        forged = self.folder / 'older-custom-front.fcad'
        with ZipFile(path) as archive, ZipFile(forged, 'w') as output:
            for name in archive.namelist():
                value = archive.read(name)
                if name == 'manifest.json':
                    manifest = json.loads(value)
                    self.assertEqual(manifest['version'], 28)
                    manifest['version'] = 20  # otherwise valid Y-up camera schema
                    value = json.dumps(manifest)
                output.writestr(name, value)
        with self.assertRaisesRegex(ValueError, 'ViewCube Front or cylindrical Extend'):
            load_snapshot(forged)  # even on a bare load, without include_view
        *_, view = load_snapshot(path, include_view=True)
        self.assertEqual(view['cube_front'], 2)
        self.assertEqual(view['modeling_orientation'], 'Y up')
        ui.documents.close(1)
        self.assertTrue(ui.documents.open_file(path=str(path)))
        self.assertEqual(ui.action_manager.cube_front, 2)
        ui.set_standard_view('front')
        self.assert_axes((0, 0, -1), (0, 1, 0))
        self.assertAlmostEqual(ui.action_manager.current_part.volume, 140.)
        self.assertEqual(validate_document_view({'cube_front': 0}).get('cube_front'), None)
        for invalid in (True, -1, 4, 1.5, '2'):
            with self.assertRaisesRegex(ValueError, 'Invalid ViewCube front direction'):
                validate_document_view({'cube_front': invalid})


    def test_free_orthographic_front_preserves_geometry_and_drives_cube_multiview_and_projection(self):
        ui = self.ui
        step = Feature.create('Asymmetric stock', 'primitive', {
            'type': 'box', 'dimensions': [4, 5, 7], 'position': [3, 5, 9]})
        graph = FeatureGraph([step])
        ui.action_manager.install_parametric_graph(graph, reset_history=True)
        part = ui.action_manager.current_part
        outward = np.asarray((2., -4., 3.))
        outward /= np.linalg.norm(outward)
        right = np.cross((0., 0., 1.), outward)
        right /= np.linalg.norm(right)
        up = np.cross(outward, right)
        # Roll too, so checking world Z or extracting yaw cannot pass.
        roll = .41
        view_up = np.cos(roll) * up + np.sin(roll) * right
        ui.plotter.enable_parallel_projection()
        camera = ui.plotter.camera
        focus = np.asarray((6., 1., 5.))
        camera.SetFocalPoint(*focus)
        camera.SetPosition(*(focus + 40. * outward))
        camera.SetViewUp(*view_up)
        original = ui.camera_transition.snapshot()
        ui.camera_transition.home_pose = dict(original)
        ui.view_controls.named['Prior camera'] = dict(original)
        self._cube_menu_click(ui.view_controls.set_front_action)
        frame = ui.action_manager.cube_front
        self.assertIsInstance(frame, tuple)
        self.assertEqual(ui.camera_transition.snapshot(), original)
        self.assertEqual(ui.camera_transition.home_pose, original)
        self.assertEqual(ui.view_controls.named['Prior camera'], original)
        self.assertIs(ui.action_manager.current_part, part)
        self.assertIs(ui.action_manager.parametric_graph, graph)
        self.assertFalse(ui.action_manager.graph_undo)
        self.assertEqual(world_up('Z up'), (0, 0, 1))
        ui.set_standard_view('front')
        self.assert_axes(outward, view_up)
        cube = ui.navigation_cube
        center = QtCore.QRectF(cube.canvas).center().toPoint()
        direction, name = cube._target_at(QtCore.QPointF(center))
        self.assertEqual(name, 'Front')
        np.testing.assert_allclose(direction, outward, atol=1e-8)
        self.assertTrue(ui.camera_transition.step_face('right'))
        next_right = np.cross(view_up, outward)
        self.assert_axes(next_right, view_up)
        self.assertTrue(ui.camera_transition.step_face('left'))
        self.assert_axes(outward, view_up)

        hybrid = ui.view_controls.hybrid_projection
        hybrid.set_enabled(True)
        self.assertTrue(camera.GetParallelProjection())
        ui.set_standard_view('isometric')
        hybrid.refresh()
        self.assertFalse(camera.GetParallelProjection())
        ui.set_standard_view('front')
        hybrid.refresh()
        self.assertTrue(camera.GetParallelProjection())
        hybrid.set_enabled(False)
        scene = ui.view_controls.viewport_scene
        scene.set_layout('quad')
        self.assert_axes(outward, view_up, scene.cameras['front'])
        self.assert_axes(next_right, view_up, scene.cameras['right'])
        self.assert_axes(view_up, -outward, scene.cameras['top'])
        self.assertFalse(ui.view_controls.set_current_view_as_front())

    def test_set_top_and_reopen_custom_cube_without_rotating_model_or_another_tab(self):
        ui = self.ui
        ui.set_standard_view('back')
        ui.preferences['modeling_orientation'] = 'Y up'
        self.assertTrue(ui.documents.new())
        feature = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [6, 8, 11]})
        ui.action_manager.install_parametric_graph(FeatureGraph([feature]), reset_history=True)
        ui.plotter.enable_parallel_projection()
        ui.set_standard_view('right')
        ui.camera_transition.roll(1)
        prior = ui.camera_transition.snapshot()
        facing = -np.asarray(ui.plotter.camera.GetDirectionOfProjection())
        screen_up = np.asarray(ui.plotter.camera.GetViewUp())
        self._cube_menu_click(ui.view_controls.set_top_action)
        frame = ui.action_manager.cube_front
        self.assertIsInstance(frame, tuple)
        self.assertEqual(ui.camera_transition.snapshot(), prior)
        ui.set_standard_view('top')
        self.assert_axes(facing, screen_up)
        ui.set_standard_view('front')
        self.assert_axes(-screen_up, facing)
        ui.document_tabs.setCurrentIndex(0)
        self.assertEqual(ui.action_manager.cube_front, 0)
        self.assert_axes((0, 1, 0), (0, 0, 1))
        ui.document_tabs.setCurrentIndex(1)
        self.assertEqual(ui.action_manager.cube_front, frame)
        self.assert_axes(-screen_up, facing)
        path = self.folder / 'custom-top.fcad'
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(path), '')):
            self.assertTrue(ui.documents.save())
        with ZipFile(path) as archive:
            manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'], ORIENTED_VIEWCUBE_ARCHIVE_VERSION)
            self.assertEqual(manifest['view']['cube_front'], [list(vector) for vector in frame])
        ui.documents.close(1)
        self.assertEqual(ui.document_tabs.count(), 1)
        self.assertTrue(ui.documents.open_file(path=str(path)))
        self.assertEqual(ui.action_manager.cube_front, frame)
        self.assert_axes(-screen_up, facing)
        self.assertTrue(ui.view_controls.reset_front_view())
        self.assert_axes(-screen_up, facing)  # Reset is not a camera jump.
        ui.set_standard_view('front')
        self.assert_axes((0, 0, 1), (0, 1, 0))
        self.assertAlmostEqual(ui.action_manager.current_part.volume, 528.)

    def test_oriented_archive_rejects_downgrade_and_version_without_orientation(self):
        feature = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': [2, 4, 6]})
        graph = FeatureGraph([feature])
        frame = ((0., -np.sqrt(.5), np.sqrt(.5)), (0., np.sqrt(.5), np.sqrt(.5)))
        frame = tuple(tuple(float(x) for x in axis) for axis in frame)
        valid = self.folder / 'oriented.fcad'
        save_snapshot(valid, graph.latest_solid, [], [], feature_graph=graph, view={'cube_front': frame})
        self.assertEqual(load_snapshot(valid, include_view=True)[-1]['cube_front'], frame)
        for label, amend in (
                ('downgraded', lambda m: m.update(version=28)),
                ('not-present', lambda m: m['view'].pop('cube_front')),
                ('nonorthogonal', lambda m: m['view'].update(cube_front=[[0., 1., 0.], [0., 1., 0.]]))):
            with self.subTest(archive=label):
                forged = self.folder / (label + '.fcad')
                with ZipFile(valid) as inp, ZipFile(forged, 'w') as out:
                    for name in inp.namelist():
                        entry = inp.read(name)
                        if name == 'manifest.json':
                            data = json.loads(entry)
                            amend(data)
                            entry = json.dumps(data)
                        out.writestr(name, entry)
                with self.assertRaisesRegex(ValueError, 'ViewCube'):
                    load_snapshot(forged)  # validation is not conditional on requesting view data


class CameraFrameModelTest(unittest.TestCase):
    def test_invalid_finite_axes_and_world_roundtrip(self):
        for invalid in (
                ((0., 0., 0.), (0., 0., 1.)), ((0., 0., 1.), (0., 0., -1.)),
                ((1., 0., 0.), (0., float('inf'), 0.)), ((True, 0., 0.), (0., 0., 1.)),
                ((1.e309, 0., 0.), (0., 0., 1.)), ((1., 0., 0.), [.01, 1., 0.]),
        ):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, 'Invalid ViewCube camera axes'):
                validate_cube_front(invalid)
        camera = pv.Camera()
        camera.ParallelProjectionOn()
        camera.SetPosition(12., -3., 9.)
        camera.SetFocalPoint(7., 4., 2.)
        camera.SetViewUp(2., 4., 8.)  # Deliberately skewed before orthogonalization.
        for mode in ('Z up', 'Y up'):
            front_frame = front_from_camera(camera, mode)
            top_frame = front_from_camera(camera, mode, align='top')
            self.assertIsNotNone(front_frame)
            self.assertIsNotNone(top_frame)
            self.assertFalse(equivalent_cube_front(front_frame, top_frame))
            for front in (0, 1, 2, 3, front_frame, top_frame):
                for axis in ((2., -5., 4.), (0., 1., -2.), (0., 0., 1.)):
                    np.testing.assert_allclose(from_world(to_world(axis, mode, front), mode, front), axis, atol=1.e-10)
            f_direction, f_up = standard_axes('front', mode, front_frame)
            t_direction, t_up = standard_axes('top', mode, top_frame)
            np.testing.assert_allclose(f_direction, t_direction)
            np.testing.assert_allclose(f_up, t_up)
            self.assertAlmostEqual(np.dot(f_direction, f_up), 0.)
        camera.ParallelProjectionOff()
        self.assertIsNone(front_from_camera(camera, 'Z up'))
