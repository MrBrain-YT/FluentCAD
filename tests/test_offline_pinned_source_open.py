"""Open a checked native pin as an independent local copy, never as its original."""
from dataclasses import replace
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtWidgets

from UI.main import external_component_commands as commands
from UI.main.content import LayoutManager
from UI.model.snapshot import load_snapshot, save_snapshot
import test_offline_link_source_routes as linked_fixture
from test_project_offline_mode import no_foreign_access


class OfflinePinnedSourceOpenTest(TestCase):
    def setUp(self):
        fixture = linked_fixture.OfflineLinkedProjectRoutesTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.fixture = fixture
        self.owner, self.panel, self.docs = fixture.owner, fixture.panel, fixture.owner.documents
        self.offline = fixture.fixture.offline
        self.source = fixture.fixture.remote
        self.bundle, self.pin = fixture.bundle, fixture.pin
        self.occurrence = fixture.occurrence
        self.original_source = self.source.read_bytes()
        self.original_pin = self.pin.read_bytes()
        self.original_assembly = self.bundle.read_bytes()
        self.source_graph = load_snapshot(self.pin, include_feature_graph=True)[-1]
        fixture.turn_offline()
        self.assertTrue(self.docs.open_file(path=self.bundle))
        self.assembly = self.docs.current
        fixture.manager.parametric_graph = fixture.graph
        self.owner.document_state_from_snapshot = self.full_state

    @staticmethod
    def full_state(data):
        state = LayoutManager.document_state_from_snapshot(data)
        return {**state, 'shape': state['current']}

    def open_from_browser(self):
        return self.owner.run_browser_command(f'external_component:open:{self.occurrence}')

    def test_exact_native_pin_opens_separate_tab_and_can_only_save_as_a_new_resident_copy(self):
        initial_graph = self.fixture.graph.to_data()
        self.owner.write_document_snapshot = lambda path: save_snapshot(
            path, self.source_graph.latest_solid, [], [], feature_graph=self.source_graph)
        with (no_foreign_access(self.fixture.fixture.shared),
              patch.object(QtWidgets.QFileDialog, 'getOpenFileName', side_effect=AssertionError('outside source picker')),
              patch.object(commands, 'review_remembered_source', side_effect=AssertionError('remembered source touched')),
              patch.object(commands, 'read_external_revision', side_effect=AssertionError('original revision read'))):
            self.assertTrue(self.open_from_browser())
            copied = self.docs.current
            self.assertIsNot(copied, self.assembly)
            self.assertIsNone(copied.path)
            self.assertTrue(copied.dirty)
            self.assertIn('Копия офлайн-источника', copied.title)
            self.assertEqual(copied.state['graph'].to_data(), self.source_graph.to_data())
            self.assertEqual(self.assembly.path, str(self.bundle))
            self.assertFalse(self.assembly.dirty)
            self.assertEqual(self.fixture.graph.to_data(), initial_graph)
            # Going online must not silently turn the detached tab into a
            # generic replacement writer for its immutable package member.
            self.assertTrue(self.panel.set_project_offline(False))
            for protected in (self.pin, self.bundle, self.source, self.fixture.fixture.local):
                with self.subTest(path=protected.name), patch.object(
                        QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(protected), '')):
                    self.assertFalse(self.docs.save())
                    self.assertIs(self.docs.current, copied)
                    self.assertIsNone(copied.path)
            target = self.offline / 'Local source copy.fcad'
            with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(target), '')) as choose:
                self.assertTrue(self.docs.save())
            self.assertEqual(Path(choose.call_args.args[2]).parent, self.offline)
            self.assertEqual(copied.path, str(target))
            self.assertIsNone(copied.offline_copy_workspace)
        self.assertEqual(load_snapshot(target, include_feature_graph=True)[-1].to_data(), self.source_graph.to_data())
        self.assertEqual(self.source.read_bytes(), self.original_source)
        self.assertEqual(self.pin.read_bytes(), self.original_pin)
        self.assertEqual(self.bundle.read_bytes(), self.original_assembly)

    def test_missing_or_changed_local_pin_never_falls_back_to_original(self):
        with (no_foreign_access(self.fixture.fixture.shared),
              patch.object(QtWidgets.QFileDialog, 'getOpenFileName', side_effect=AssertionError('picker')),
              patch.object(commands, 'review_remembered_source', side_effect=AssertionError('remembered provider read'))):
            self.pin.unlink()
            self.assertFalse(self.open_from_browser())
            self.assertIs(self.docs.current, self.assembly)
            self.pin.write_bytes(self.original_pin[:-1] + bytes([self.original_pin[-1] ^ 1]))
            self.assertFalse(self.open_from_browser())
            self.assertIs(self.docs.current, self.assembly)
            self.pin.write_bytes(self.original_pin)
            self.assertTrue(self.open_from_browser())
        self.assertEqual(self.source.read_bytes(), self.original_source)

    def test_edited_assembly_must_have_exact_saved_pin_and_unchanged_disk_revision(self):
        graph, step = self.fixture.graph, self.fixture.step
        with no_foreign_access(self.fixture.fixture.shared):
            stale = graph.replacing(replace(step, parameters={**step.parameters, 'revision': 'ab' * 32}))
            self.fixture.manager.parametric_graph = stale
            self.fixture.manager.current_part = stale.latest_solid
            self.assertFalse(self.open_from_browser())
            self.assertIn('не закреплена', self.owner.report_status.call_args.args[0])
            self.fixture.manager.parametric_graph = graph
            self.fixture.manager.current_part = graph.latest_solid
            with self.bundle.open('ab') as stream:
                stream.write(b'changed')
            self.assertFalse(self.open_from_browser())
            self.assertIn('изменился на диске', self.owner.report_status.call_args.args[0])
        self.assertIs(self.docs.current, self.assembly)

    def test_change_during_preparation_cancels_before_installing_inspection_tab(self):
        def changed(snapshot):
            self.pin.write_bytes(self.original_pin + b'changed during state conversion')
            return self.full_state(snapshot)

        with (no_foreign_access(self.fixture.fixture.shared),
              patch.object(self.owner, 'document_state_from_snapshot', side_effect=changed)):
            self.assertFalse(self.open_from_browser())
            self.assertIn('изменились', self.owner.report_status.call_args.args[0])
        self.assertIs(self.docs.current, self.assembly)
        self.assertEqual(len([doc for doc in self.docs.documents if doc.offline_copy_workspace]), 0)

    def test_returning_online_during_snapshot_conversion_cancels_the_offline_open(self):
        def changed(snapshot):
            self.assertTrue(self.panel.set_project_offline(False))
            return self.full_state(snapshot)

        with (no_foreign_access(self.fixture.fixture.shared),
              patch.object(self.owner, 'document_state_from_snapshot', side_effect=changed)):
            self.assertFalse(self.open_from_browser())
        self.assertIs(self.docs.current, self.assembly)
        self.assertFalse(self.panel.project_offline)
        self.assertEqual(self.source.read_bytes(), self.original_source)
        self.assertEqual(self.pin.read_bytes(), self.original_pin)
