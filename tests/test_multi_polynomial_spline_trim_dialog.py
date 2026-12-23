"""Viewport multi-selection, invalid review and one-transaction cutout history."""

import unittest
from unittest.mock import Mock

import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.main.trim_surface_dialog import MultipleSplineTrimDialog
from UI.model.ActionManager import ActionManager
from test_multi_polynomial_spline_trim_graph import multi_model
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_trim_polynomial_spline_dialog import profile_reference


class MultiSplineTrimDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_review_of_two_saved_holes_is_editable_and_transactional(self):
        graph, support, _plane, first, second, _example = multi_model()
        plotter = pv.Plotter(off_screen=True, window_size=(480, 380))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        owner.plotter = plotter
        owner.report_status = Mock()
        manager = owner.action_manager = ActionManager(plotter)
        browser = owner.model_browser = ModelBrowser(owner.window)
        scene = owner.surface_body_scene = SurfaceBodyScene(plotter)
        browser.command_requested.connect(owner.run_browser_command)
        self.addCleanup(browser.command_requested.disconnect)

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        self.addCleanup(setattr, manager, 'timeline_callback', lambda: None)
        self.assertIsNot(manager.install_parametric_graph(graph, reset_history=True), False)
        refresh()
        for sketch in (first, second):
            manager.show_browser_sketch(sketch.id)
        first_at, second_at = (next(i for i, profile in enumerate(manager.profiles)
                                   if profile.get('sketch_id') == step.id) for step in (first, second))
        manager.select_scene_target(('profile', second_at))
        manager.select_scene_target(('profile', first_at), extend=True)
        self.assertEqual(set(manager.extrusion_profile_indices()), {first_at, second_at})
        plotter.show(auto_close=False)
        parent_actor = scene.actors[support.id]
        preview_name = 'planar-trim-result-preview'
        action_menu = browser._object_menu(browser.item_for_object_key(('surface_body', support.id)))
        self.addCleanup(action_menu.deleteLater)
        command = next(action for action in action_menu.actions() if action.text() == 'Trim Spline Surface with Sketch…')

        def selection(dialog, *, commit):
            self.assertIsInstance(dialog, MultipleSplineTrimDialog)
            self.assertTrue(dialog.property('anchorUnderCube'))
            self.assertEqual([dialog.profile.item(i).text() for i in range(dialog.profile.count())],
                             [first.name, second.name])
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.assertIn(preview_name, plotter.actors)
            self.assertFalse(plotter.actors[preview_name].GetPickable())
            okay = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)

            dialog.operation.setCurrentIndex(dialog.operation.findData('keep'))
            self.assertIsNone(dialog.candidate)
            self.assertNotIn(preview_name, plotter.actors)
            self.assertFalse(okay.isEnabled())
            self.assertIn('one profile to keep', dialog.message.text())
            dialog.profile.item(1).setCheckState(QtCore.Qt.Unchecked)
            self.assertIsNotNone(dialog.candidate)
            self.assertTrue(okay.isEnabled())
            dialog.profile.item(0).setCheckState(QtCore.Qt.Unchecked)
            self.assertIsNone(dialog.candidate)
            self.assertFalse(okay.isEnabled())
            self.assertIn('at least one saved trim profile', dialog.message.text())

            for i in (0, 1):
                dialog.profile.item(i).setCheckState(QtCore.Qt.Checked)
            dialog.operation.setCurrentIndex(dialog.operation.findData('remove'))
            self.assertIsNotNone(dialog.candidate)
            self.assertIs(manager.parametric_graph, graph)
            self.assertIs(scene.actors[support.id], parent_actor)
            dialog.accept() if commit else dialog.reject()
            return dialog.result()

        owner.exec_viewport_tool = lambda dialog: selection(dialog, commit=False)
        command.trigger()
        self.assertIs(manager.parametric_graph, graph)
        self.assertNotIn(preview_name, plotter.actors)
        owner.exec_viewport_tool = lambda dialog: selection(dialog, commit=True)
        command.trigger()
        built = manager.parametric_graph
        step = built.features[-1]
        self.assertEqual(step.parameters['profiles'], [profile_reference(built, sketch) for sketch in (first, second)])
        self.assertEqual(len(built.results[step.id].face.inner_wires()), 2)
        self.assertIs(scene.actors[support.id], parent_actor)
        self.assertNotIn(preview_name, plotter.actors)

        manager.clear_scene_selection()
        def shorten(dialog):
            self.assertIsInstance(dialog, MultipleSplineTrimDialog)
            self.assertEqual(len(dialog.selected_profiles()), 2)
            dialog.profile.item(0).setCheckState(QtCore.Qt.Unchecked)
            self.assertIsNotNone(dialog.candidate)
            dialog.accept()
            return dialog.result()

        owner.exec_viewport_tool = shorten
        self.assertTrue(owner.edit_feature_settings(step))
        current = manager.parametric_graph
        self.assertEqual(current.features[-1].id, step.id)
        self.assertEqual(current.features[-1].parameters['profiles'], [profile_reference(current, second)])
        self.assertEqual(len(current.results[step.id].face.inner_wires()), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.parametric_graph.results[step.id].face.inner_wires()), 2)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(step.id, manager.parametric_graph.results)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(len(manager.parametric_graph.results[step.id].face.inner_wires()), 2)
        self.assertNotIn(preview_name, plotter.actors)
