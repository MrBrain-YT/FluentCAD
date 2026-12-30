"""Package UI validates the exact selected files before export and extraction."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from export_ui_fixture import export_to
from PySide6 import QtWidgets

from UI.main.document_tabs import Document
from UI.main.portable_project_dialog import export_current_package, open_project_package
from UI.model.named_project_versions import project_revision
from UI.model.portable_project import review_import

from test_portable_project import linked_project, save_box


_EXPORT = 'UI.main.portable_project_dialog'


class ProjectPackageDialogTest(unittest.TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.project, self.source, _ = linked_project(self.root)
        self.document = Document(path=str(self.project), file_revision=project_revision(self.project))
        self.documents = SimpleNamespace(current=self.document, can_switch=lambda: True, refresh=lambda: None,
                                         open_file=Mock(return_value=True))
        self.owner = SimpleNamespace(documents=self.documents, window=None, report_status=Mock(),
                                     _direct_model_allowed=lambda: True, document_fingerprint=lambda: (1,))
        self.package = self.root / 'Package.fcadpack'

    def export(self, accepted):
        with (patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(self.source), '')),
              export_to(self.package, before_accept=lambda d: d.page.widget.findChild(
                  QtWidgets.QLineEdit).setText(str(self.source))),
              patch(f'{_EXPORT}.review_hosted_model_change', side_effect=accepted if callable(accepted) else None,
                    return_value=accepted) as review):
            result = export_current_package(self.owner)
        return result, review

    def test_external_revision_is_explicit_and_cancel_does_not_create_package(self):
        root_data, source_data = self.project.read_bytes(), self.source.read_bytes()
        result, review = self.export(False)
        self.assertFalse(result)
        self.assertFalse(self.package.exists())
        self.assertTrue(review.call_args.kwargs['project_review'])
        rows = review.call_args.kwargs['details'][1]
        self.assertEqual(rows[0], self.project.name)
        self.assertTrue(rows[1].startswith(self.source.name + ' · '))
        result, _ = self.export(True)
        self.assertTrue(result)
        self.assertEqual(self.project.read_bytes(), root_data)
        self.assertEqual(self.source.read_bytes(), source_data)
        self.assertEqual(review_import(self.package).pins[0].name, self.source.name)

    def test_unsaved_fingerprint_or_changed_disk_revision_refuses_export(self):
        def changed(*_, **__):
            self.owner.document_fingerprint = lambda: (2,)
            return True

        result, _ = self.export(changed)
        self.assertFalse(result)
        self.assertFalse(self.package.exists())
        save_box(self.project, 9.)
        result, review = self.export(True)
        self.assertFalse(result)
        review.assert_not_called()

    def test_extraction_review_cancels_or_opens_only_a_new_native_project(self):
        self.assertTrue(self.export(True)[0])
        with (patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(self.package), '')),
              patch.object(QtWidgets.QFileDialog, 'getExistingDirectory', return_value=str(self.root)),
              patch(f'{_EXPORT}.review_hosted_model_change', side_effect=(False, True)) as review):
            self.assertFalse(open_project_package(self.owner))
            self.documents.open_file.assert_not_called()
            self.assertTrue(open_project_package(self.owner))
            self.assertEqual(review.call_count, 2)
        opened = Path(self.documents.open_file.call_args.kwargs['path'])
        self.assertNotEqual(opened, self.project)
        self.assertEqual(opened.read_bytes(), self.project.read_bytes())
        pin, = review_import(self.package).pins
        self.assertEqual((opened.parent / 'Sources' / pin.digest / pin.name).read_bytes(), self.source.read_bytes())
