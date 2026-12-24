"""Batch component origins review all checked occurrences and commit one undo."""
import unittest
from unittest.mock import Mock

import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.main.component_origin_batch_dialog import ComponentOriginBatchDialog
from UI.main.shell_language import ShellLanguage
from UI.model.ActionManager import ActionManager
from UI.model.sketch_component_origin import ORIGIN_PLACEMENT_REVIEW, origin_choices, project_reviewed_origins
from test_form_plane import host_viewport_forms
import test_independent_sketch_projection as owner_fixture
import test_sketch_linked_instance_origin as instance_fixture
import test_sketch_scene_constraints as viewport_fixture


class ComponentOriginBatchTest(unittest.TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, *_ = instance_fixture.placed_copy()
        self.graph, _, self.sketch = instance_fixture.receiver(graph)
        self.choices = origin_choices(self.graph, self.sketch.id, None, detailed=True)
        self.reviewed = tuple((key, *row[1:3]) for key, row in self.choices.items())

    def verify_points(self, points):
        world = [self.choices[key][3] for key, _, _ in self.reviewed]
        self.assertEqual(len(world), 2)
        for actual, source in zip(points, world, strict=True):
            np.testing.assert_allclose(tuple(actual), instance_fixture.tilted_projection(source), atol=1e-8)

    def test_bad_member_refuses_every_point_without_touching_editor_or_undo(self):
        editor, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, self.sketch, self.graph)
        valid, (key, occurrence, pose) = self.reviewed
        before = self.graph.to_data()
        for selection, message in (
                ((valid, valid), 'only once'),
                ((valid, (key, occurrence, pose + 'missing')), 'has changed'),
                ((), 'one to sixteen'),
        ):
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError, message):
                    editor.project_sketch_component_origins(selection)
                self.assertIs(editor.history_edit_graph, self.graph)
                self.assertEqual(self.graph.to_data(), before)
                self.assertFalse(editor.undo_solid())

    def test_model_places_two_associative_points_with_occurrence_certificates(self):
        candidate = project_reviewed_origins(self.graph, self.sketch.id, None, self.reviewed)
        self.verify_points(candidate.results[self.sketch.id].linked_points)
        links = candidate.feature_step(self.sketch.id).parameters['links']
        self.assertEqual([(link['source_id'], link['occurrence'], link['pose_source'])
                          for link in links], list(self.reviewed))
        self.assertEqual(len({link['id'] for link in links}), 2)
        self.assertFalse(self.graph.results[self.sketch.id].linked_points)
        self.assertTrue(all(ORIGIN_PLACEMENT_REVIEW not in link for link in links))
        opted_in = project_reviewed_origins(self.graph, self.sketch.id, None, self.reviewed, review_placement=True)
        reviewed_links = opted_in.feature_step(self.sketch.id).parameters['links']
        self.assertTrue(all(link[ORIGIN_PLACEMENT_REVIEW] is True for link in reviewed_links))
        fixed = project_reviewed_origins(self.graph, self.sketch.id, None, self.reviewed, keep_link=False,
                                         review_placement=True)
        self.assertFalse(fixed.feature_step(self.sketch.id).parameters['links'])
        self.verify_points(fixed.results[self.sketch.id].detached_points)

    def test_bad_review_never_promotes_a_new_draft_and_success_only_promotes_once(self):
        baseline, *_ = instance_fixture.placed_copy()
        editor = ActionManager(Mock())
        editor.parametric_graph = baseline
        editor.sketch_editing = True
        editor.activated_sketch_id = 1
        editor.sketchs_data[1] = {'sketch_func': []}
        editor.render_history_sketch = Mock()
        reviewed = tuple((key, *row[1:3]) for key, row in origin_choices(baseline, None, None).items())
        good, (key, occurrence, pose) = reviewed
        original = baseline.to_data()
        with self.assertRaisesRegex(ValueError, 'has changed'):
            editor.project_sketch_component_origins((good, (key, occurrence, pose + 'invalid')))
        self.assertIsNone(editor.history_edit_id)
        self.assertIsNone(editor.history_edit_graph)
        editor.render_history_sketch.assert_not_called()
        self.assertTrue(editor.project_sketch_component_origins(reviewed))
        self.assertTrue(editor.history_origin_is_new)
        sketch = editor.history_edit_graph.results[editor.history_edit_id]
        self.assertEqual(len(sketch.linked_points), 2)
        self.assertEqual(editor.parametric_graph.to_data(), original)
        self.assertTrue(editor.undo_solid())
        self.assertFalse(editor.history_edit_graph.results[editor.history_edit_id].linked_points)

    def test_native_hosted_review_can_cancel_then_save_two_points_as_one_undo(self):
        editor, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, self.sketch, self.graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, editor)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        host_viewport_forms(owner)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        before = self.graph.to_data()

        for accepted in (False, True):
            errors = []

            def choose():
                dialog = owner.panel_inputs.active_dialog
                try:
                    self.assertIsInstance(dialog, ComponentOriginBatchDialog)
                    self.assertIn('компонентов', dialog.windowTitle())
                    self.assertTrue(dialog.keep_link.isChecked())
                    self.assertEqual(dialog.rows.headerItem().text(2), 'XY эскиза (мм)')
                    coordinates = {dialog.rows.topLevelItem(i).text(2) for i in range(2)}
                    self.assertEqual(coordinates, {'3.000, -5.657', '11.000, 16.971'})
                    self.assertFalse(dialog.apply.isEnabled())
                    for i in range(2):
                        item = dialog.rows.topLevelItem(i)
                        dialog.rows.setCurrentItem(item)
                        item.setCheckState(0, QtCore.Qt.Checked)
                    self.assertEqual(dialog.checked_keys(), tuple(self.choices))
                    dialog.keep_link.setChecked(False)
                    self.assertIn('вместе с исходными компонентами', dialog.feedback.text())
                    self.assertEqual(editor.history_edit_graph.to_data(), before)
                    self.assertTrue(dialog.apply.isEnabled())
                    button = QtWidgets.QDialogButtonBox.Ok if accepted else QtWidgets.QDialogButtonBox.Cancel
                    owner.operation_panel.hosted_buttons[2].button(button).click()
                except BaseException as exc:
                    errors.append(exc)
                    dialog.reject()

            QtCore.QTimer.singleShot(0, choose)
            changed = owner.project_sketch_component_origin(batch=True)
            if errors:
                raise errors[0]
            self.assertEqual(changed, accepted)
            self.assertTrue(owner.operation_panel.isHidden())
            if not accepted:
                self.assertIs(editor.history_edit_graph, self.graph)
        self.verify_points(editor.history_edit_graph.results[self.sketch.id].detached_points)
        self.assertFalse(editor.history_edit_graph.results[self.sketch.id].linked_points)
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(), before)
        self.assertFalse(editor.undo_solid())
        self.assertTrue(editor.redo_solid())
        self.verify_points(editor.history_edit_graph.results[self.sketch.id].detached_points)

    def test_ui_limit_does_not_accept_an_oversized_checked_group(self):
        seed = next(iter(self.choices.values()))
        seen = []
        dialog = ComponentOriginBatchDialog({str(i): seed for i in range(17)}, None, seen.append)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(seen, ['0'])
        for i in range(17):
            dialog.rows.topLevelItem(i).setCheckState(0, QtCore.Qt.Checked)
        self.assertFalse(dialog.apply.isEnabled())
        dialog.accept()
        self.assertEqual(dialog.result(), QtWidgets.QDialog.Rejected)
        dialog.rows.topLevelItem(3).setCheckState(0, QtCore.Qt.Unchecked)
        self.assertTrue(dialog.apply.isEnabled())
        self.assertNotIn('3', dialog.checked_keys())
        dialog.accept()
        self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
