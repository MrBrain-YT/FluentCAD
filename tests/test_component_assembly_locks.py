"""Hierarchy and authored-pose locks are independent and archive-safe."""
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from PySide6 import QtCore, QtWidgets

from UI.model.component_graph import (
    component_occurrence_projection, new_component_parameters, prepare_child_component,
)
from UI.model.component_ground import set_parent_ground
from UI.model.component_pin import active_pins, set_component_pin
from UI.model.component_placement import prepare_placement
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot

from test_nested_component_rigid_group import nested_fixture, roots
from test_rigid_group import fixture
from test_sheet_bend_relief import StraightBendReliefDockTests as _DockFixture


def archive_version(path, version):
    data = BytesIO()
    with ZipFile(path) as source, ZipFile(data, 'w') as destination:
        for name in source.namelist():
            raw = source.read(name)
            if name == 'manifest.json':
                manifest = json.loads(raw)
                manifest['version'] = version
                raw = json.dumps(manifest).encode('utf-8')
            destination.writestr(name, raw)
    return BytesIO(data.getvalue())


class AssemblyLockModelTest(unittest.TestCase):
    def test_pin_stops_authored_move_and_transfer_but_is_not_a_new_solid_operation(self):
        graph, _, _, _, _ = fixture()
        parent_id, occurrence = roots(graph)['Moving A']
        other, _ = roots(graph)['Moving B']
        pinned = set_component_pin(graph, occurrence, True)
        step = pinned.features[-1]
        self.assertEqual(step.kind, 'component_pose_pin')
        self.assertEqual(feature_dependencies(step), {parent_id})
        self.assertIs(pinned.latest_solid, graph.latest_solid)
        self.assertEqual(set(active_pins(pinned.features, pinned.results)), {occurrence})
        self.assertIsNotNone(prepare_placement(pinned, other, (1, 0, 0)))
        self.assertIs(set_component_pin(pinned, occurrence, True), pinned)
        with self.assertRaisesRegex(ValueError, 'Unpin'):
            prepare_placement(pinned, parent_id, (1, 0, 0))
        with self.assertRaisesRegex(ValueError, 'Unpin'):
            prepare_child_component(pinned, occurrence, 'Child before unlock')
        move_body = step.parameters['members'][0]
        attempt = Feature.create('Move pinned body', 'move',
                                 {'body_targets': [move_body], 'translation': [4, 0, 0]}, pinned.latest_solid_id)
        with self.assertRaisesRegex(RebuildError, 'Unpin'):
            pinned.inserting(len(pinned.features), [attempt])
        transfer = Feature.create('Transfer pinned body', 'component_assign',
                                  {'body_ids': [move_body], 'destination': other}, pinned.latest_solid_id)
        with self.assertRaisesRegex(RebuildError, 'Unpin'):
            pinned.inserting(len(pinned.features), [transfer])
        unpinned = set_component_pin(pinned, occurrence, False)
        self.assertIs(unpinned.latest_solid, pinned.latest_solid)
        self.assertEqual(active_pins(unpinned.features, unpinned.results), {})
        self.assertIsNotNone(prepare_placement(unpinned, parent_id, (4, 0, 0)))

    def test_legacy_hierarchy_or_lock_headers_only_open_their_own_records(self):
        graph, _, _, _, _, _, leaf, _ = nested_fixture()
        leaf_occurrence = graph.results[leaf].occurrence.identity
        grounded = set_parent_ground(graph, leaf_occurrence, True)
        with TemporaryDirectory() as directory:
            simple = Path(directory) / 'nested.fcad'
            locked = Path(directory) / 'locked.fcad'
            save_snapshot(simple, graph.latest_solid, [], [], feature_graph=graph)
            save_snapshot(locked, grounded.latest_solid, [], [], feature_graph=grounded)
            self.assertEqual(load_snapshot(archive_version(simple, 126), include_feature_graph=True)[-1].to_data(),
                             graph.to_data())
            self.assertEqual(load_snapshot(archive_version(locked, 149), include_feature_graph=True)[-1].to_data(),
                             grounded.to_data())
            for path, version in ((simple, 149), (locked, 126), (locked, 79)):
                with self.assertRaisesRegex(ValueError, 'nested assembly'):
                    load_snapshot(archive_version(path, version), include_feature_graph=True)
        with self.assertRaisesRegex(ValueError, 'Unground'):
            destination = roots(graph)['Moving B'][0]
            transfer = Feature.create('Transfer one locked body', 'component_assign',
                                      {'body_ids': [graph.body_names[graph.latest_solid_id][2]],
                                       'destination': destination}, grounded.latest_solid_id)
            grounded.inserting(len(grounded.features), [transfer])

    def test_parent_suppression_propagates_through_depth_and_preserves_its_saved_links(self):
        root = Feature.create('Root', 'component_create', new_component_parameters('Root'))
        graph = FeatureGraph([root])
        parent = root.parameters['occurrence_id']
        descendants = []
        for depth in range(8):
            graph, key = prepare_child_component(graph, parent, f'Depth {depth + 1}')
            descendants.append(key)
            parent = graph.results[key].occurrence.identity
        with self.assertRaisesRegex(ValueError, 'nesting limit'):
            prepare_child_component(graph, parent, 'Excess depth')
        changed = graph.with_suppression([root.id], True)
        self.assertEqual(set(changed.blocked) & set(descendants), set(descendants))
        restored = changed.with_suppression([root.id], False)
        for key in descendants:
            self.assertEqual(graph.results[key].occurrence, restored.results[key].occurrence)


class AssemblyHierarchyBrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    _hosted_owner = _DockFixture._hosted_owner

    def test_body_visibility_and_filter_follow_the_tree_without_losing_child_intent(self):
        owner = self._hosted_owner()
        manager, browser = owner.action_manager, owner.model_browser
        graph, _, _, father, parent, child, leaf, _ = nested_fixture()
        manager.install_parametric_graph(graph, reset_history=True)
        records, _, _ = component_occurrence_projection(graph)
        sub = records[child].occurrence.identity
        payload = records[leaf].occurrence.identity
        tree = [browser.object_rows[('component', occurrence)] for occurrence in (parent, sub, payload)]
        self.assertIs(tree[2].parent(), tree[1])
        self.assertIs(tree[1].parent(), tree[0])
        self.assertIsNotNone(browser._component_body_folder(tree[2]))
        browser.filter_objects('nested payload')
        self.assertTrue(all(not row.isHidden() for row in tree))
        unrelated = roots(graph)['Moving B'][1]
        self.assertTrue(browser.object_rows[('component', unrelated)].isHidden())
        browser.filter_objects('')
        tree[0].setCheckState(0, QtCore.Qt.Unchecked)
        self.assertIn(2, browser._component_hidden_bodies)
        self.assertEqual(tree[2].checkState(0), QtCore.Qt.Checked)
        tree[2].setCheckState(0, QtCore.Qt.Unchecked)
        tree[0].setCheckState(0, QtCore.Qt.Checked)
        self.assertIn(2, browser._component_hidden_bodies)
        tree[2].setCheckState(0, QtCore.Qt.Checked)
        self.assertNotIn(2, browser._component_hidden_bodies)
        self.assertEqual(graph.results[father].occurrence.identity, parent)

    def test_browser_parent_child_and_body_select_different_native_targets(self):
        import pyvista as pv

        owner = self._hosted_owner()
        manager, browser = owner.action_manager, owner.model_browser
        graph, _, _, _, parent, child, leaf, _ = nested_fixture()
        manager.install_parametric_graph(graph, reset_history=True)
        owner.plotter.show(auto_close=False)
        records, _, _ = component_occurrence_projection(graph)
        sub = records[child].occurrence.identity
        payload = records[leaf].occurrence.identity
        cases = [
            (('component', parent), {1, 2}),
            (('component', sub), {2}),
            (('component', payload), {2}),
            (('body', 2), {2}),
        ]
        for key, body_indices in cases:
            with self.subTest(key=key):
                row = browser.object_rows[key]
                browser.setCurrentItem(row, 0, QtCore.QItemSelectionModel.ClearAndSelect)
                self.assertEqual(browser.selected_object_keys(), [key])
                self.assertEqual(manager.project_selection.keys(), {key})
                visible_faces = set().union(*(manager.solid_body_face_ids(i) for i in body_indices))
                if key[0] == 'component':
                    self.assertFalse(manager.selected_face_ids)
                    self.assertEqual(browser.selected_move_occurrences(), (key[1],))
                    highlight = manager.project_selection.component_actors[key[1]]
                    mesh = pv.wrap(highlight.GetMapper().GetInput())
                    self.assertEqual(set(mesh.cell_data['face_id']), visible_faces)
                    self.assertFalse(highlight.GetPickable())
                else:
                    self.assertIsNone(browser.selected_move_occurrences())
                    self.assertFalse(manager.project_selection.component_actors)
                    self.assertEqual(manager.selected_face_ids, visible_faces)
        self.assertEqual(manager.project_selection.component_index()[1].get(sub), None)
        self.assertEqual(manager.project_selection.component_at_face(next(iter(manager.solid_body_face_ids(2)))), payload)
        parent_key, child_key = ('component', parent), ('component', payload)
        browser.setCurrentItem(browser.object_rows[parent_key], 0, QtCore.QItemSelectionModel.ClearAndSelect)
        browser.set_object_visibility({child_key: False})
        self.assertEqual(browser.selected_object_keys(), [parent_key])
        self.assertEqual(manager.project_selection.keys(), {parent_key})
        preview = manager.project_selection.component_actors[parent]
        self.assertEqual(set(pv.wrap(preview.GetMapper().GetInput()).cell_data['face_id']), manager.solid_body_face_ids(1))
        browser.set_object_visibility({child_key: True})
        self.assertTrue(manager.solid_body_face_ids(2) <= set(pv.wrap(
            manager.project_selection.component_actors[parent].GetMapper().GetInput()).cell_data['face_id']))
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)

    def test_browser_preserves_empty_nested_occurrence_selection_without_a_fake_body(self):
        owner = self._hosted_owner()
        manager, browser = owner.action_manager, owner.model_browser
        parent = Feature.create('Empty assembly', 'component_create', new_component_parameters('Empty assembly'))
        child = Feature.create('Empty child', 'component_create', new_component_parameters('Empty child', parent=parent.id))
        graph = FeatureGraph([parent, child])
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.assertIsNone(manager.current_part)
        owner.plotter.show(auto_close=False)
        child_key = ('component', child.parameters['occurrence_id'])
        tree = browser.object_rows[child_key]
        browser.setCurrentItem(tree, 0, QtCore.QItemSelectionModel.ClearAndSelect)
        self.assertEqual(browser.selected_object_keys(), [child_key])
        self.assertEqual(manager.project_selection.keys(), {child_key})
        self.assertEqual(browser.selected_move_occurrences(), (child_key[1],))
        self.assertFalse(manager.project_selection.component_actors)
        self.assertFalse(manager.selected_face_ids)
        self.assertFalse(manager.graph_undo)

    def test_native_parent_lock_command_refreshes_row_and_undo_without_moving_geometry(self):
        owner = self._hosted_owner()
        manager, browser = owner.action_manager, owner.model_browser
        graph, _, _, _, _, _, leaf, _ = nested_fixture()
        manager.install_parametric_graph(graph, reset_history=True)
        occurrence = graph.results[leaf].occurrence.identity
        row = browser.object_rows[('component', occurrence)]
        menu = browser._component_placement_menu(row)
        self.addCleanup(menu.deleteLater)
        command = next(a for a in menu.actions() if a.text() == 'Ground To Parent')
        self.assertTrue(command.isEnabled())
        browser.command_requested.connect(owner.run_browser_command)
        command.trigger()
        self.assertIs(manager.current_part, graph.latest_solid)
        self.assertEqual(manager.parametric_graph.features[-1].kind, 'component_ground_to_parent')
        self.assertIn('Grounded to Parent', browser.object_rows[('component', occurrence)].text(0))
        self.assertTrue(manager.undo_solid())
        self.assertNotIn('Grounded to Parent', browser.object_rows[('component', occurrence)].text(0))


del _DockFixture
