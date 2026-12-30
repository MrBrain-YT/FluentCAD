"""Exercise asynchronous account navigation, review and transfer with a test transport."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import requests
from PySide6 import QtCore, QtWidgets as W

from UI.main.fusion_team_dialog import ConflictDialog, FusionTeamDialog
from UI.main.shell_language import ShellLanguage
from UI.model.fusion_sync import Binding, binding_key, digest
from UI.model.fusion_team import Entry, FusionError, FusionTeam, Project, Version
from test_fusion_team import OBJECT, PREVIOUS, SIGNED, response, tip, transfer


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
        def choose(dialog):
            self.assertEqual(dialog.objectName(), 'exportDialog')
            self.assertEqual(dialog.format.count(), 1)
            self.assertEqual(dialog.name.text(), 'Assembly')
            self.assertEqual(dialog.destination.suffix, '.f3z')
            dialog.folder.setText(str(target.parent))
            dialog.name.setText(target.stem)
            return W.QDialog.Accepted

        with patch.object(W.QDialog, 'exec', choose):
            self.dialog.archive.click()
            self.wait()
        self.assertEqual(target.read_bytes(), buffer.getvalue())
        self.assertEqual(self.team.archive.call_args.args[:3], ('p', 'v2', 'f3z'))
        self.team.publish.assert_not_called()

    def test_design_export_switches_available_formats_and_cancel_stops_download(self):
        self.team.contents.return_value = (Entry('design', 'Plate.f3d', 'designs'),)
        self.team.archive_formats.return_value = ('v2', ('f3d', 'f3z'))
        self.connect()
        self.dialog.files.setCurrentRow(0)
        paths = []

        def choose(dialog):
            paths.append(dialog.destination.name)
            dialog.format.setCurrentIndex(1)
            paths.append(dialog.destination.name)
            return W.QDialog.Rejected

        with patch.object(W.QDialog, 'exec', choose):
            self.dialog.archive.click()
            self.wait()
        self.assertEqual(paths, ['Plate.f3d', 'Plate.f3z'])
        self.team.archive.assert_not_called()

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
        self.team.tip.return_value = self.team.publish.return_value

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

    def test_details_use_selected_project_and_open_only_trusted_resource_links(self):
        project = replace(self.team.project.return_value, hub='h', extension='projects:autodesk.core:Project',
                          scopes=('global', 'team'), project_type='Example')
        self.team.project.return_value = project
        url = 'https://myhub.autodesk360.com/g/items/123'
        self.team.contents.return_value = (replace(self.entry, web=url),)
        self.connect()
        details = []

        def capture(dialog):
            details.append(dialog.findChild(W.QPlainTextEdit, 'fusionProjectDetails').toPlainText())
            return W.QDialog.Rejected

        with patch.object(W.QDialog, 'exec', capture):
            self.dialog.details.click()
        for field in ('ID проекта', 'ID команды', 'folder', project.extension, 'global, team', project.web):
            self.assertIn(field, details[0])
        self.assertFalse(self.dialog.entry_web.isVisible())
        self.dialog.files.setCurrentRow(0)
        self.assertTrue(self.dialog.entry_web.isVisible())
        with patch('UI.main.fusion_team_dialog.QtGui.QDesktopServices.openUrl', return_value=True) as launch:
            self.dialog.entry_web.click()
            self.assertEqual(launch.call_args.args[0].toString(), url)
            self.dialog.project = replace(project, web='https://myhub.autodesk360.com@other.invalid/')
            self.dialog.open_web()
            self.dialog.update_controls()
            self.assertFalse(self.dialog.web.isEnabled())
            self.panel.project_offline = True
            self.dialog.open_entry_web()
            launch.assert_called_once()
        self.panel.project_offline = False
        self.dialog.login.click()
        self.assertFalse(self.dialog.details.isEnabled())
        self.assertFalse(self.dialog.entry_web.isVisible())

    def prepare_conflict(self, *, document_open=False):
        self.record = Binding('p', 'item', str(self.file), 'v1', digest(b'original'))
        self.key = binding_key('p', 'item')
        self.panel.settings.setValue(self.key, self.record.encode())
        self.file.write_bytes(b'local')
        self.team.contents.return_value = (self.entry,)
        self.team.tip.return_value = Version('item', 'v2', 2, self.file.name, 'storage2', '2025-01-02T03:04:05Z')
        self.team.download.return_value = b'cloud'
        self.panel.owner.documents.document_at_path.return_value = object() if document_open else None
        self.connect()
        self.dialog.files.setCurrentRow(0)
        self.assertTrue(self.dialog.sync.isEnabled())

    def choose_conflict(self, choice, *, change=None, document_open=False):
        # Use the actual modal event loop, radio buttons, and default button.
        # Never leave a failed assertion stuck in a nested Qt event loop.
        errors = []
        previews = []

        def run(dialog):
            def choose():
                try:
                    previews.append(dialog.preview.toPlainText())
                    self.assertTrue(dialog.preview.isReadOnly())
                    self.assertIsNone(dialog.resolution())
                    self.assertFalse(dialog.apply_button.isEnabled())
                    default = next(button for button in dialog.findChildren(W.QPushButton) if button.isDefault())
                    self.assertEqual(default.text(), 'Отмена')
                    self.assertEqual(dialog.choices['pull'].isEnabled(), not document_open)
                    if change:
                        change()
                    if choice:
                        dialog.choices[choice].click()
                        self.assertTrue(dialog.apply_button.isEnabled())
                        self.assertEqual(dialog.resolution(), choice)
                        dialog.apply_button.click()
                    else:
                        default.click()
                except Exception as exc:
                    errors.append(exc)
                finally:
                    if dialog.isVisible():
                        dialog.reject()

            QtCore.QTimer.singleShot(0, choose)
            return W.QDialog.exec(dialog)

        with patch.object(ConflictDialog, 'exec', run):
            self.dialog.sync.click()
            self.wait()
        if errors:
            raise errors[0]
        self.assertEqual(len(previews), 1, self.dialog.message.text())
        for value in ('Team / Project', 'v2', 'v1', '2025-01-02', '5 байт', str(self.file),
                      self.record.checksum, digest(b'local'), digest(b'cloud')):
            self.assertIn(value, previews[0])

    def test_conflict_cancel_or_separate_copy_keeps_both_files_and_link(self):
        self.prepare_conflict(document_open=True)
        self.choose_conflict(None, document_open=True)
        self.team.download.assert_called_once()
        target = self.root / 'comparison.step'
        with patch.object(W.QFileDialog, 'getSaveFileName', return_value=(str(target), '')):
            self.choose_conflict('copy', document_open=True)
        self.assertEqual(self.file.read_bytes(), b'local')
        self.assertEqual(target.read_bytes(), b'cloud')
        self.assertEqual(self.dialog.selected()[1], self.record)
        self.team.publish.assert_not_called()
        self.assertFalse(list(self.root.glob('*.before-sync-*')))

    def test_conflict_pull_shows_backup_even_when_refresh_fails(self):
        self.prepare_conflict()
        self.team.contents.side_effect = FusionError('Autodesk is busy. Wait before trying again.')
        self.choose_conflict('pull')
        backup, = self.root.glob('*.before-sync-*')
        self.assertEqual(backup.read_bytes(), b'local')
        self.assertIn(str(backup), self.dialog.message.text())
        self.assertIn('перегружен', self.dialog.message.text())
        self.assertEqual(self.file.read_bytes(), b'cloud')
        self.assertEqual(self.dialog.selected()[1], replace(self.record, version='v2', checksum=digest(b'cloud')))
        self.team.publish.assert_not_called()

    def test_conflict_push_advances_binding_only_after_verified_readback(self):
        self.prepare_conflict()
        previous = self.team.tip.return_value
        newest = replace(previous, id='v3', number=3, storage='storage3')

        def publish(*args, before_commit):
            before_commit()
            self.team.tip.return_value = newest
            self.team.download.return_value = args[3]
            return newest

        self.team.publish.side_effect = publish
        self.choose_conflict('push')
        self.assertEqual(self.team.publish.call_args.args, ('p', 'folder', self.file.name, b'local', previous))
        backup, = self.root.glob('*.cloud-v2.before-sync-*')
        self.assertEqual(backup.read_bytes(), b'cloud')
        self.assertIn(str(backup), self.dialog.message.text())
        self.assertEqual(self.file.read_bytes(), b'local')
        self.assertEqual(self.dialog.selected()[1], replace(self.record, version='v3', checksum=digest(b'local')))

    def test_lost_http_receipt_keeps_backup_and_reconciles_without_a_second_post(self):
        self.prepare_conflict()
        second, third = tip(2, PREVIOUS), tip(3, OBJECT)
        for revision in (second, third):
            revision['data']['relationships']['item']['data']['id'] = 'item'
            revision['data']['attributes'].update(name=self.file.name, lastModifiedTime='2025-01-02T03:04:05Z')
        ticket = {'status': 'complete', 'url': SIGNED, 'size': 5}
        upload = transfer()
        upload[-1]['size'] = 5
        replies = [second, ticket, b'cloud', second, second, ticket, b'cloud', second,
                   second, *upload, second]
        wire = Mock(side_effect=[*map(response, replies), requests.ConnectionError(SIGNED)])
        self.dialog.team = FusionTeam('session-token', request=wire)
        self.choose_conflict('push')
        self.assertIn('Связь прервана', self.dialog.message.text())
        self.assertNotIn(SIGNED, self.dialog.message.text())
        self.assertEqual(self.dialog.selected()[1], self.record)
        backup, = self.root.glob('*.before-sync-*')
        self.assertEqual(backup.read_bytes(), b'cloud')
        self.assertTrue(wire.call_args.args[1].endswith('/versions'))

        listing = {'data': [{'type': 'items', 'id': 'item', 'attributes': {'displayName': self.file.name,
                   'extension': {'type': 'items:autodesk.core:File'}}}]}
        wire.side_effect = map(response, [third, ticket, b'local', third, ticket, b'local', third, listing])
        with patch.object(W.QMessageBox, 'exec', return_value=W.QMessageBox.Yes):
            self.dialog.sync.click()
            self.wait()
        self.assertEqual(self.dialog.selected()[1], replace(self.record, version='v3', checksum=digest(b'local')))
        posts = [call for call in wire.call_args_list if call.args[1].endswith('/versions')]
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0].kwargs['json']['data']['relationships']['item']['data']['id'], 'item')

    def test_conflict_rechecks_open_document_and_link_after_confirmation(self):
        self.prepare_conflict()
        documents = self.panel.owner.documents
        self.choose_conflict('pull', change=lambda: setattr(documents.document_at_path, 'return_value', object()))
        self.assertIn('закройте документ', self.dialog.message.text())
        self.assertEqual(self.file.read_bytes(), b'local')
        documents.document_at_path.return_value = None
        other = replace(self.record, version='newer')
        self.choose_conflict('push', change=lambda: self.panel.settings.setValue(self.key, other.encode()))
        self.assertIn('Привязка файла изменилась', self.dialog.message.text())
        self.assertEqual(self.dialog.selected()[1], other)
        self.assertFalse(list(self.root.glob('*.before-sync-*')))
        self.team.publish.assert_not_called()

    def test_conflict_rechecks_cloud_after_choice_and_never_rebinds_on_failure(self):
        self.prepare_conflict()
        self.choose_conflict('push', change=lambda: setattr(self.team.download, 'return_value', b'other'))
        self.assertIn('Облачная версия изменилась', self.dialog.message.text())
        self.assertEqual(self.file.read_bytes(), b'local')
        self.assertEqual(self.dialog.selected()[1], self.record)
        self.assertFalse(list(self.root.glob('*.before-sync-*')))
        self.team.publish.assert_not_called()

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
