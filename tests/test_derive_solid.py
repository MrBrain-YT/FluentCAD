"""Selected-source identity, real root bodies, offline replay and native controls."""

from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from zipfile import ZipFile

import pyvista as pv
from PySide6 import QtCore, QtWidgets

from test_external_component_reference import box, save
from UI.main.content import LayoutManager
from UI.main.derive_commands import DeriveBodySelectionDialog, DeriveUpdateDialog
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import component_projection
from UI.model.derive_solid import (
    DERIVE_KIND, DERIVED_LOCAL_KIND, derived_label, prepare_derive_break,
    prepare_derive_insert, prepare_derive_update, read_derive_source,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


class DeriveFixture:
    def source_files(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.path = self.folder / 'Original.fcad'
        self.alternate = self.folder / 'reviewed' / self.path.name
        self.alternate.parent.mkdir()
        self.first = box('A', (2., 3., 4.), (25., 0., 0.))
        self.second = replace(box('B', (3., 4., 5.), (65., 0., 0.)), input_id=self.first.id)
        self.source = FeatureGraph([self.first, self.second]).edit_body_material(
            [0], {'name': 'Aluminum', 'density_kg_m3': 2700})
        self.names = self.source.body_names[self.second.id]
        save_snapshot(self.path, self.source.latest_solid, [], [], feature_graph=self.source, visibility={
            'hidden_bodies': [0], 'visible_planes': [], 'visible_sketch': None,
            'body_labels': [{'id': self.names[0], 'name': 'Seed A'}, {'id': self.names[1], 'name': 'Seed B'}],
        })
        changed_first = replace(self.first, parameters={**self.first.parameters, 'dimensions': [8., 3., 4.]})
        changed_second = replace(self.second, parameters={**self.second.parameters, 'dimensions': [9., 4., 5.]})
        third = replace(box('Unrelated new item', (1., 1., 1.), (200., 0., 0.)), input_id=self.second.id)
        newer = self.source.replacing(changed_first).replacing(changed_second)
        self.newer = newer.inserting(len(newer.features), [third]).edit_body_material(
            [0], {'name': 'Steel', 'density_kg_m3': 7850})
        save(self.alternate, self.newer)
        self.root = FeatureGraph([box('Destination', (2., 2., 2.))])


class ModelDeriveTest(DeriveFixture, TestCase):
    def setUp(self):
        self.source_files()

    def test_selected_only_root_geometry_offline_and_stable_after_revision(self):
        reference = read_derive_source(self.path)
        self.assertEqual([row.name for row in reference.bodies], ['Seed A', 'Seed B'])
        destination, key = prepare_derive_insert(self.root, reference, [self.names[0]])
        self.assertEqual(component_projection(destination)[0], {})
        self.assertEqual(len(destination.latest_solid.solids()), 2)
        self.assertEqual(destination.feature_step(key).kind, DERIVE_KIND)
        self.assertNotIn(str(self.path.parent), json.dumps(destination.to_data()))
        original, derived = destination.latest_solid.solids()
        self.assertTrue(original.is_same(self.root.latest_solid.solids()[0]))
        self.assertAlmostEqual(derived.volume, 24.)
        self.assertAlmostEqual(derived.center().X, 25.)
        identity = destination.body_names[key][1]
        self.assertEqual(derived_label(destination, identity), ('Seed A', key, True))
        self.assertEqual(destination.body_material(1), self.source.body_material(0))
        updated = prepare_derive_update(destination, key, read_derive_source(self.alternate))
        self.assertEqual(len(updated.latest_solid.solids()), 2)
        self.assertEqual(updated.body_names[key][1], identity)
        self.assertAlmostEqual(updated.latest_solid.solids()[1].volume, 96.)
        self.assertEqual(updated.body_material(1), self.newer.body_material(0))
        self.assertTrue(updated.latest_solid.solids()[0].is_same(original))
        target = self.folder / 'Destination.fcad'
        save(target, updated, {'undo': [destination.to_data()], 'redo': []})
        self.path.unlink()
        self.alternate.unlink()
        with patch('UI.model.derive_solid.read_source_bytes', side_effect=AssertionError('unexpected source read')):
            _, _, _, reloaded, history = load_snapshot(target, include_feature_graph=True, include_graph_history=True)
        self.assertEqual(reloaded.body_names[key], updated.body_names[key])
        self.assertAlmostEqual(reloaded.latest_solid.solids()[1].volume, 96.)
        self.assertEqual(history['undo'][0], destination.to_data())
        with ZipFile(target) as archive:
            self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 67)

    def test_downstream_move_rebuild_and_break_keeps_geometry_and_unlocks_material(self):
        derived, key = prepare_derive_insert(self.root, read_derive_source(self.path), [self.names[0]])
        identity = derived.body_names[key][1]
        step = Feature.create('Downstream move', 'move', {'body_targets': [identity], 'translation': [0., 7., 0.]}, key)
        moved = derived.inserting(len(derived.features), [step])
        advanced = prepare_derive_update(moved, key, read_derive_source(self.alternate))
        self.assertAlmostEqual(advanced.latest_solid.solids()[1].center().Y, 7.)
        self.assertAlmostEqual(advanced.latest_solid.solids()[1].volume, 96.)
        with self.assertRaisesRegex(ValueError, 'external source'):
            advanced.edit_body_material([1], None)
        detached = prepare_derive_break(advanced, key)
        detached_step = detached.feature_step(key)
        self.assertEqual(detached_step.kind, DERIVED_LOCAL_KIND)
        self.assertEqual(set(detached_step.parameters), {'members'})
        self.assertNotIn('source_body', detached_step.parameters['members'][0])
        self.assertNotIn(self.names[0], json.dumps(detached.to_data()))
        self.assertIs(detached.latest_solid, advanced.latest_solid)
        self.assertEqual(detached.body_names, advanced.body_names)
        self.assertEqual(detached.body_material(1), advanced.body_material(1))
        self.assertIsNone(detached.edit_body_material([1], None).body_material(1))
        with self.assertRaisesRegex(ValueError, 'active linked'):
            prepare_derive_update(detached, key, read_derive_source(self.alternate))

    def test_revision_that_only_changes_an_unselected_body_keeps_selected_native_geometry(self):
        selected, key = prepare_derive_insert(self.root, read_derive_source(self.path), [self.names[0]])
        alternate = self.source.replacing(replace(self.second, parameters={**self.second.parameters,
                                                                            'dimensions': [8., 4., 5.]}))
        save(self.alternate, alternate)
        changed = prepare_derive_update(selected, key, read_derive_source(self.alternate))
        self.assertIsNot(changed, selected)
        self.assertNotEqual(changed.feature_step(key).parameters['revision'], selected.feature_step(key).parameters['revision'])
        self.assertIs(changed.latest_solid, selected.latest_solid)
        self.assertEqual(changed.body_names, selected.body_names)

    def test_suppress_and_restore_a_derive_group_without_reading_its_file(self):
        derived, key = prepare_derive_insert(self.root, read_derive_source(self.path), list(self.names))
        self.path.unlink()
        with patch('UI.model.derive_solid.read_source_bytes', side_effect=AssertionError('unexpected source read')):
            suppressed = derived.with_suppression([key], True)
            restored = suppressed.with_suppression([key], False)
        self.assertIs(suppressed.latest_solid, self.root.latest_solid)
        self.assertEqual(restored.body_names[key], derived.body_names[key])
        self.assertEqual([round(body.volume) for body in restored.latest_solid.solids()], [8, 24, 60])

    def test_rejects_impostor_missing_identity_nested_sources_and_wrong_version(self):
        destination, key = prepare_derive_insert(FeatureGraph(), read_derive_source(self.path), [self.names[0]])
        save(self.alternate, FeatureGraph([box('Same size but new ID', (2., 3., 4.))]))
        with self.assertRaisesRegex(ValueError, 'missing a selected body identity'):
            prepare_derive_update(destination, key, read_derive_source(self.alternate))
        with self.assertRaisesRegex(ValueError, 'cannot reference itself'):
            read_derive_source(self.path, destination_path=self.path)
        target = self.folder / 'Nested.fcad'
        save(target, destination)
        with self.assertRaisesRegex(ValueError, 'without components or other derived'):
            read_derive_source(target)
        with ZipFile(target) as archive:
            payload = {name: archive.read(name) for name in archive.namelist()}
        manifest = json.loads(payload['manifest.json'])
        manifest['version'] = 66
        payload['manifest.json'] = json.dumps(manifest)
        with ZipFile(target, 'w') as archive:
            for name, value in payload.items():
                archive.writestr(name, value)
        with self.assertRaisesRegex(ValueError, 'Invalid derived solid version'):
            load_snapshot(target, include_feature_graph=True)

    def test_multiple_members_use_review_order_and_validate_suppressed_payload(self):
        source = read_derive_source(self.path)
        graph, key = prepare_derive_insert(self.root, source, reversed(self.names))
        self.assertEqual([round(body.volume) for body in graph.latest_solid.solids()], [8, 60, 24])
        step = graph.feature_step(key)
        step.parameters['members'][0]['slot'] = '0' * 24
        with self.assertRaisesRegex(ValueError, 'does not match its saved source'):
            graph.replacing(replace(step, suppressed=True))


class NativeDeriveTest(DeriveFixture, TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.source_files()
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        self.owner = owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        owner.documents = Mock(current=Mock(path=None))
        self.browser = browser = owner.model_browser = ModelBrowser()
        owner.window.setCentralWidget(browser)
        self.manager = manager = owner.action_manager = ActionManager(scene)
        browser.command_requested.connect(owner.run_browser_command)
        browser.object_command_requested.connect(owner.run_browser_object_command)
        manager.timeline_callback = lambda: browser.refresh(manager)
        manager.install_parametric_graph(self.root, reset_history=True)

    def invoke(self, command, kind, *, approve=True, path=None, rows=()):
        seen = []

        def respond():
            dialog = self.app.activeModalWidget()
            seen.append(type(dialog))
            if not isinstance(dialog, kind):
                if dialog is not None:
                    dialog.reject()
                return
            for row in rows:
                dialog.table.item(row, 0).setCheckState(QtCore.Qt.Checked)
            button = QtWidgets.QDialogButtonBox.Ok if approve else QtWidgets.QDialogButtonBox.Cancel
            if kind == QtWidgets.QMessageBox:
                dialog.button(QtWidgets.QMessageBox.Ok if approve else QtWidgets.QMessageBox.Cancel).click()
            else:
                if dialog.buttons.button(button).isEnabled():
                    dialog.buttons.button(button).click()
                else:
                    dialog.reject()

        timer = QtCore.QTimer(singleShot=True)
        timer.timeout.connect(respond)
        timer.start(0)
        try:
            with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(str(path or self.path), '')):
                result = self.owner.run_browser_command(command)
        finally:
            timer.stop()
        self.assertEqual(seen, [kind], self.owner.report_status.call_args_list)
        return result

    def test_source_side_derive_creates_an_unsaved_design_without_touching_source(self):
        source_bytes = self.path.read_bytes()
        self.manager.install_parametric_graph(self.source, reset_history=True)
        self.owner.documents.current.path = str(self.path)
        self.owner.documents.can_switch.return_value = True
        self.owner.documents.add.return_value = True
        self.assertFalse(self.invoke('derive_to_new', DeriveBodySelectionDialog, approve=False, rows=(1,)))
        self.owner.documents.add.assert_not_called()
        self.assertTrue(self.invoke('derive_to_new', DeriveBodySelectionDialog, rows=(1,)))
        document = self.owner.documents.add.call_args.args[0]
        self.assertEqual(self.owner.documents.add.call_args.kwargs, {'reuse_blank': False})
        self.assertIsNone(document.path)
        self.assertTrue(document.dirty)
        graph = document.state['graph']
        self.assertEqual(len(graph.latest_solid.solids()), 1)
        self.assertAlmostEqual(graph.latest_solid.solids()[0].volume, 60.)
        self.assertEqual(graph.features[0].parameters['members'][0]['source_body'], self.names[1])
        self.assertEqual(document.state['history']['undo'], [FeatureGraph().to_data()])
        self.assertIs(self.manager.parametric_graph, self.source)
        self.assertEqual(self.path.read_bytes(), source_bytes)

    def test_source_side_refuses_older_saved_file_for_dirty_geometry(self):
        self.manager.install_parametric_graph(self.newer, reset_history=True)
        self.owner.documents.current.path = str(self.path)
        self.owner.documents.can_switch.return_value = True
        self.assertFalse(self.owner.run_browser_command('derive_to_new'))
        self.owner.documents.add.assert_not_called()
        self.assertIn('differs from its saved source', self.owner.report_status.call_args.args[0])

    def test_insert_review_update_cancel_then_detach_and_undo(self):
        self.assertFalse(self.invoke('insert_derive', DeriveBodySelectionDialog, approve=False, rows=(0,)))
        self.assertIs(self.manager.parametric_graph, self.root)
        self.assertTrue(self.invoke('insert_derive', DeriveBodySelectionDialog, rows=(0,)))
        graph = self.manager.parametric_graph
        key = graph.latest_solid_id
        row = self.browser.object_rows['body', 1]
        self.assertEqual(row.text(0), 'Seed A')
        self.assertIn(self.path.name, row.toolTip(0))
        menu = self.browser._object_menu(row)
        self.addCleanup(menu.deleteLater)
        self.assertIn('Break Derive Link…', {action.text() for action in menu.actions()})
        self.assertFalse(self.invoke(f'derive:update:{key}', DeriveUpdateDialog, approve=False, path=self.alternate))
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertTrue(self.invoke(f'derive:update:{key}', DeriveUpdateDialog, path=self.alternate))
        self.assertAlmostEqual(self.manager.current_part.solids()[1].volume, 96.)
        source_bytes = self.alternate.read_bytes()
        before = self.manager.current_part
        self.assertTrue(self.invoke(f'derive:detach:{key}', QtWidgets.QMessageBox))
        self.assertIs(self.manager.current_part, before)
        self.assertEqual(self.alternate.read_bytes(), source_bytes)
        self.assertEqual(self.manager.parametric_graph.feature_step(key).kind, DERIVED_LOCAL_KIND)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.feature_step(key).kind, DERIVE_KIND)
        self.assertTrue(self.manager.undo_solid())
        self.assertAlmostEqual(self.manager.current_part.solids()[1].volume, 24.)
