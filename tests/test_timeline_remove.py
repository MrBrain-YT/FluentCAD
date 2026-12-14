"""Native, replay and snapshot checks for the non-destructive Remove action."""
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
from zipfile import ZipFile

import pyvista as pv
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import (REMOVE_KIND, REMOVE_MEMBER_KIND, component_projection, create_components_from_bodies,
                                      edit_component_properties, new_component_parameters)
from UI.model.component_placement import PLACEMENT_KIND, prepare_placement
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.joint_origin import live_joint_frame, prepare_joint_origin
from UI.model.parts_list import assembly_parts_list
from UI.model.remove_objects import prepare_removal
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.timeline_component_scope import timeline_components
from test_component_definition_properties import stock


class RemoveTimelineTest(TestCase):
    def test_selected_roots_one_step_preserves_exact_survivors_and_the_prefix(self):
        material = {'name': 'Aluminum', 'density_kg_m3': 2700}
        before = stock().edit_body_material([1], material)
        root_ids = before.body_names[before.latest_solid_id]
        after = prepare_removal(before, indices=[2, 0])
        first, second = after.features[-2:]
        self.assertEqual((first.kind, second.kind), (REMOVE_MEMBER_KIND, REMOVE_MEMBER_KIND))
        self.assertEqual(after.features[:-2], before.features)
        self.assertIs(after.results[before.latest_solid_id], before.latest_solid)
        self.assertEqual(after.body_names[second.id], (root_ids[1],))
        self.assertTrue(after.latest_solid.solids()[0].is_same(before.latest_solid.solids()[1]))
        self.assertEqual(feature_dependencies(first), {before.latest_solid_id})
        self.assertEqual(feature_dependencies(second), {before.latest_solid_id})
        earlier = after.before(first.id)
        self.assertIs(earlier.latest_solid, before.latest_solid)
        suppressed_first = after.with_suppression([first.id], True)
        self.assertEqual(suppressed_first.body_names[second.id], (root_ids[1], root_ids[2]))
        suppressed_second = after.with_suppression([second.id], True)
        self.assertEqual(suppressed_second.body_names[first.id], (root_ids[0], root_ids[1]))
        suppressed_both = after.with_suppression([first.id, second.id], True)
        self.assertIs(suppressed_both.latest_solid, before.latest_solid)
        self.assertEqual(after.without_features([first, second]).to_data(), before.to_data())
        intrusive = Feature.create('Unrelated Solid', 'primitive',
                                   {'type': 'box', 'dimensions': [1, 1, 1], 'position': [120, 0, 0]}, first.id)
        altered = after.inserting(len(before.features) + 1, [intrusive])
        self.assertIn('current solid result', altered.blocked[second.id])
        self.assertTrue(any(body.is_same(before.latest_solid.solids()[0]) for body in altered.latest_solid.solids()))
        with self.assertRaisesRegex(ValueError, 'distinct'):
            prepare_removal(before, indices=[1, 1])

    def test_remove_occurrence_retains_other_component_metadata_and_body(self):
        before, (one, two) = create_components_from_bodies(stock(), [(0, 'Same'), (1, 'Same')])
        records, owners = component_projection(before)
        first, second = records[one], records[two]
        before = edit_component_properties(before, second.occurrence.identity, 'Same 2', 'stays')
        after = prepare_removal(before, occurrence=first.occurrence.identity)
        step = after.features[-1]
        active, revised = component_projection(after)
        self.assertEqual(set(active), {two})
        self.assertEqual(revised, {key: value for key, value in owners.items() if value != first.definition.identity})
        self.assertEqual(feature_dependencies(step), {one, before.latest_solid_id})
        row, = assembly_parts_list(after).rows
        self.assertEqual((row.part_number, row.description, row.solid_bodies), ('Same 2', 'stays', 1))
        self.assertEqual(assembly_parts_list(after).root_bodies, 1)
        self.assertTrue(after.latest_solid.solids()[0].is_same(before.latest_solid.solids()[1]))
        self.assertTrue(after.latest_solid.solids()[1].is_same(before.latest_solid.solids()[2]))
        self.assertEqual(timeline_components(after).affiliations[step.id].occurrences, (first.occurrence.identity,))
        self.assertIn(one, component_projection(after, len(before.features))[0])
        suppressed = after.with_suppression([step.id], True)
        self.assertEqual(assembly_parts_list(suppressed), assembly_parts_list(before))
        self.assertIs(suppressed.latest_solid, before.latest_solid)
        with self.assertRaisesRegex(ValueError, 'root bodies only'):
            prepare_removal(before, indices=[0, 2])
        with self.assertRaisesRegex(ValueError, 'active root'):
            prepare_removal(after, occurrence=first.occurrence.identity)

    def test_empty_occurrence_does_not_take_over_aggregate_and_last_solid_stays_empty(self):
        before = stock()
        create = Feature.create('Empty', 'component_create', new_component_parameters('Empty'))
        with_empty = before.inserting(len(before.features), [create])
        after = prepare_removal(with_empty, occurrence=create.parameters['occurrence_id'])
        self.assertIs(after.latest_solid, before.latest_solid)
        self.assertFalse(component_projection(after)[0])
        self.assertIsNone(after.features[-1].input_id)
        self.assertEqual(after.features[-1].parameters['body_ids'], [])
        fresh = FeatureGraph([create])
        no_solids = prepare_removal(fresh, occurrence=create.parameters['occurrence_id'])
        self.assertFalse(assembly_parts_list(no_solids).rows)
        self.assertIsNone(no_solids.latest_solid)
        after_all = prepare_removal(after, indices=[0, 1, 2])
        self.assertIsNone(after_all.latest_solid_id)
        self.assertIsNone(after_all.latest_solid)
        rebuilt = FeatureGraph.from_data(after_all.to_data())
        self.assertIsNone(rebuilt.latest_solid)
        self.assertEqual(rebuilt.to_data(), after_all.to_data())

    def test_membership_changes_and_stale_assignments_block_without_removing_other_bodies(self):
        before, (one,) = create_components_from_bodies(stock(), [(0, 'Box')])
        records, _ = component_projection(before)
        removed = prepare_removal(before, occurrence=records[one].occurrence.identity)
        step = removed.features[-1]
        source = before.latest_solid_id
        identities = before.body_names[source]
        change = Feature.create('Assign extra member', 'component_assign',
                                {'body_ids': [identities[1]], 'destination': one}, source)
        revised = removed.inserting(len(before.features), [change])
        self.assertIn('membership changed', revised.blocked[step.id])
        self.assertIs(revised.latest_solid, before.latest_solid)
        self.assertEqual(assembly_parts_list(revised).rows[0].solid_bodies, 2)
        old_assign = Feature.create('Assign after removal', 'component_assign',
                                    {'body_ids': [identities[1]], 'destination': one}, step.id)
        stale = removed.inserting(len(removed.features), [old_assign])
        self.assertIn('was removed', stale.blocked[old_assign.id])
        tampered = replace(step, parameters={**step.parameters, 'body_ids': [identities[1]]})
        self.assertIn('membership changed', removed.replacing(tampered).blocked[step.id])
        with self.assertRaisesRegex(ValueError, 'Invalid Remove targets'):
            removed.replacing(replace(step, parameters={**step.parameters, 'body_ids': []}))
        absence = removed.with_suppression([one], True)
        self.assertIn('not available', absence.blocked[step.id])
        self.assertIs(absence.latest_solid, before.latest_solid)

    def test_joint_origins_of_survivors_remain_live_and_used_objects_cannot_be_removed(self):
        before = stock()
        vertex = before.latest_solid.solids()[0].vertices()[0]
        index = next(i for i, item in enumerate(before.latest_solid.vertices()) if item.is_same(vertex))
        source, params = prepare_joint_origin(before, index)
        feature = Feature.create('Root Joint Origin', 'joint_origin', params, source)
        with_origin = before.inserting(len(before.features), [feature])
        self.assertIsNotNone(live_joint_frame(with_origin, feature.id))
        with self.assertRaisesRegex(ValueError, 'Joint Origin'):
            prepare_removal(with_origin, indices=[0])
        result = prepare_removal(with_origin, indices=[2])
        self.assertIsNotNone(live_joint_frame(result, feature.id))

    def test_an_unaffected_component_can_translate_across_remove(self):
        initial, (one, two) = create_components_from_bodies(stock(), [(0, 'A'), (1, 'B')])
        records, _ = component_projection(initial)
        after = prepare_removal(initial, occurrence=records[one].occurrence.identity)
        with self.assertRaisesRegex(ValueError, 'active independent'):
            prepare_placement(after, one, (0, 4, 0))
        source, args = prepare_placement(after, two, (0, 4, 0))
        move = Feature.create('Translate B', PLACEMENT_KIND, args, source)
        moved = after.inserting(len(after.features), [move])
        self.assertEqual(moved.latest_solid_id, move.id)
        self.assertAlmostEqual(moved.latest_solid.solids()[0].center().Y, 4.)
        self.assertTrue(moved.latest_solid.solids()[1].is_same(after.latest_solid.solids()[1]))

    def test_legacy_delete_compatible_and_v63_from_active_or_redo_history(self):
        before = stock()
        legacy, _ = before.body_deletion(0)
        old = before.inserting(len(before.features), [legacy])
        legacy_batch = Feature.create('Old batch', REMOVE_KIND, {
            'body_ids': list(before.body_names[before.latest_solid_id]), 'component': None, 'occurrence': None,
        }, before.latest_solid_id)
        previous = before.inserting(len(before.features), [legacy_batch])
        new = prepare_removal(before, indices=[0, 1, 2])
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'remove.fcad'
            for graph, history, version in ((old, None, 1), (previous, None, 63), (new, None, 64),
                                             (before, {'undo': [], 'redo': [new.to_data()]}, 64)):
                with self.subTest(version=version, history=bool(history)):
                    save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph, graph_history=history)
                    with ZipFile(path) as archive:
                        entries = {key: archive.read(key) for key in archive.namelist()}
                    manifest = json.loads(entries['manifest.json'])
                    self.assertEqual(manifest['version'], version)
                    reopened = load_snapshot(path, include_feature_graph=True)[-1]
                    self.assertEqual(reopened.to_data(), graph.to_data())
            manifest['version'] = 1
            entries['manifest.json'] = json.dumps(manifest)
            with ZipFile(path, 'w') as archive:
                for key, value in entries.items():
                    archive.writestr(key, value)
            with self.assertRaisesRegex(ValueError, 'individual Remove version'):
                load_snapshot(path, include_feature_graph=True)


class NativeRemoveTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_browser_removes_component_and_batched_bodies_in_one_undo_each(self):
        graph, (created,) = create_components_from_bodies(stock(), [(0, 'Housing')])
        record = component_projection(graph)[0][created]
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        owner.action_manager = manager = ActionManager(scene)
        owner.model_browser = browser = ModelBrowser()
        owner.window.setCentralWidget(browser)
        browser.command_requested.connect(owner.run_browser_command)
        browser.object_command_requested.connect(owner.run_browser_object_command)
        manager.timeline_callback = lambda: browser.refresh(manager)
        manager.install_parametric_graph(graph, reset_history=True)
        key = ('component', record.occurrence.identity)
        browser.rename_display_object(('body', 2), 'Retained sphere')
        browser.set_object_visibility({('body', 2): False})
        menu = browser._component_placement_menu(browser.object_rows[key])
        action = next(action for action in menu.actions() if action.text() == 'Remove')
        self.assertTrue(action.isEnabled())
        action.trigger()
        self.assertNotIn(key, browser.object_rows)
        self.assertEqual(browser.object_rows[('body', 1)].text(0), 'Retained sphere')
        self.assertIn(1, browser.hidden_bodies)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertIn(key, browser.object_rows)
        self.assertTrue(manager.redo_solid())
        self.assertNotIn(key, browser.object_rows)
        for index in [0, 1]:
            browser.object_rows[('body', index)].setSelected(True)
        menu = browser._object_menu(browser.object_rows[('body', 0)])
        delete = next(action for action in menu.actions() if action.text() == 'Delete…')
        self.assertFalse(delete.isEnabled())  # A prior Remove is not a deletable body birth.
        action = next(action for action in menu.actions() if action.text() == 'Remove')
        self.assertTrue(action.isEnabled())
        step_count = len(manager.parametric_graph.features)
        action.trigger()
        self.assertIsNone(manager.current_part)
        self.assertEqual(len(manager.parametric_graph.features), step_count + 2)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.current_part.solids()), 2)
        self.assertTrue(manager.redo_solid())
        self.assertIsNone(manager.current_part)
        owner.report_status.assert_not_called()
