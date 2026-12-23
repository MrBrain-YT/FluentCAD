"""A live split transaction previews and edits both spline bodies together."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import pyvista as pv
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.split_projected_spline_dialog import PREVIEWS, ProjectedSplineSplitDialog
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.feature_graph import Feature
from UI.model.ActionManager import ActionManager
from UI.model.split_projected_spline import SPLIT_PROJECTED_SPLINE_INNER, SPLIT_PROJECTED_SPLINE_KIND
from test_concave_spline_trim_dialog import profile_feature
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_trim_polynomial_spline_conic_dialog import fixture
from test_trim_polynomial_spline_dialog import profile_reference
from test_trim_polynomial_spline_polygon import integrated_area


def two_options():
    graph, source, round_sketch = fixture()
    plane = graph.features[-2]
    replacement = profile_feature('Rectangular replacement', ((3.3, 3.), (5.8, 3.), (5.8, 4.9), (3.3, 4.9)), plane)
    outsider = profile_feature('Crosses outer boundary', ((1., 1.), (2.5, 1.), (2.5, 5.9), (1., 5.9)), plane)
    marked = Feature.create('New marker', 'datum_plane', {'origin': [0., 0., 1.]})
    return graph.inserting(len(graph.features), [replacement, outsider, marked]), source, round_sketch, replacement, outsider


class ProjectedSplineSplitDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def install(self, graph):
        plotter = pv.Plotter(off_screen=True, window_size=(500, 400))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        owner.plotter = plotter
        owner.report_status = Mock()
        manager = owner.action_manager = ActionManager(plotter)
        browser = owner.model_browser = ModelBrowser(owner.window)
        owner.surface_body_scene = SurfaceBodyScene(plotter)
        browser.command_requested.connect(owner.run_browser_command)

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        self.addCleanup(setattr, manager, 'timeline_callback', lambda: None)
        self.assertIsNot(manager.install_parametric_graph(graph, reset_history=True), False)
        refresh()
        plotter.show(auto_close=False)
        return owner

    @staticmethod
    def select(owner, sketch):
        manager = owner.action_manager
        manager.show_browser_sketch(sketch.id)
        chosen = next(i for i, row in enumerate(manager.profiles) if row.get('sketch_id') == sketch.id)
        manager.select_scene_target(('profile', chosen))

    def previews(self, owner, expected):
        for name, _color in PREVIEWS:
            self.assertEqual(name in owner.plotter.actors, expected)
            if expected:
                self.assertFalse(owner.plotter.actors[name].GetPickable())

    def test_browser_two_previews_one_undo_and_replacement_via_inside_row(self):
        graph, source, circle, rectangle, outsider = two_options()
        owner = self.install(graph)
        manager = owner.action_manager
        browser = owner.model_browser
        scene = owner.surface_body_scene
        original_actor = scene.actors[source.id]
        menu = browser._object_menu(browser.item_for_object_key(('surface_body', source.id)))
        self.addCleanup(menu.deleteLater)
        command = next(action for action in menu.actions() if action.text() == 'Split Spline Surface with Sketch…')
        command.trigger()
        self.assertIn('exactly one visible profile', owner.report_status.call_args.args[0])
        self.assertIs(manager.parametric_graph, graph)
        self.select(owner, outsider)

        def invalid(dialog):
            self.assertIsInstance(dialog, ProjectedSplineSplitDialog)
            self.assertIsNone(dialog.candidate)
            self.assertIn('strictly inside', dialog.message.text())
            self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
            self.previews(owner, False)
            dialog.accept()
            return dialog.result()

        owner.exec_viewport_tool = invalid
        command.trigger()
        self.assertIs(manager.parametric_graph, graph)

        self.select(owner, circle)

        def review(dialog, *, accept=False):
            self.assertIsInstance(dialog, ProjectedSplineSplitDialog)
            self.assertTrue(dialog.property('anchorUnderCube'))
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.previews(owner, True)
            self.assertIs(manager.parametric_graph, graph)
            dialog.accept() if accept else dialog.reject()
            return dialog.result()

        owner.exec_viewport_tool = review
        command.trigger()
        self.assertIs(manager.parametric_graph, graph)
        self.previews(owner, False)
        owner.exec_viewport_tool = lambda dialog: review(dialog, accept=True)
        command.trigger()
        after = manager.parametric_graph
        outer, inner = after.features[-2:]
        self.assertEqual((outer.kind, inner.kind), (SPLIT_PROJECTED_SPLINE_KIND, SPLIT_PROJECTED_SPLINE_INNER))
        self.assertEqual(inner.input_id, outer.id)
        self.assertIn(outer.id, scene.actors)
        self.assertIn(inner.id, scene.actors)
        self.assertIs(original_actor, scene.actors[source.id])
        self.previews(owner, False)

        self.select(owner, rectangle)
        inside_menu = browser._object_menu(browser.item_for_object_key(('surface_body', inner.id)))
        self.addCleanup(inside_menu.deleteLater)
        edit = next(action for action in inside_menu.actions() if action.text() == 'Edit Spline Surface Split…')

        def replace_profile(dialog):
            self.assertEqual(dialog.profile.count(), 2)
            dialog.profile.setCurrentIndex(1)
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.previews(owner, True)
            dialog.accept()
            return dialog.result()

        owner.exec_viewport_tool = replace_profile
        initial = integrated_area(after.results[inner.id].face)
        edit.trigger()
        edited = manager.parametric_graph
        self.assertEqual(edited.features[-1], inner)
        self.assertEqual(edited.features[-2].id, outer.id)
        self.assertEqual(edited.features[-2].parameters['profiles'], [profile_reference(edited, rectangle)])
        self.assertGreater(integrated_area(edited.results[inner.id].face), initial)
        self.assertIs(edited.results[outer.id].inside, edited.results[inner.id].face)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(integrated_area(manager.parametric_graph.results[inner.id].face), initial, places=7)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertNotIn(outer.id, scene.actors)
        self.assertNotIn(inner.id, scene.actors)
        self.assertTrue(manager.redo_solid())
        self.assertTrue(manager.redo_solid())
        self.assertIn(outer.id, scene.actors)
        self.assertIn(inner.id, scene.actors)
        self.previews(owner, False)

    def test_document_switch_between_preview_and_accept_disposes_both_temporary_regions(self):
        graph, source, circle, _rectangle, _outsider = two_options()
        owner = self.install(graph)
        self.select(owner, circle)
        owner.documents = SimpleNamespace(current=object())

        def switch(dialog):
            self.assertIsNotNone(dialog.candidate)
            self.previews(owner, True)
            dialog.accept()
            owner.documents.current = object()
            return dialog.result()

        owner.exec_viewport_tool = switch
        self.assertFalse(owner.open_projected_spline_split(surface_id=source.id))
        self.assertIs(owner.action_manager.parametric_graph, graph)
        self.assertIn('model changed', owner.report_status.call_args.args[0])
        self.previews(owner, False)
