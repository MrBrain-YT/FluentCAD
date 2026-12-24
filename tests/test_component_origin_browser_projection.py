"""The Browser Origin Point selects the exact reviewed occurrence, not its definition."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.main.model_browser import ModelBrowser
from UI.main.shell_language import ShellLanguage
from UI.model.component_graph import component_occurrence_projection, new_component_parameters
from UI.model.component_sketch_scope import sketch_scope_for
from UI.model.feature_graph import Feature
from UI.model.sketch_component_origin import NESTED_ORIGIN_WITNESS
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_placement import placed
from test_nested_component_rigid_group import nested_fixture
from test_sketch_nested_component_origin import ground
from test_form_plane import host_viewport_forms
import test_independent_sketch_projection as owner_fixture
import test_sketch_linked_instance_origin as instance_fixture
import test_sketch_scene_constraints as viewport_fixture


class _BrowserFixture(unittest.TestCase):
    def open_browser(self, graph, sketch, *, active=None):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.graph, self.sketch = graph, sketch
        self.editor, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, self.sketch, self.graph)
        self.editor.active_component_occurrence = active
        if active is not None:
            self.editor.sketch_editing = False
            self.editor.start_history_sketch(sketch.id, draft_graph=graph)
        self.owner = owner_fixture.IndependentSketchProjectionTest.owner(self, self.editor)
        self.owner.window = QtWidgets.QMainWindow()
        self.addCleanup(self.owner.window.close)
        host_viewport_forms(self.owner)
        self.owner.shell_language = ShellLanguage(self.owner)
        self.owner.shell_language.locale = 'Russian'
        self.browser = ModelBrowser()
        self.addCleanup(self.browser.close)
        self.browser.refresh(self.editor)
        self.browser.command_requested.connect(self.owner.run_browser_command)

    def folder(self, occurrence):
        row = self.browser.object_rows['component', occurrence]
        return self.browser._component_origin_folder(row)

    def part(self, occurrence, part):
        folder = self.folder(occurrence)
        return next(folder.child(i) for i in range(folder.childCount())
                    if folder.child(i).data(0, QtCore.Qt.UserRole)[1] == (occurrence, part))


class ComponentOriginBrowserProjectionTest(_BrowserFixture):
    def setUp(self):
        graph, _, original, self.copy_id, self.occurrence = instance_fixture.placed_copy()
        self.original_occurrence = original.parameters['occurrence_id']
        graph, _, sketch = instance_fixture.receiver(graph)
        self.open_browser(graph, sketch)

    def test_only_eligible_origin_point_gets_the_projection_commands(self):
        point = self.part(self.occurrence, 'point')
        menu_for = self.browser._component_origin_projection_menu
        self.assertIsNone(menu_for(self.folder(self.occurrence)))
        self.assertIsNone(menu_for(self.part(self.occurrence, 'Z')))
        self.assertIsNone(menu_for(self.part(self.occurrence, 'XY')))
        self.editor.sketch_editing = False
        self.assertIsNone(menu_for(point))
        self.editor.sketch_editing = True
        self.editor.active_component_occurrence = self.occurrence
        self.assertIsNone(menu_for(point))
        self.editor.active_component_occurrence = None
        self.editor.history_edit_id = self.copy_id
        self.assertIsNone(menu_for(point))
        self.editor.history_edit_id = self.sketch.id
        menu = menu_for(point)
        self.addCleanup(menu.deleteLater)
        self.assertEqual(len(menu.actions()), 2)
        self.assertIsNone(self.owner.panel_inputs.active_dialog)
        self.assertEqual(self.graph.to_data(), self.editor.history_edit_graph.to_data())

    def test_copy_row_reviews_only_that_occurrence_and_cancel_does_not_change_visibility(self):
        point = self.part(self.occurrence, 'point')
        menu = self.browser._component_origin_projection_menu(point)
        self.addCleanup(menu.deleteLater)
        baseline = self.graph.to_data()
        visibility = self.browser.component_origin_snapshot()
        for action_index, accepted in ((1, False), (0, True)):
            errors = []

            def choose():
                dialog = self.owner.panel_inputs.active_dialog
                try:
                    self.assertIsInstance(dialog, QtWidgets.QInputDialog)
                    self.assertEqual(len(dialog.comboBoxItems()), 1)
                    self.assertIn('12.000, 27.000, 4.000', dialog.textValue())
                    self.assertNotIn('4.000, -3.000, 6.000', dialog.textValue())
                    self.assertEqual(self.editor.history_edit_graph.to_data(), baseline)
                    if action_index == 1:
                        self.assertIn('не будет перемещаться', dialog.labelText())
                    button = QtWidgets.QDialogButtonBox.Ok if accepted else QtWidgets.QDialogButtonBox.Cancel
                    self.owner.operation_panel.hosted_buttons[2].button(button).click()
                except BaseException as exc:
                    errors.append(exc)
                    dialog.reject()

            QtCore.QTimer.singleShot(0, choose)
            menu.actions()[action_index].trigger()
            if errors:
                raise errors[0]
            self.assertTrue(self.owner.operation_panel.isHidden())
            self.assertEqual(self.browser.component_origin_snapshot(), visibility)
            if not accepted:
                self.assertIs(self.editor.history_edit_graph, self.graph)
        saved = self.editor.history_edit_graph
        link, = saved.feature_step(self.sketch.id).parameters['links']
        self.assertEqual((link['source_id'], link['occurrence']), (self.copy_id, self.occurrence))
        expected = instance_fixture.tilted_projection((12., 27., 4.))
        point, = saved.results[self.sketch.id].linked_points
        np.testing.assert_allclose(tuple(point), expected, atol=1e-8)
        self.assertTrue(self.editor.undo_solid())
        self.assertEqual(self.editor.history_edit_graph.to_data(), baseline)
        self.assertFalse(self.editor.undo_solid())


class NestedOriginInOwnedSketchTest(_BrowserFixture):
    def setUp(self):
        graph, _, _, father, _, child, leaf, _ = nested_fixture()
        grounded = ground(ground(graph, child), leaf)
        moved, self.placement = placed(grounded, grounded.feature_step(father), (6., 4., -2.))
        part = Feature.create('Receiving component', 'component_create', new_component_parameters('Receiving component'))
        moved = moved.inserting(len(moved.features), [part])
        self.occurrence = component_occurrence_projection(moved)[0][leaf].occurrence.identity
        self.receiver_occurrence = part.parameters['occurrence_id']
        self.chain = [child, father]
        self.leaf = leaf
        self.part_feature = part.id
        self.plane = Feature.create('Tilted offset plane', 'datum_plane', {
            'origin': [7., 8., 9.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.],
        })
        sketch = Feature.create('Owned tilted sketch', 'planar_sketch',
                                {**sketch_scope_for(moved, self.receiver_occurrence), 'entities': []},
                                self.plane.id)
        draft = moved.inserting(len(moved.features), [self.plane, sketch])
        self.open_browser(draft, sketch, active=self.receiver_occurrence)

    def test_browser_projects_grounded_grandchild_into_other_components_sketch(self):
        self.assertIsNone(self.browser._component_origin_projection_menu(self.part(self.receiver_occurrence, 'point')))
        menu = self.browser._component_origin_projection_menu(self.part(self.occurrence, 'point'))
        self.assertIsNotNone(menu)
        self.addCleanup(menu.deleteLater)
        self.assertEqual(len(menu.actions()), 2)
        errors = []
        before = self.graph.to_data()
        browser_flags = self.browser.component_origin_snapshot()

        def apply():
            dialog = self.owner.panel_inputs.active_dialog
            try:
                self.assertIsInstance(dialog, QtWidgets.QInputDialog)
                self.assertEqual(len(dialog.comboBoxItems()), 1)
                self.assertIn('Moving A / Payload subassembly / Nested payload', dialog.textValue())
                self.assertIn('6.000, 4.000, -2.000', dialog.textValue())
                self.assertIn('XY эскиза (-1.000, 4.950)', dialog.textValue())
                self.assertIn('мировые XYZ и XY эскиза', dialog.labelText())
                self.assertEqual(self.editor.history_edit_graph.to_data(), before)
                self.owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok).click()
            except BaseException as exc:
                errors.append(exc)
                dialog.reject()

        QtCore.QTimer.singleShot(0, apply)
        menu.actions()[0].trigger()
        if errors:
            raise errors[0]
        self.assertTrue(self.owner.operation_panel.isHidden())
        self.assertEqual(self.browser.component_origin_snapshot(), browser_flags)
        result = self.editor.history_edit_graph
        sketch = result.feature_step(self.sketch.id)
        self.assertEqual(sketch.parameters['component_scope'], {
            'component': self.part_feature, 'occurrence': self.receiver_occurrence,
        })
        link, = sketch.parameters['links']
        self.assertEqual((link['source_id'], link['occurrence']), (self.leaf, self.occurrence))
        self.assertEqual(link['pose_source'], self.placement.id)
        self.assertEqual(link['pose_model'], NESTED_ORIGIN_WITNESS)
        self.assertEqual([row[0] for row in link['parent_path']], self.chain)
        expected = (6., 11.5, 5.5)
        np.testing.assert_allclose(instance_fixture.point_of(result, sketch.id), expected, atol=1e-8)
        self.assertTrue(any(np.allclose(point, expected) for point in self.editor._history_snap_points()))
        with TemporaryDirectory() as loc:
            path = Path(loc, 'Nested origin in owned sketch.fcad')
            save_snapshot(path, result.latest_solid, [], [], feature_graph=result)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(), result.to_data())
            loaded.edit(self.placement.id, parameters={**self.placement.parameters, 'translation': [3., 1., 8.]})
            np.testing.assert_allclose(instance_fixture.point_of(loaded, sketch.id), (3., 5., 12.), atol=1e-8)
            current, = loaded.feature_step(sketch.id).parameters['links']
            self.assertEqual({key: value for key, value in current.items() if key != 'fallback'},
                             {key: value for key, value in link.items() if key != 'fallback'})
            np.testing.assert_allclose(current['fallback']['points'], [(-4., -6./np.sqrt(2.))], atol=1e-8)
        self.assertTrue(self.editor.undo_solid())
        self.assertEqual(self.editor.history_edit_graph.to_data(), before)
        self.assertFalse(self.editor.undo_solid())
