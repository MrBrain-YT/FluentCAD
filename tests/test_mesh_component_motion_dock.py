"""Live docked mesh-only pose preview, Cancel, capture, edit, and Timeline."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.mesh_component_motion_dialog import position_mesh_component
from UI.main.mesh_scene import MeshScene
from UI.main.timeline_preview import TimelinePreview
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.mesh_component_document import MeshComponentFrames, attach_mesh_import
from test_mesh_component_document import mesh_at
from test_parts_list import host_viewport_forms
from test_sketch_scene_constraints import dispose_viewport_test_widget


class MeshPositionDockTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        owner = self.owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        owner.plotter = self.plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(self.plotter.close)
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        host_viewport_forms(owner)
        self.manager = owner.action_manager = ActionManager(self.plotter)
        self.manager.document_units = 'cm'
        self.scene = owner.mesh_scene = MeshScene(self.plotter)
        self.browser = owner.model_browser
        owner.report_status = Mock()
        owner.update_tool_state = Mock()
        owner.documents = SimpleNamespace(current=object(), refresh=Mock())
        a = Feature.create('Scan', 'component_create', new_component_parameters('Part Scan'))
        b = Feature.create('Other', 'component_create', new_component_parameters('Other'))
        self.graph = FeatureGraph([a, b])
        self.occurrence = self.graph.results[a.id].occurrence.identity
        self.other_occurrence = self.graph.results[b.id].occurrence.identity
        frames = MeshComponentFrames(self.graph)
        self.mesh = attach_mesh_import(mesh_at((1., 2., 3.)), self.occurrence, frames)
        self.other = attach_mesh_import(mesh_at((8., 7., 6.)), self.other_occurrence, frames)
        self.manager.install_parametric_graph(self.graph, record=False, allow_empty=True)
        self.scene.refresh_component_frames(self.graph)
        self.scene.install((self.mesh, self.other))
        self.browser.refresh(self.manager)
        self.browser.set_mesh_rows(self.scene.meshes)
        self.actor = self.scene.actors[self.mesh.identity]
        self.other_actor = self.scene.actors[self.other.identity]
        self.manager.timeline_callback = lambda: (self.browser.refresh(self.manager),
                                                  owner.sync_mesh_component_frames())
        self.addCleanup(setattr, self.manager, 'timeline_callback', lambda: None)
        self.plotter.show(auto_close=False)
        self.scene.plotter.reset_camera_clipping_range()

    def compare_point(self, expected):
        np.testing.assert_allclose(self.actor.GetMatrix().MultiplyPoint((1., 2., 3., 1.)), expected, atol=1e-10)
        np.testing.assert_allclose(self.other_actor.GetMatrix().MultiplyPoint((1., 2., 3., 1.)), (1., 2., 3., 1.))
        self.assertIs(self.scene.actors[self.mesh.identity], self.actor)

    def run_docked(self, action, *, feature=None, old_x=0., new_x=2.):
        observed, errors = [], []
        expected_current = self.manager.parametric_graph
        watcher = QtCore.QTimer(self.owner.window, interval=10)
        safety = QtCore.QTimer(self.owner.window, singleShot=True, interval=6000)

        def close_tool():
            if panel := self.owner.panel_inputs.active_dialog:
                panel.reject()

        def drive():
            dialog = self.owner.panel_inputs.active_dialog
            if dialog is None or observed:
                return
            observed.append(dialog.objectName())
            try:
                self.assertEqual(dialog.objectName(), 'meshComponentPose')
                self.assertFalse(dialog.isWindow())
                self.assertGreater(self.owner.operation_panel.y(), self.owner.navigation_cube.geometry().bottom())
                self.assertEqual(dialog.translation[0].suffix(), ' cm')
                self.assertAlmostEqual(dialog.translation[0].value(), old_x)
                dialog.translation[0].setValue(new_x)
                if feature is None:
                    dialog.rotation[2].setValue(90.)
                self.assertIs(self.manager.parametric_graph, expected_current)
                self.compare_point((new_x * 10. - 2., 1., 3., 1.))
                self.assertFalse(self.actor.GetPickable())
                if action == 'stale':
                    self.owner.documents.current = object()
                buttons = self.owner.operation_panel.hosted_buttons[2]
                if action == 'cancel':
                    buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()
                else:
                    self.assertTrue(dialog.capture.isEnabled())
                    buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            except BaseException as exc:
                errors.append(exc)
                dialog.reject()

        watcher.timeout.connect(drive)
        safety.timeout.connect(close_tool)
        watcher.start()
        safety.start()
        try:
            if feature is None:
                result = position_mesh_component(self.owner, self.occurrence)
            else:
                result = self.owner.edit_feature_settings(feature)
        finally:
            watcher.stop()
            safety.stop()
            dispose_viewport_test_widget(watcher)
            dispose_viewport_test_widget(safety)
        if errors:
            raise errors[0]
        self.assertEqual(observed, ['meshComponentPose'])
        return result

    def test_preview_cancel_document_switch_then_commit_undo_redo_and_edit(self):
        initial_data = self.graph.to_data()
        self.assertFalse(self.run_docked('cancel'))
        self.compare_point((1., 2., 3., 1.))
        self.assertFalse(self.run_docked('stale'))
        self.compare_point((1., 2., 3., 1.))
        self.assertEqual(self.manager.parametric_graph.to_data(), initial_data)
        self.assertTrue(self.run_docked('capture'))
        self.compare_point((18., 1., 3., 1.))
        self.assertEqual(len(self.manager.graph_undo), 1)
        captured = self.manager.parametric_graph.features[-1]
        self.assertTrue(self.owner.can_edit_feature(captured))
        self.assertTrue(self.manager.undo_solid())
        self.compare_point((1., 2., 3., 1.))
        self.assertTrue(self.manager.redo_solid())
        self.compare_point((18., 1., 3., 1.))
        self.assertTrue(self.run_docked('capture', feature=captured, old_x=2., new_x=4.))
        self.compare_point((38., 1., 3., 1.))
        self.assertEqual(self.manager.parametric_graph.features[-1].id, captured.id)
        self.assertTrue(self.manager.undo_solid())
        self.compare_point((18., 1., 3., 1.))
        view = TimelinePreview(self.manager, meshes=self.scene)
        try:
            view.show(2)
            self.compare_point((1., 2., 3., 1.))
            view.show(3)
            self.compare_point((18., 1., 3., 1.))
        finally:
            view.close()
        self.compare_point((18., 1., 3., 1.))
        self.assertEqual(self.scene.meshes, (self.mesh, self.other))

    def test_component_axes_translation_and_pivot_use_installed_orientation(self):
        from unittest.mock import patch

        self.assertTrue(self.run_docked('capture'))
        rotated = self.manager.parametric_graph
        before = self.scene.meshes
        calls = []

        def adjust(dialog):
            calls.append(dialog.objectName())
            self.assertEqual(dialog.pivot.count(), 3)
            dialog.pivot.setCurrentIndex(dialog.pivot.findData('bounds'))
            from UI.model.mesh_component_document import MeshComponentFrames, project_mesh
            shown = project_mesh(self.mesh, MeshComponentFrames(rotated)).geometry.points
            np.testing.assert_allclose(dialog.origin_choices['bounds'],
                                       (shown.min(axis=0) + shown.max(axis=0)) * .5, atol=1e-12)
            dialog.space.setCurrentIndex(dialog.space.findData(True))
            dialog.translation[0].setValue(2.)
            np.testing.assert_allclose(dialog.options().translation, (0., 20., 0.), atol=1e-12)
            self.compare_point((18., 21., 3., 1.))
            # Merely changing the displayed coordinate basis cannot change
            # the world-space preview or accumulated component motion.
            dialog.space.setCurrentIndex(dialog.space.findData(False))
            self.assertAlmostEqual(dialog.translation[1].value(), 2.)
            self.compare_point((18., 21., 3., 1.))
            self.assertIs(self.manager.parametric_graph, rotated)
            return QtWidgets.QDialog.Accepted

        with patch.object(self.owner, 'exec_viewport_tool', side_effect=adjust):
            self.assertTrue(position_mesh_component(self.owner, self.occurrence))
        self.assertEqual(calls, ['meshComponentPose'])
        self.compare_point((18., 21., 3., 1.))
        self.assertIs(self.scene.meshes, before)
        self.assertTrue(self.manager.undo_solid())
        self.compare_point((18., 1., 3., 1.))
