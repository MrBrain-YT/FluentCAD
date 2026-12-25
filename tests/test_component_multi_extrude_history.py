"""Edit independent component Extrude dimensions without recreating authored bodies."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtWidgets

from UI.main.model_browser import ModelBrowser
from UI.main.profile_operation_history import ProfileOperationHistory
from UI.model.component_graph import component_occurrence_projection
from UI.model.component_multi_profile_extrude import (
    OWNED_EXTRUDE_PROFILES, check_owned_extrude_history_edit, owned_extrude_edit_recipe,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_redefine_multi_extrusion import design, append_extrusion
import test_fusion_fillet_flow as flow_fixture
from test_sketch_scene_constraints import dispose_viewport_test_widget


def document():
    graph, owner, foreign, _, sketch = design()
    graph, feature = append_extrusion(graph, owner, sketch)
    slot = len(graph.latest_solid.solids()) - 2
    graph = graph.edit_body_material([slot], {'name': 'History bronze', 'density_kg_m3': 8650.})
    graph = graph.edit_body_material([slot+1], {'name': 'History resin', 'density_kg_m3': 1100.})
    return graph, owner, foreign, graph.feature_step(feature.id), slot


class ComponentMultiExtrudeHistoryModelTest(TestCase):
    def test_review_changes_dimensions_but_not_the_saved_profiles_or_owner(self):
        graph, owner, foreign, feature, slot = document()
        proposed = replace(feature, parameters={**feature.parameters, 'distance': 4.})
        recipe = owned_extrude_edit_recipe(feature, proposed)
        amended = graph.replacing(recipe)
        self.assertTrue(check_owned_extrude_history_edit(graph, amended, feature.id, None))
        self.assertTrue(check_owned_extrude_history_edit(graph, amended, feature.id, owner))
        self.assertFalse(check_owned_extrude_history_edit(graph, amended, feature.id, foreign))
        self.assertFalse(check_owned_extrude_history_edit(graph, amended.edit_body_material(
            [slot], {'name': 'Other material', 'density_kg_m3': 7000.}), feature.id, owner))
        self.assertEqual(amended.to_data()['body_materials'], graph.to_data()['body_materials'])
        self.assertEqual(component_occurrence_projection(amended), component_occurrence_projection(graph))
        old, new = graph.latest_solid.solids(), amended.latest_solid.solids()
        for first, second in zip(old[:slot], new[:slot], strict=True):
            self.assertTrue(first.wrapped.IsSame(second.wrapped))
        for first, second in zip(old[slot:], new[slot:], strict=True):
            self.assertAlmostEqual(second.volume / first.volume, 4. / 2.5, places=6)
        self.assertEqual(amended.feature_step(feature.id).parameters[OWNED_EXTRUDE_PROFILES],
                         feature.parameters[OWNED_EXTRUDE_PROFILES])
        for change in ({'operation': 'join'}, {'profiles': list(reversed(feature.parameters['profiles']))},
                       {'extent': 'all'}, {'thickness': 1.}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                owned_extrude_edit_recipe(feature, replace(feature, parameters={**feature.parameters, **change}))


class ComponentMultiExtrudeHistoryViewportTest(TestCase):
    def test_native_edit_after_reopen_from_root_and_owner_preserves_body_slots_and_undo(self):
        native = flow_fixture.FusionModifyFlowTest()
        native.setUpClass()
        native.setUp()
        self.addCleanup(native.doCleanups)
        layout, manager = native.owner, native.owner.action_manager
        graph, owner, foreign, feature, slot = document()
        with TemporaryDirectory() as folder:
            path = Path(folder, 'Reopened independent component profiles.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            original = load_snapshot(path, include_feature_graph=True)[-1]
        manager.install_parametric_graph(original, reset_history=True)
        layout.model_browser = ModelBrowser(layout.window)
        layout.model_browser.refresh(manager)
        body_ids = original.body_names[feature.id]
        initial = original.to_data()

        def open_dialog(distance):
            layout.edit_profile_operation(manager.parametric_graph.feature_step(feature.id))
            dialog = layout.active_operation_dialog
            self.assertIsNotNone(dialog)
            self.addCleanup(dispose_viewport_test_widget, dialog)
            self.assertFalse(dialog.profile_input.isEnabled())
            self.assertFalse(dialog.operation.isEnabled())
            self.assertFalse(dialog.thin.isEnabled())
            self.assertFalse(dialog.extent.isEnabled())
            self.assertEqual(dialog.operation.currentData(), 'new_body')
            self.assertFalse(dialog.choose_sketch(feature.input_id))
            dialog.distance.setValue(distance)
            dialog.flush_preview()
            self.assertIsNotNone(dialog.result_shape, dialog.message.text())
            return dialog

        cancelled = open_dialog(3.)
        cancelled.reject()
        self.assertEqual(manager.parametric_graph.to_data(), initial)
        self.assertFalse(manager.graph_undo)
        for active in (None, owner):
            with self.subTest(active=active):
                self.assertTrue(layout.activate_component_context(active))
                dialog = open_dialog(4.)
                before = manager.parametric_graph
                for i, solid in enumerate(before.latest_solid.solids()[slot:]):
                    self.assertAlmostEqual(dialog.result_shape.solids()[slot+i].volume / solid.volume, 1.6, places=6)
                self.assertEqual(manager.parametric_graph.to_data(), initial)
                with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
                    dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                    warning.assert_not_called()
                edited = manager.parametric_graph
                self.assertNotEqual(edited.to_data(), initial)
                self.assertEqual(edited.feature_step(feature.id).parameters['distance'], 4.)
                self.assertEqual(edited.body_names[feature.id], body_ids)
                self.assertEqual(edited.to_data()['body_materials'], initial['body_materials'])
                self.assertEqual(manager.active_component_occurrence, active)
                self.assertEqual(len(manager.graph_undo), 1)
                self.assertTrue(manager.undo_solid())
                self.assertEqual(manager.parametric_graph.to_data(), initial)
        late = open_dialog(5.)
        manager.active_component_occurrence = foreign
        with patch.object(QtWidgets.QMessageBox, 'warning'):
            late.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        self.assertEqual(manager.parametric_graph.to_data(), initial)
        self.assertFalse(manager.graph_undo)
        self.assertTrue(layout.activate_component_context(foreign))
        with self.assertRaisesRegex(ValueError, 'original owner'):
            ProfileOperationHistory(manager, manager.parametric_graph.feature_step(feature.id))
