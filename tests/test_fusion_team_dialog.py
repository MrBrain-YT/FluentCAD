"""Exercise asynchronous account navigation, review and transfer with a test transport."""
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtWidgets as W

from UI.main.fusion_team_dialog import FusionTeamDialog
from UI.main.shell_language import ShellLanguage
from UI.model.fusion_team import Entry, Project, Version


class TeamDialogTest(TestCase):
    def test_design_export_only_offers_server_formats_and_preserves_returned_bytes(self):
        from io import BytesIO
        from zipfile import ZipFile
        buffer = BytesIO()
        with ZipFile(buffer, 'w') as archive:
            archive.writestr('transport-fixture', b'bytes')
        target = self.root / 'archive.f3z'
        self.team.contents.return_value = (Entry('design', 'Assembly', 'designs'),)
        self.team.archive_formats.return_value = ('v2', ('f3z',))
        self.team.archive.return_value = buffer.getvalue()
        self.connect()
        self.dialog.files.setCurrentRow(0)
        self.assertTrue(self.dialog.archive.isVisible())
        with patch.object(W.QFileDialog, 'getSaveFileName', return_value=(str(target), '')):
            self.dialog.archive.click()
            self.wait()
        self.assertEqual(target.read_bytes(), buffer.getvalue())
        self.assertEqual(self.team.archive.call_args.args[:3], ('p', 'v2', 'f3z'))
        self.team.publish.assert_not_called()

    @classmethod
    def setUpClass(cls):
        cls.app = W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.file = self.root / 'sample.step'
        self.file.write_bytes(b'original')
        self.panel = W.QWidget()
        self.addCleanup(self.panel.deleteLater)
        self.panel.refresh = Mock()
        self.panel.owner = SimpleNamespace(window=self.panel, documents=Mock())
        self.panel.owner.shell_language = ShellLanguage(self.panel.owner)
        self.panel.owner.shell_language.locale = 'Russian'
        self.panel.projects = W.QListWidget(self.panel)
        self.panel.settings = QtCore.QSettings(str(self.root / 'ui.ini'), QtCore.QSettings.IniFormat)
        self.panel.project_offline = False
        self.dialog = FusionTeamDialog(self.panel)
        self.addCleanup(self.dialog.reject)
        self.dialog.show()
        self.team = Mock()
        self.team.hubs.return_value = (Entry('h', 'Team', 'hubs'),)
        self.team.projects.return_value = (Entry('p', 'Project', 'projects'),)
        self.team.project.return_value = Project('p', 'Project', 'folder', 'https://myhub.autodesk360.com/p')
        self.entry = Entry('item', self.file.name, 'items')
        self.team.contents.return_value = (Entry('sub', 'Folder', 'folders'),)
        self.team.download.return_value = self.file.read_bytes()
        self.team.publish.return_value = Version('item', 'v1', 1, self.file.name, 'storage')

    def wait(self):
        deadline = monotonic() + 8
        while self.dialog.job and monotonic() < deadline:
            sleep(.01)
            self.app.processEvents()
        self.assertIsNone(self.dialog.job)

    def connect(self):
        self.dialog.client.setText('public-app-id')
        with patch('UI.main.fusion_team_dialog.fusion_oauth.login', return_value='private-token'), \
                patch('UI.main.fusion_team_dialog.FusionTeam', return_value=self.team):
            self.dialog.login.click()
            self.wait()
        self.assertEqual(self.dialog.location.text(), 'Project')
        self.assertEqual(self.dialog.files.count(), 1)

    def test_navigation_project_web_and_disconnect(self):
        self.connect()
        self.dialog.enter(self.dialog.files.item(0))
        self.wait()
        self.team.contents.assert_called_with('p', 'sub')
        self.dialog.up.click()
        self.wait()
        self.team.contents.assert_called_with('p', 'folder')
        with patch('UI.main.fusion_team_dialog.QtGui.QDesktopServices.openUrl', return_value=True) as launch:
            self.dialog.web.click()
            self.assertEqual(launch.call_args.args[0].toString(), self.team.project.return_value.web)
        self.dialog.login.click()
        self.assertIsNone(self.dialog.team)
        self.assertEqual(self.panel.settings.allKeys(), ['fusion_team/client_id'])

    def test_cancel_then_confirm_upload_and_do_not_replace_an_open_local_document(self):
        self.connect()
        with patch.object(W.QMessageBox, 'exec', return_value=W.QMessageBox.Cancel):
            self.dialog.prepare(self.file)
            self.wait()
        self.team.publish.assert_not_called()
        self.team.contents.side_effect = [(), (self.entry,)]
        with patch.object(W.QMessageBox, 'exec', return_value=W.QMessageBox.Yes):
            self.dialog.prepare(self.file)
            self.wait()
        self.assertTrue(self.dialog.sync.isEnabled(), self.dialog.message.text())
        self.team.publish.assert_called_once()
        self.panel.settings.sync()
        self.assertNotIn('private-token', (self.root / 'ui.ini').read_text())
        self.team.tip.return_value = Version('item', 'v2', 2, self.file.name, 'storage2')
        self.dialog.sync.click()
        self.wait()
        self.panel.owner.documents.document_at_path.assert_called_once_with(self.file)
        self.assertEqual(self.file.read_bytes(), b'original')

    def test_work_offline_prevents_sign_in(self):
        self.panel.project_offline = True
        self.dialog.update_controls()
        self.assertFalse(self.dialog.login.isEnabled())
        self.dialog.client.setText('client')
        with patch('UI.main.fusion_team_dialog.fusion_oauth.login') as login:
            self.dialog.login.click()
            self.assertIsNone(self.dialog.job)
            login.assert_not_called()
