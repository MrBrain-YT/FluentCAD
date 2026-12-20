"""Use an explicitly selected source's local history without opening or editing it."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets

from UI.main.external_component_commands import SavedExternalRevisionsDialog
from UI.main.named_project_versions_dialog import NamedVersionPicker
from UI.model.external_component import read_external_revision
from UI.model.external_named_revision import named_external_versions, read_named_external_revision
from UI.model.feature_graph import FeatureGraph
from UI.model.named_project_versions import project_revision, save_named_version

from test_external_component_edit import NativeExternalEditTest as _Fixture, install_viewport_review_host
from test_external_component_reference import box, save


class ExternalSavedRevisionModelTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.source = self.root / 'Source.fcad'
        self.step = box('Original', (4, 6, 8))
        save(self.source, FeatureGraph([self.step]))
        self.first = read_external_revision(self.source)
        save_named_version(self.source, 'Original size', project_revision(self.source))
        save(self.source, FeatureGraph([replace(self.step, parameters={**self.step.parameters,
                                                                       'dimensions': [7, 6, 8]})]))

    def test_exact_named_revision_bytes_are_reviewed_without_replacing_current_source(self):
        latest = self.source.read_bytes()
        path, stamp, versions = named_external_versions(self.source, self.source.name)
        self.assertEqual(path, self.source)
        self.assertEqual(len(versions), 1)
        archived = read_named_external_revision(path, stamp, versions[0], self.first.source)
        self.assertEqual(archived, self.first)
        self.assertNotEqual(archived.revision, read_external_revision(path).revision)
        self.assertEqual(self.source.read_bytes(), latest)

    def test_named_revision_rejects_stale_sidecar_and_conflicting_source_identities(self):
        path, stamp, versions = named_external_versions(self.source, self.source.name)
        with self.assertRaisesRegex(ValueError, 'different reviewed source bodies'):
            read_named_external_revision(path, stamp, versions[0], 'another component')
        save(versions[0].path, FeatureGraph([box('Different member', (4, 6, 8))]))
        with self.assertRaisesRegex(ValueError, 'source or named version changed'):
            read_named_external_revision(path, stamp, versions[0], self.first.source)
        with self.assertRaisesRegex(ValueError, 'original source filename'):
            named_external_versions(self.source, 'Other.fcad')
        with self.assertRaisesRegex(ValueError, 'reference itself'):
            named_external_versions(self.source, self.source.name, self.source)


class ExternalSavedRevisionDockTest(unittest.TestCase):
    setUpClass = classmethod(_Fixture.setUpClass.__func__)
    action_names = _Fixture.action_names
    _setup_fixture = _Fixture.setUp

    def setUp(self):
        self._setup_fixture()
        install_viewport_review_host(self.owner)
        project = read_external_revision(self.source)
        self.archive = save_named_version(self.source, 'Pinned baseline', project_revision(self.source))
        # Advance the current file while keeping the assembly pinned to its
        # former contents. Save another named version with the same body ID.
        current_graph = project.members[0]['id']
        from UI.model.snapshot import load_snapshot
        _, _, _, source_graph = load_snapshot(self.source, include_feature_graph=True)
        native = source_graph.features[0]
        self.assertIn(native.id, current_graph)
        newer = source_graph.replacing(replace(native, parameters={**native.parameters, 'dimensions': [7, 4, 6]}))
        save(self.source, newer)
        self.second = read_external_revision(self.source)
        save_named_version(self.source, 'Longer stock', project_revision(self.source))
        self.owner.documents.documents = []

    def drive(self, accepted):
        selected, errors = [], []
        scene = self.manager.plotter

        def run():
            dialog = self.owner.panel_inputs.active_dialog
            try:
                self.assertIsInstance(dialog, NamedVersionPicker)
                self.assertFalse(dialog.isWindow())
                dialog.search.setText('Longer')
                self.assertEqual(dialog.rows.count(), 1)
                dialog.rows.setCurrentRow(0)
                dialog.accept()
                QtCore.QTimer.singleShot(0, review)
            except BaseException as error:
                errors.append(error)
                if dialog is not None:
                    dialog.reject()

        def review():
            dialog = self.owner.panel_inputs.active_dialog
            try:
                self.assertIsInstance(dialog, SavedExternalRevisionsDialog)
                self.assertFalse(dialog.isWindow())
                self.assertEqual(dialog.revision().revision, self.second.revision)
                dialog.preview_button.click()
                self.assertIn('external-component-revision-preview', scene.actors)
                self.assertIs(self.manager.parametric_graph, self.graph)
                selected.append(dialog.revision().revision)
                if accepted:
                    dialog.accept()
                else:
                    dialog.reject()
            except BaseException as error:
                errors.append(error)
                if dialog is not None:
                    dialog.reject()

        timer = QtCore.QTimer(singleShot=True)
        timer.timeout.connect(run)
        timer.start(0)
        try:
            with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(self.source), '')):
                result = self.owner.run_browser_command('external_component:named_revision:' + self.occurrence)
        finally:
            timer.stop()
        if errors:
            raise errors[0]
        self.assertEqual(selected, [self.second.revision])
        self.assertNotIn('external-component-revision-preview', scene.actors)
        return result

    def test_cancel_then_apply_named_version_changes_only_assembly_pin(self):
        self.assertIn('Choose From Local Version History…', self.action_names())
        source, older_copy = self.source.read_bytes(), self.archive.read_bytes()
        self.assertFalse(self.drive(False))
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertTrue(self.drive(True))
        current = self.manager.parametric_graph.feature_step(self.key)
        self.assertEqual(current.parameters['revision'], self.second.revision)
        self.assertEqual(current.parameters['basename'], self.source.name)
        self.assertEqual(self.source.read_bytes(), source)
        self.assertEqual(self.archive.read_bytes(), older_copy)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), self.graph.to_data())


del _Fixture
