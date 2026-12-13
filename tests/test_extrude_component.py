"""Extrude New Component atomically owns only the newly extruded bodies."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from UI.model.component_graph import component_projection
from UI.model.extrude_component import extrude_new_component
from UI.model.feature_graph import Feature
from UI.model.snapshot import load_snapshot, save_snapshot
import test_extrude_cut_scope as fixture


class ExtrudeComponentTest(unittest.TestCase):
    def test_graph_assignment_preserves_stock_and_roundtrips(self):
        base, profile, graph = fixture.design()
        extrusion = Feature.create('Extrude', 'extrude', {
            'distance': -5., 'operation': 'new_body', 'base_id': base.id,
        }, profile.id)
        final, component = extrude_new_component(graph, extrusion, 'Thin insert')
        definitions, ownership = component_projection(final)
        self.assertIn(component.id, definitions)
        source = set(graph.body_names[base.id])
        added = set(final.body_names[extrusion.id]) - source
        self.assertEqual(len(added), 1)
        self.assertFalse(source & ownership.keys())
        self.assertEqual(set(ownership), added)
        self.assertEqual(set(ownership.values()), {definitions[component.id].definition.identity})
        self.assertAlmostEqual(final.latest_solid.volume, graph.latest_solid.volume + 150.)
        self.assertEqual([feature.kind for feature in final.features[-3:]],
                         ['extrude', 'component_create', 'component_assign'])
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'new-component.fcad'
            save_snapshot(filename, final.latest_solid, [], [], feature_graph=final)
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), final.to_data())
            self.assertEqual(component_projection(reopened), (definitions, ownership))

    def test_native_ribbon_preview_cancel_and_one_history_transaction(self):
        from unittest.mock import patch
        from PySide6 import QtWidgets
        import test_fusion_fillet_flow as flow
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        test = flow.FusionModifyFlowTest()
        test.setUpClass()
        self.addCleanup(test.doCleanups)
        test.setUp()
        owner, manager = test.owner, test.owner.action_manager
        base, profile, graph = fixture.design()
        manager.install_parametric_graph(graph, reset_history=True)
        manager.show_browser_sketch(profile.id)
        picked = next(i for i, record in enumerate(manager.profiles) if record.get('sketch_id') == profile.id)
        manager.selected_profile_indices = [picked]
        manager._refresh_profile_selection()

        def run(*, apply):
            owner.open_extrude_command()
            dialog = owner.active_operation_dialog
            self.addCleanup(dispose_viewport_test_widget, dialog)
            dialog.operation.setCurrentIndex(dialog.operation.findData('new_component'))
            dialog.component_name.setText('Extrusion instance')
            dialog.distance.setValue(-5.)
            dialog.flush_preview()
            self.assertIsNotNone(dialog.result_shape, dialog.message.text())
            self.assertEqual(len(dialog.result_shape.solids()), 3)
            self.assertIs(manager.parametric_graph, graph)
            if not apply:
                dialog.reject()
            else:
                with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
                    dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                    warning.assert_not_called()

        run(apply=False)
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)
        run(apply=True)
        result = manager.parametric_graph
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertEqual(result.features[-2].name, 'Extrusion instance')
        self.assertEqual(len(component_projection(result)[1]), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), result.to_data())

    def test_existing_moved_occurrence_only_owns_new_stock_and_later_motion_includes_it(self):
        from UI.model.component_placement import PLACEMENT_KIND, prepare_placement
        from UI.model.extrude_component import extrude_into_active_component

        base, profile, graph = fixture.design()
        extrusion = Feature.create('First', 'extrude', {
            'distance': -5., 'operation': 'new_body', 'base_id': base.id,
        }, profile.id)
        first, component = extrude_new_component(graph, extrusion)
        records, first_ownership = component_projection(first)
        occurrence = records[component.id].occurrence.identity
        owner = records[component.id].definition.identity
        first_owned, = first_ownership

        def moved(current, translation):
            source, args = prepare_placement(current, component.id, translation)
            event = Feature.create('Translate', PLACEMENT_KIND, args, source)
            return current.inserting(len(current.features), [event])

        displaced = moved(first, (50., 0., 0.))
        second = Feature.create('Second', 'extrude', {
            'distance': -2., 'operation': 'new_body', 'base_id': displaced.latest_solid_id,
        }, profile.id)
        final = extrude_into_active_component(displaced, second, occurrence)
        records_after, ownership = component_projection(final)
        self.assertEqual(list(records_after), list(records))
        second_owned, = set(ownership) - {first_owned}
        self.assertEqual(ownership, {first_owned: owner, second_owned: owner})
        self.assertEqual(len(final.features) - len(displaced.features), 2)
        names = final.body_names[final.latest_solid_id]
        bodies = dict(zip(names, final.latest_solid.solids()))
        self.assertAlmostEqual(bodies[first_owned].center().X, 56.)
        self.assertAlmostEqual(bodies[second_owned].center().X, 6.)
        after = moved(final, (0., 12., 0.))
        translated = dict(zip(after.body_names[after.latest_solid_id], after.latest_solid.solids()))
        for identity in (first_owned, second_owned):
            self.assertAlmostEqual(translated[identity].center().Y - bodies[identity].center().Y, 12.)
        for identity in graph.body_names[base.id]:
            self.assertTrue(bodies[identity].wrapped.IsSame(translated[identity].wrapped))

    def test_active_component_ribbon_limits_operation_and_records_one_undo(self):
        from unittest.mock import patch

        from PySide6 import QtWidgets

        import test_fusion_fillet_flow as flow
        from UI.main.model_browser import ModelBrowser
        from UI.model.component_graph import new_component_parameters
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        test = flow.FusionModifyFlowTest()
        test.setUpClass()
        self.addCleanup(test.doCleanups)
        test.setUp()
        owner, manager = test.owner, test.owner.action_manager
        base, profile, initial = fixture.design()
        component = Feature.create('Active insert', 'component_create', new_component_parameters('Active insert'))
        graph = initial.inserting(len(initial.features), [component])
        records, _ = component_projection(graph)
        occurrence = records[component.id].occurrence.identity
        manager.install_parametric_graph(graph, reset_history=True)
        owner.model_browser = ModelBrowser(owner.window)
        owner.model_browser.refresh(manager)
        self.assertTrue(owner.activate_component_context(occurrence))
        manager.show_browser_sketch(profile.id)
        picked = next(i for i, record in enumerate(manager.profiles) if record.get('sketch_id') == profile.id)
        manager.selected_profile_indices = [picked]
        manager._refresh_profile_selection()

        action = owner.command_actions.get('extrude')
        if action is None:
            owner.create_solid_tab()
            action = owner.command_actions['extrude']
        self.assertFalse(action.property('requiresRootContext'))
        owner.run_ribbon_command(action, owner.open_extrude_command, False)
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        self.assertEqual([dialog.operation.itemData(i) for i in range(dialog.operation.count())], ['new_body'])
        self.assertEqual(dialog.component_context, (graph, occurrence))
        dialog.distance.setValue(-5.)
        dialog.flush_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertEqual(len(dialog.result_shape.solids()), 3)
        self.assertIs(manager.parametric_graph, graph)
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            warning.assert_not_called()
        result = manager.parametric_graph
        self.assertEqual([feature.kind for feature in result.features[-2:]], ['extrude', 'component_assign'])
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertEqual(manager.active_component_occurrence, occurrence)
        _, assigned = component_projection(result)
        self.assertEqual(list(assigned.values()), [records[component.id].definition.identity])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertEqual(manager.active_component_occurrence, occurrence)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(component_projection(manager.parametric_graph)[1], assigned)

        self.assertTrue(owner.activate_component_context(None))
        with self.assertRaisesRegex(ValueError, 'modeling context changed'):
            manager.commit_parametric_extrusion(0, -5., component_context=(graph, occurrence))
        self.assertEqual(manager.parametric_graph.to_data(), result.to_data())
