"""Named history can be browsed and promoted only against a reviewed project."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6 import QtWidgets

from UI.main.document_tabs import Document
from UI.main.named_project_versions_dialog import (
    NamedVersionPicker, open_named_versions, promote_named_version, save_named_version,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.named_project_versions import list_named_versions, project_revision
from UI.model.snapshot import save_snapshot


def save_box(path, size):
    primitive = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': [size, 10., 12.]})
    model = FeatureGraph([primitive])
    save_snapshot(path, model.latest_solid, [], [], feature_graph=model)
    return model


class NamedVersionDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.enterContext(patch('UI.model.local_versions._root', return_value=self.root / 'history'))
        self.path = self.root / 'Source.fcad'
        self.first = save_box(self.path, 2.)
        self.first_bytes = self.path.read_bytes()
        self.document = Document(path=str(self.path), file_revision=project_revision(self.path), title='Source')
        self.docs = SimpleNamespace(current=self.document, can_switch=lambda: True, refresh=lambda: None,
                                    add=Mock(return_value=True), reload_promoted_current=Mock(return_value=True))
        self.owner = SimpleNamespace(
            documents=self.docs, window=None, document_fingerprint=lambda: (1,),
            document_state_from_snapshot=lambda data: {'graph': data[5]},
            panel_inputs=SimpleNamespace(getText=Mock(return_value=('Café plan', True))),
            report_status=Mock(), _direct_model_allowed=lambda: True,
        )

    def save_named_and_change_current(self):
        self.assertTrue(save_named_version(self.owner))
        new = save_box(self.path, 5.)
        self.document.file_revision = project_revision(self.path)
        return new

    def choose(self, _owner, picker):
        self.assertTrue(picker.property('anchorUnderCube'))
        self.assertFalse(picker.use.isEnabled())
        picker.search.setText('Cafe\u0301')
        self.assertEqual(picker.rows.count(), 1)
        picker.rows.setCurrentRow(0)
        self.assertTrue(picker.use.isEnabled())
        return QtWidgets.QDialog.Accepted

    def test_history_uses_exact_named_bytes_and_keeps_current_file(self):
        self.save_named_and_change_current()
        current = self.path.read_bytes()
        with patch('UI.main.named_project_versions_dialog.run_viewport_tool', side_effect=self.choose):
            self.assertTrue(open_named_versions(self.owner))
        opened = self.docs.add.call_args.args[0]
        self.assertIsNone(opened.path)
        self.assertTrue(opened.dirty)
        self.assertFalse(self.docs.add.call_args.kwargs['reuse_blank'])
        self.assertEqual(opened.state['graph'].to_data(), self.first.to_data())
        self.assertEqual(self.path.read_bytes(), current)

    def test_promote_requires_second_review_and_preserves_a_named_backup(self):
        self.save_named_and_change_current()
        current = self.path.read_bytes()
        with (patch('UI.main.named_project_versions_dialog.run_viewport_tool', side_effect=self.choose),
              patch('UI.main.named_project_versions_dialog.review_hosted_model_change',
                    side_effect=(False, True)) as confirm):
            self.assertFalse(promote_named_version(self.owner))
            self.assertEqual(self.path.read_bytes(), current)
            self.assertTrue(promote_named_version(self.owner))
            self.assertEqual(confirm.call_count, 2)
        self.assertEqual(self.path.read_bytes(), self.first_bytes)
        copies = {version.name: version.path.read_bytes() for version in list_named_versions(self.path)}
        self.assertEqual(copies.pop('Café plan'), self.first_bytes)
        self.assertEqual(list(copies.values()), [current])
        self.docs.reload_promoted_current.assert_called_once()

    def test_already_changed_on_disk_or_stale_tab_never_reads_or_promotes_review(self):
        self.save_named_and_change_current()

        def switch(owner, picker):
            result = self.choose(owner, picker)
            self.docs.current = Document()
            return result

        with patch('UI.main.named_project_versions_dialog.run_viewport_tool', side_effect=switch):
            self.assertFalse(open_named_versions(self.owner))
        self.docs.add.assert_not_called()
        self.docs.current = self.document
        save_box(self.path, 9.)
        current = self.path.read_bytes()
        with patch('UI.main.named_project_versions_dialog.run_viewport_tool') as picker:
            self.assertFalse(promote_named_version(self.owner))
            picker.assert_not_called()
        self.assertEqual(self.path.read_bytes(), current)

    def test_filter_does_not_select_another_version_without_review(self):
        self.save_named_and_change_current()
        self.owner.panel_inputs.getText.return_value = ('Second', True)
        self.assertTrue(save_named_version(self.owner))
        rows = list_named_versions(self.path)
        picker = NamedVersionPicker(self.path, rows, 'Open version', 'Choose version', str)
        self.addCleanup(picker.deleteLater)
        picker.rows.setCurrentRow(0)
        selected = picker.selection
        self.assertIsNotNone(selected)
        picker.search.setText('missing')
        self.assertIsNone(picker.selection)
        self.assertFalse(picker.use.isEnabled())
        self.assertEqual(picker.details.text(), 'No matching versions.')
        picker.search.clear()
        self.assertIsNone(picker.selection)
        picker.accept()
        self.assertNotEqual(picker.result(), QtWidgets.QDialog.Accepted)
