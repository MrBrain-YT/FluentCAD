"""Drive the real Measure panel with CAD picks in a native VTK renderer."""
import os
from pathlib import Path
import math
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtGui, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.content import LayoutManager
from UI.main.measure_dialog import MeasureDialog
from UI.main.operation_panel import OperationPanel
from UI.main.view_controls import ViewControls
from UI.main.viewport_focus import ViewportFocus
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.multi_view_scene import MultiViewScene
from UI.model.viewport_layout import viewport_panes


class RenderedMeasureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        plotter = self.native = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        layout = self.layout = LayoutManager.__new__(LayoutManager)
        layout.window = QtWidgets.QMainWindow()
        self.addCleanup(self.close_window)
        layout.viewport = QtWidgets.QWidget(layout.window)
        layout.window.setCentralWidget(layout.viewport)
        layout.window.resize(1000, 660)
        layout.plotter = QtWidgets.QWidget(layout.viewport)
        layout.plotter.resize(600, 440)
        manager = self.manager = ActionManager(plotter)
        layout.action_manager = manager
        first = Feature.create('Bracket', 'primitive', {'type': 'box', 'dimensions': [6, 4, 3]})
        datum = Feature.create('Offset', 'datum_plane', {'origin': [0, 0, 4]})
        self.graph = FeatureGraph([first, datum])
        manager.install_parametric_graph(self.graph)
        self.part = manager.current_part
        self.center = np.array(tuple(self.part.center()))
        layout.tool_tabs = QtWidgets.QTabWidget(layout.window)
        layout.model_commands = QtWidgets.QWidget(layout.window)
        layout.timeline_preview = None
        layout.shortcuts = []
        layout.shortcut_registry = {}
        layout.panel_inputs = Mock(active_dialog=None)
        layout.update_tool_state = Mock()
        layout.report_status = Mock()
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        layout.settings = QtCore.QSettings(str(Path(holder.name) / 'settings.ini'), QtCore.QSettings.IniFormat)
        layout.operation_panel = panel = OperationPanel(layout.viewport)
        main = QtWidgets.QVBoxLayout(panel)
        layout.operation_title = panel.title = QtWidgets.QToolButton(panel)
        panel.title.setCheckable(True)
        main.addWidget(panel.title)
        layout.operation_scroll = panel.scroll = QtWidgets.QScrollArea(panel)
        panel.scroll.setWidgetResizable(True)
        layout.operation_content = panel.content = QtWidgets.QWidget()
        QtWidgets.QVBoxLayout(panel.content)
        panel.scroll.setWidget(panel.content)
        main.addWidget(panel.scroll)
        panel.footer = QtWidgets.QWidget(panel)
        QtWidgets.QVBoxLayout(panel.footer)
        main.addWidget(panel.footer)
        panel.hide()
        layout.window.show()
        self.app.processEvents()

        camera = self.native.camera
        camera.SetFocalPoint(*self.center)
        camera.SetPosition(*tuple(self.center + (0., 0., 14.)))
        camera.SetParallelProjection(True)
        camera.SetParallelScale(6.)
        camera.SetViewUp(0., 1., 0.)
        plotter.reset_camera_clipping_range()

    def move(self, offset):
        renderer = self.native.renderer
        point = tuple(self.center + offset)
        renderer.SetWorldPoint(*point, 1.)
        renderer.WorldToDisplay()
        x, y = renderer.GetDisplayPoint()[:2]
        window = self.native.iren.interactor
        window.SetEventPosition(round(x), round(y))

    def test_hotkey_panel_preserves_history_selection_and_persisted_options(self):
        layout, manager = self.layout, self.manager
        self.native.show(auto_close=False)
        menu = QtWidgets.QMenu(layout.window)
        layout.command_actions = {key: menu.addAction(key) for key in ('extrude', 'hole', 'press_pull', 'inspect', 'fit')}
        layout.command_actions['inspect'].triggered.connect(layout.open_measure)
        layout.register_design_shortcuts()
        keyboard, default = layout.shortcut_registry['Measure']
        self.assertEqual(default, 'I')
        manager.selected_face_ids.add(0)
        manager.selected_face_id = 0
        self.addCleanup(lambda: self.close_active())
        with patch.object(manager, 'commit_result', wraps=manager.commit_result) as commit:
            keyboard.activated.emit()
            dialog = layout.active_operation_dialog
            self.assertIsInstance(dialog, MeasureDialog)
            self.assertTrue(manager.interaction_locked)
            self.assertFalse(keyboard.isEnabled())
            self.assertIs(layout.operation_panel.hosted_buttons[0], dialog)
            self.assertEqual(dialog.targets[0].identity, 0)
            dialog.clear_slot(0)
            dialog.mode.setCurrentIndex(dialog.mode.findData('vertex'))
            self.move((-3., -2., 1.5))
            manager._on_hover()
            self.assertIn('measure_hover', self.native.actors)
            self.assertIsNone(dialog.targets[0])
            manager._on_click()
            self.assertNotIn('measure_hover', self.native.actors)
            self.move((3., 2., 1.5))
            manager._on_click()
            self.assertAlmostEqual(dialog.measurement.distance_mm, np.hypot(6., 4.))
            np.testing.assert_allclose(dialog.measurement.xyz_delta_mm, (6., 4., 0.))
            self.assertIn('measure_minimum', self.native.actors)
            self.assertFalse(self.native.actors['measure_minimum'].GetPickable())
            labels = [prop for prop in self.native.renderer.GetViewProps()
                      if prop.IsA('vtkBillboardTextActor3D')]
            self.assertEqual(len(labels), 1)
            label = labels[0]
            self.assertEqual(label.GetInput(), '7.211 mm')
            self.assertFalse(label.GetPickable())
            self.assertFalse(label.GetUseBounds())
            self.assertIs(manager.current_part, self.part)
            self.assertIs(manager.parametric_graph, self.graph)
            self.assertEqual(manager.selected_face_ids, {0})
            self.assertEqual(manager.selected_vertices, {})
            dialog.precision.setValue(6)
            dialog.angle_precision.setValue(5)
            dialog.secondary.setCurrentIndex(dialog.secondary.findData('cm'))
            dialog.delta.setChecked(False)
            self.assertEqual(label.GetInput(), '7.211103 mm (0.721110 cm)')
            layout.cancel_selection()
            self.assertFalse(self.native.renderer.HasViewProp(label))
            self.assertTrue(keyboard.isEnabled())
            self.assertFalse(manager.interaction_locked)
            self.assertIsNone(manager.operation_scene_hover)
            self.assertIsNone(manager.operation_scene_click)
            self.assertTrue(layout.operation_panel.isHidden())
            self.assertFalse(any(name.startswith('measure_') for name in self.native.actors))
            self.assertFalse(manager.graph_undo or manager.undo_stack)
            commit.assert_not_called()
        self.assertTrue(layout.open_measure())
        again = layout.active_operation_dialog
        self.assertEqual(again.display_options(), {'precision': 6, 'angle_precision': 5, 'secondary_unit': 'cm', 'xyz_delta': False,
                                                   'show_snaps': False})
        again.buttons.button(QtWidgets.QDialogButtonBox.Close).click()
        self.assertIsNone(layout.active_operation_dialog)
        self.assertEqual(manager.selected_face_ids, {0})

    def test_point_feedback_is_visible_on_front_surface_and_clears(self):
        import vtk

        layout, manager = self.layout, self.manager
        self.native.show(auto_close=False)
        self.addCleanup(self.close_active)

        def center_matches(expected):
            frame = self.native.screenshot(return_img=True)[..., :3].astype(int)
            x, y = self.native.iren.interactor.GetEventPosition()
            row = frame.shape[0] - 1 - y
            region = frame[row - 3:row + 4, x - 3:x + 4]
            return np.count_nonzero(np.max(np.abs(region - expected), axis=2) < 32)

        def verify_depth_bias(actor):
            units = vtk.reference(0.)
            actor.GetMapper().GetRelativeCoincidentTopologyPointOffsetParameter(units)
            self.assertLess(float(units), 0.)
            self.assertFalse(actor.GetPickable())

        # Exercise the actual BREP vertex picker as well as an exact
        # model-derived point coincident with the middle of a front face.
        for point, co_planar in (((-3., -2., 1.5), False), ((0., 0., 1.5), True)):
            with self.subTest(point=point):
                world = tuple(self.center + point)
                layout.mass_analysis = Mock(pick=Mock(return_value=world)) if co_planar else None
                self.assertTrue(layout.open_measure())
                dialog = layout.active_operation_dialog
                dialog.mode.setCurrentIndex(dialog.mode.findData('vertex'))
                self.move(point)
                manager._on_hover()
                verify_depth_bias(self.native.actors['measure_hover'])
                self.assertGreater(center_matches((233, 239, 255)), 18)
                manager._on_click()
                self.assertEqual(dialog.targets[0].identity, world)
                self.assertNotIn('measure_hover', self.native.actors)
                verify_depth_bias(self.native.actors['measure_point_0'])
                self.assertGreater(center_matches((73, 212, 170)), 18)
                layout.cancel_selection()
                self.assertFalse(any(name.startswith('measure_') for name in self.native.actors))
                self.assertEqual(center_matches((73, 212, 170)), 0)

    def test_real_promoted_panes_measure_orthogonal_faces_and_share_annotations(self):
        layout, manager = self.layout, self.manager
        scene = MultiViewScene(self.native)
        self.addCleanup(lambda: scene.set_layout('single'))
        scene.set_layout('quad')
        self.native.show(auto_close=False)
        self.assertTrue(layout.open_measure())
        self.addCleanup(lambda: self.close_active())
        dialog = layout.active_operation_dialog
        self.assertTrue(ViewControls._camera_commands_allowed(Mock(owner=layout)))
        dialog.mode.setCurrentIndex(dialog.mode.findData('face'))
        focus = ViewportFocus(layout.plotter, scene, lambda: ViewControls._camera_commands_allowed(Mock(owner=layout)))
        self.addCleanup(lambda: layout.plotter.removeEventFilter(focus))

        def press_quadrant(key):
            pane = next(pane for pane in viewport_panes(scene.layout) if pane.key == key)
            x0, y0, x1, y1 = pane.bounds
            point = QtCore.QPointF((x0 + x1) / 2 * layout.plotter.width(),
                                   (1 - (y0 + y1) / 2) * layout.plotter.height())
            event = QtGui.QMouseEvent(QtCore.QEvent.MouseButtonPress, point, point,
                                      QtCore.Qt.LeftButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
            self.assertFalse(focus.eventFilter(layout.plotter, event))
            self.assertEqual(scene.active, key)

        press_quadrant('top')
        self.move((0., 0., 1.5))
        manager._on_click()
        press_quadrant('right')
        self.move((3., 0., 0.))
        manager._on_click()
        self.assertAlmostEqual(dialog.measurement.angle_deg, 90.)
        self.assertAlmostEqual(dialog.measurement.distance_mm, 0.)
        angle_row = dialog.results.topLevelItem(0).child(1)
        original_opacity = self.native.actors['measure_selection_0'].GetProperty().GetOpacity()
        dialog.results.itemEntered.emit(angle_row, 0)
        labels = [prop for prop in self.native.renderer.GetViewProps()
                  if prop.IsA('vtkBillboardTextActor3D') and prop.GetInput() == '90.000°']
        self.assertEqual(len(labels), 1)
        label = labels[0]
        self.assertFalse(label.GetPickable())
        self.assertFalse(label.GetUseBounds())
        self.assertGreater(self.native.actors['measure_selection_0'].GetProperty().GetOpacity(), original_opacity)
        self.app.sendEvent(dialog.results.viewport(), QtCore.QEvent(QtCore.QEvent.Leave))
        self.assertFalse(self.native.renderer.HasViewProp(label))
        self.assertEqual(self.native.actors['measure_selection_0'].GetProperty().GetOpacity(), original_opacity)
        scene.sync()
        for pane in scene.secondary.values():
            actor = pane.mirror.actor('measure_selection_0')
            self.assertIsNotNone(actor)
            self.assertFalse(actor.GetPickable())
            self.assertFalse(actor.GetUseBounds())
        layout.cancel_selection()
        scene.sync()
        self.assertTrue(all(pane.mirror.actor('measure_selection_0') is None
                            for pane in scene.secondary.values()))

    def test_profile_only_document_measures_an_annulus_without_mutating_the_sketch(self):
        layout, manager = self.layout, self.manager
        datum = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Ring', 'planar_sketch', {'entities': [
            {'type': 'circle', 'center': [0, 0], 'radius': 4.},
            {'type': 'circle', 'center': [0, 0], 'radius': 2.},
        ]}, datum.id)
        graph = FeatureGraph([datum, sketch])
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.assertIsNone(manager.current_part)
        manager.show_parametric_profiles(sketch.id)
        self.native.reset_camera_clipping_range()
        self.native.show(auto_close=False)
        profile_index = next(i for i, profile in enumerate(manager.profiles)
                             if len(profile['face'].wires()) == 2)
        self.move((3., 0., 0.))
        manager._on_click()
        self.assertEqual(manager.selected_profile_indices, [profile_index])
        self.assertTrue(layout.open_measure())
        dialog = layout.active_operation_dialog
        self.assertEqual(dialog.targets[0].kind, 'profile')
        self.assertEqual(dialog.targets[0].identity, profile_index)
        self.assertIn(f'Loop Length: {12. * math.pi:.3f} mm', dialog._copy_text)
        self.assertIn(f'Area: {12. * math.pi:.3f} mm²', dialog._copy_text)
        self.assertIn('measure_selection_0', self.native.actors)
        dialog.mode.setCurrentIndex(dialog.mode.findData('profile'))
        dialog.clear_slot(0)
        actor = self.native.actors[manager.profiles[profile_index]['name']]
        actor.SetVisibility(False)
        manager._on_click()
        self.assertFalse(any(dialog.targets))
        actor.SetVisibility(True)
        manager._on_hover()
        self.assertIn('measure_hover', self.native.actors)
        manager._on_click()
        self.assertEqual(dialog.targets[0].identity, profile_index)
        layout.cancel_selection()
        self.assertEqual(manager.selected_profile_indices, [profile_index])
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo or manager.undo_stack)

    def test_hidden_model_geometry_cannot_be_measured(self):
        self.native.show(auto_close=False)
        actor = self.native.actors['main_part']
        actor.SetVisibility(False)
        self.manager.selected_face_ids.add(0)
        self.manager.selected_face_id = 0
        self.assertTrue(self.layout.open_measure())
        self.addCleanup(lambda: self.close_active())
        dialog = self.layout.active_operation_dialog
        self.move((0., 0., 1.5))
        self.manager._on_hover()
        self.manager._on_click()
        self.assertFalse(any(dialog.targets))
        self.assertNotIn('measure_hover', self.native.actors)
        actor.SetVisibility(True)
        self.manager._on_click()
        self.assertEqual(dialog.targets[0].kind, 'face')
        self.assertIn('Area: 24.000 mm²', dialog._copy_text)

    def test_exact_snaps_pin_hide_measure_and_cleanup_through_canvas(self):
        layout, manager = self.layout, self.manager
        self.native.show(auto_close=False)
        self.assertTrue(layout.open_measure())
        self.addCleanup(self.close_active)
        dialog = layout.active_operation_dialog
        dialog.show_snaps.click()

        def modifier(key, pressed, flags=QtCore.Qt.NoModifier):
            event = QtGui.QKeyEvent(QtCore.QEvent.KeyPress if pressed else QtCore.QEvent.KeyRelease,
                                    key, flags)
            self.app.sendEvent(layout.plotter, event)

        self.move((0., 0., 1.5))
        manager._on_hover()
        actor = self.native.actors['measure_snaps']
        self.assertFalse(actor.GetPickable())
        self.assertFalse(actor.GetUseBounds())
        self.assertEqual(actor.GetMapper().GetInput().GetNumberOfPoints(), 9)
        manager._on_hover()
        self.assertIs(self.native.actors['measure_snaps'], actor)
        manager._on_click()
        self.assertEqual(dialog.targets[0].kind, 'vertex')
        np.testing.assert_allclose(dialog.targets[0].identity, self.center + (0., 0., 1.5), atol=1e-10)
        self.assertIs(self.native.actors['measure_snaps'], actor)

        modifier(QtCore.Qt.Key_Shift, True)
        self.assertNotIn('measure_snaps', self.native.actors)
        self.assertIn('measure_hover', self.native.actors)  # Normal face, not the already selected center.
        modifier(QtCore.Qt.Key_Shift, False)
        self.assertIn('measure_snaps', self.native.actors)

        modifier(QtCore.Qt.Key_Control, True)
        self.move((5., 0., 1.5))  # Empty canvas outside of the box silhouette.
        dialog.scene_hover(QtCore.Qt.ControlModifier)
        self.assertIn('measure_snaps', self.native.actors)
        modifier(QtCore.Qt.Key_Control, False)
        self.assertNotIn('measure_snaps', self.native.actors)

        self.move((0., 2., 1.5))
        manager._on_click()
        np.testing.assert_allclose(dialog.targets[1].identity, self.center + (0., 2., 1.5), atol=1e-10)
        self.assertAlmostEqual(dialog.measurement.distance_mm, 2.)
        self.app.sendEvent(layout.plotter, QtCore.QEvent(QtCore.QEvent.Leave))
        self.assertNotIn('measure_snaps', self.native.actors)
        self.move((0., 0., 1.5))
        manager._on_hover()
        self.assertIn('measure_snaps', self.native.actors)
        layout.cancel_selection()
        self.assertFalse(any(name.startswith('measure_') for name in self.native.actors))
        self.assertIs(manager.current_part, self.part)
        self.assertIs(manager.parametric_graph, self.graph)
        self.assertTrue(layout.open_measure())
        self.assertTrue(layout.active_operation_dialog.show_snaps.isChecked())

    def close_window(self):
        # Release native Qt children while the plotter and its fixtures are
        # still alive. Do not leave postponed widget destruction to a later
        # test's modal event loop.
        self.close_active()
        window = self.layout.window
        self.layout.operation_panel._layout_timer.stop()
        window.close()
        window.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(window, QtCore.QEvent.DeferredDelete)

    def close_active(self):
        if (dialog := getattr(self.layout, 'active_operation_dialog', None)) is not None:
            dialog.reject()


if __name__ == '__main__':
    unittest.main()
