"""Exercise asynchronous account navigation, review and transfer with a test transport."""
from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import requests
from PySide6 import QtCore, QtWidgets as W

from UI.main.fusion_team_dialog import FusionTeamPanel
from UI.main.shell_language import ShellLanguage
from UI.model import fusion_oauth, fusion_session, fusion_vault
from UI.model.fusion_sync import Binding, binding_key, digest
from UI.model.fusion_team import Entry, FusionError, FusionTeam, Project, Version
from test_fusion_team import OBJECT, PREVIOUS, SIGNED, response, tip, transfer


class TeamDialogTest(TestCase):
    def test_file_commands_use_the_row_menu_and_empty_folder_menu(self):
        self.team.contents.return_value = (self.entry, Entry('d', 'Housing', 'designs'))
        self.connect()
        page = self.dialog
        self.app.processEvents()
        buttons = {b.text() for b in page.browser.findChildren(W.QPushButton)}
        self.assertNotIn(page.tr_text('Open'), buttons)
        for action in (page.upload, page.archive, page.open_action):
            self.assertNotIn(action.text(), buttons)
            self.assertIn(action, page.file_menu.actions())
        with patch.object(page.file_menu, 'popup') as menu:
            page.files.setCurrentRow(0)
            row = page.files.item(1)
            page.files.customContextMenuRequested.emit(page.files.visualItemRect(row).center())
            self.assertIs(page.files.currentItem(), row)
            self.assertTrue(page.archive.isVisible())
            self.assertTrue(page.open_action.isVisible())
            with patch('UI.main.fusion_document_actions.open_cloud') as opened:
                page.open_action.trigger()
                opened.assert_called_once_with(page, row.data(QtCore.Qt.UserRole))
            page.search.setText('missing')
            page.empty.customContextMenuRequested.emit(QtCore.QPoint(3, 5))
            self.assertFalse(page.archive.isVisible())
            self.assertFalse(page.open_action.isVisible())
            self.assertTrue(page.upload.isEnabled())
            self.assertEqual(menu.call_count, 2)

    def test_export_asks_before_changing_the_extension_of_an_unwrapped_design(self):
        from io import BytesIO
        from zipfile import ZipFile
        data = BytesIO()
        with ZipFile(data, 'w') as archive:
            archive.writestr('Manifest.dat', b'fixture')
        self.team.contents.return_value = (Entry('design', 'Part', 'designs'),)
        self.team.archive_formats.return_value = ('v2', ('f3z',))
        self.team.archive.return_value = ('f3d', data.getvalue())
        self.connect()
        self.dialog.files.setCurrentRow(0)
        requested = self.root / 'Part.f3z'
        actual = self.root / 'Part.f3d'
        with patch('UI.main.fusion_team_dialog.select_destination', side_effect=[requested, actual]) as select:
            self.dialog.archive.trigger()
            self.wait()
        self.assertEqual(select.call_count, 2)
        self.assertFalse(requested.exists())
        self.assertEqual(actual.read_bytes(), data.getvalue())

    def test_design_export_only_offers_server_formats_and_preserves_returned_bytes(self):
        from io import BytesIO
        from zipfile import ZipFile
        buffer = BytesIO()
        with ZipFile(buffer, 'w') as archive:
            archive.writestr('transport-fixture', b'bytes')
        target = self.root / 'archive.f3z'
        self.team.contents.return_value = (Entry('design', 'Assembly', 'designs'),)
        self.team.archive_formats.return_value = ('v2', ('f3z',))
        self.team.archive.return_value = ('f3z', buffer.getvalue())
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
            self.dialog.archive.trigger()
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
            self.dialog.archive.trigger()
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
        self.panel.resize(256, 800)
        self.panel.show()
        self.addCleanup(self.panel.close)
        self.enterContext(patch.dict(os.environ, FLUENTCAD_APS_CLIENT_ID='public-app-id'))
        self.saved = {}
        self.load = self.enterContext(patch.object(fusion_vault, 'load', side_effect=self.saved.get))
        self.save = self.enterContext(patch.object(fusion_vault, 'save', side_effect=self.saved.__setitem__))
        self.clear = self.enterContext(patch.object(fusion_vault, 'clear', side_effect=self.saved.pop))
        self.open_dialog()
        self.team = Mock()
        self.team.hubs.return_value = (Entry('h', 'Team', 'hubs'),)
        self.team.projects.return_value = (Entry('p', 'Project', 'projects'),)
        self.team.project.return_value = Project('p', 'Project', 'folder', 'https://myhub.autodesk360.com/p')
        self.entry = Entry('item', self.file.name, 'items')
        self.team.contents.return_value = (Entry('sub', 'Folder', 'folders'),)
        self.team.download.return_value = self.file.read_bytes()
        self.team.publish.return_value = Version('item', 'v1', 1, self.file.name, 'storage')
        self.team.tip.return_value = self.team.publish.return_value

    def open_dialog(self):
        self.dialog = FusionTeamPanel(self.panel)
        self.addCleanup(self.dialog.close)
        self.dialog.resize(self.panel.size())
        self.dialog.show()
        self.wait()

    def wait(self):
        deadline = monotonic() + 8
        while self.dialog.job and monotonic() < deadline:
            sleep(.01)
            self.app.processEvents()
        self.assertIsNone(self.dialog.job)

    def connect(self):
        tokens = fusion_oauth.Tokens('private-token', 'private-refresh', 3600)
        with patch.object(fusion_oauth, 'login_tokens', return_value=tokens), \
                patch('UI.main.fusion_team_dialog.FusionTeam', return_value=self.team):
            self.dialog.login.click()
            self.wait()
        self.assertEqual(self.dialog.location.text(), 'Project')
        self.assertEqual(self.dialog.files.count(), len(self.team.contents.return_value))

    def test_new_profile_can_sign_in_with_the_bundled_registration(self):
        self.dialog.close()
        with patch.dict(os.environ, FLUENTCAD_APS_CLIENT_ID=''):
            self.open_dialog()
            self.assertTrue(self.dialog.login.isEnabled())
            self.connect()
            self.assertEqual(self.saved, {fusion_session.APS_CLIENT_ID: 'private-refresh'})
            self.assertFalse(self.panel.settings.allKeys())

    def test_filter_hides_actions_for_filtered_files_and_resets_on_navigation(self):
        self.team.contents.return_value = (self.entry, Entry('d', 'Housing', 'designs'),
                                           Entry('sub', 'Parts', 'folders'))
        self.connect()
        page = self.dialog
        page.files.setCurrentRow(0)
        self.assertTrue(page.download.isVisible())
        page.search.setText('HOUS')
        self.assertEqual(page.count.text(), '1')
        self.assertIsNone(page.files.currentItem())
        self.assertFalse(page.download.isVisible())
        page.files.setCurrentRow(1)
        self.assertTrue(page.archive.isVisible())
        page.search.setText('absent')
        self.assertFalse(page.archive.isVisible())
        self.assertTrue(page.empty.isVisible())
        self.assertFalse(page.files.isVisible())
        self.team.contents.assert_called_once()
        page.search.setText('parts')
        self.team.contents.return_value = ()
        page.enter(page.files.item(2))
        self.wait()
        self.assertEqual(page.search.text(), '')
        self.assertEqual(page.location.text(), 'Project  /  Parts')
        self.assertTrue(page.empty.isVisible())
        self.assertTrue(page.upload.isEnabled())

    def test_hiding_the_sidebar_discards_pending_upload_approval(self):
        self.connect()
        self.dialog.prepare(self.file)
        self.wait()
        review = self.dialog.review
        self.assertTrue(review.isVisible())
        self.dialog.hide()
        self.dialog.show()
        self.assertIsNone(self.dialog.review)
        self.assertTrue(self.dialog.files.isVisible())
        review.accepted.emit()
        self.wait()
        self.team.publish.assert_not_called()

    def test_refresh_can_recover_from_an_empty_account_without_second_login(self):
        self.team.hubs.side_effect = [(), (), (Entry('h', 'Team', 'hubs'),)]
        page = self.dialog
        with patch.object(fusion_oauth, 'login_tokens',
                          return_value=fusion_oauth.Tokens('mock', 'saved', 3600)) as login, \
                patch('UI.main.fusion_team_dialog.FusionTeam', return_value=self.team):
            page.login.click()
            self.wait()
            for _ in range(2):
                self.assertFalse(page.upload.isEnabled())
                self.assertFalse(page.search.isEnabled())
                self.assertIn('Нет доступных', page.message.text())
                page.refresh.click()
                self.wait()
            self.assertEqual(page.location.text(), 'Project')
            self.assertTrue(page.search.isEnabled())
            login.assert_called_once()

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
        self.dialog.logout.click()
        self.wait()
        self.assertIsNone(self.dialog.team)
        self.assertFalse(self.panel.settings.allKeys())
        self.assertFalse(self.saved)

    def test_details_use_selected_project_and_open_only_trusted_resource_links(self):
        project = replace(self.team.project.return_value, hub='h', extension='projects:autodesk.core:Project',
                          scopes=('global', 'team'), project_type='Example')
        self.team.project.return_value = project
        url = 'https://myhub.autodesk360.com/g/items/123'
        self.team.contents.return_value = (replace(self.entry, web=url),)
        self.connect()
        self.dialog.details.click()
        self.assertTrue(self.dialog.info.isVisible())
        self.assertIsNone(self.app.activeModalWidget())
        details = self.dialog.info.toPlainText()
        self.dialog.details.click()
        self.assertFalse(self.dialog.info.isVisible())
        for field in ('ID проекта', 'ID команды', 'folder', project.extension, 'global, team', project.web):
            self.assertIn(field, details)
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
        self.dialog.logout.click()
        self.wait()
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
        self.dialog.sync.click()
        self.wait()
        review = self.dialog.review
        self.assertIsNotNone(review, self.dialog.message.text())
        self.assertFalse(review.isWindow())
        self.assertIsNone(self.app.activeModalWidget())
        self.assertTrue(review.preview.isReadOnly())
        self.assertIsNone(review.resolution())
        self.assertFalse(review.apply_button.isEnabled())
        self.assertTrue(review.cancel_button.isDefault())
        self.assertEqual(review.cancel_button.text(), 'Отмена')
        self.assertEqual(review.choices['pull'].isEnabled(), not document_open)
        for value in ('Team / Project', 'v2', 'v1', '2025-01-02', '5 байт', str(self.file),
                      self.record.checksum, digest(b'local'), digest(b'cloud')):
            self.assertIn(value, review.preview.toPlainText())
        if change:
            change()
        if choice:
            review.choices[choice].click()
            self.assertTrue(review.apply_button.isEnabled())
            self.assertEqual(review.resolution(), choice)
            self.assertEqual(review.guidance.text(), review.choices[choice].accessibleDescription())
            review.apply_button.click()
        else:
            review.cancel_button.click()
        self.wait()
        self.assertIsNone(self.dialog.review)
        self.assertTrue(self.dialog.main.isVisible())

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
        self.dialog.sync.click()
        self.wait()
        self.dialog.review.apply_button.click()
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
        self.dialog.prepare(self.file)
        self.wait()
        self.assertIsNone(self.app.activeModalWidget())
        self.assertIn(str(self.file), self.dialog.review.preview.toPlainText())
        self.dialog.review.cancel_button.click()
        self.team.publish.assert_not_called()
        self.team.contents.side_effect = [(), (self.entry,)]
        self.dialog.prepare(self.file)
        self.wait()
        self.dialog.review.apply_button.click()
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
        self.dialog.close()
        self.load.reset_mock()
        self.panel.project_offline = True
        self.open_dialog()
        self.assertFalse(self.dialog.login.isEnabled())
        with patch.object(fusion_oauth, 'login_tokens') as login:
            self.dialog.login.click()
            self.assertIsNone(self.dialog.job)
            self.load.assert_not_called()
            login.assert_not_called()

    def test_unconfigured_build_has_no_technical_inputs_and_never_opens_browser(self):
        self.dialog.close()
        self.load.reset_mock()
        with patch.dict(os.environ, FLUENTCAD_APS_CLIENT_ID=''), \
                patch('UI.model.fusion_session.APS_CLIENT_ID', ''), \
                patch.object(fusion_oauth, 'login_tokens') as login:
            self.open_dialog()
            self.assertFalse(self.dialog.login.isEnabled())
            self.assertFalse([field for field in self.dialog.findChildren(W.QLineEdit) if field.isVisible()])
            self.assertIn('не настроен', self.dialog.message.text())
            self.dialog.sign_in()
            self.load.assert_not_called()
            login.assert_not_called()

    def test_restart_silently_rotates_and_sign_out_stops_automatic_login(self):
        self.connect()
        self.assertEqual(self.saved, {'public-app-id': 'private-refresh'})
        self.dialog.close()
        self.assertFalse(self.panel.settings.allKeys())
        tokens = fusion_oauth.Tokens('new-access', 'rotated', 3600)
        with patch.object(fusion_oauth, 'refresh', return_value=tokens) as renew, \
                patch.object(fusion_oauth, 'login_tokens') as interactive, \
                patch('UI.main.fusion_team_dialog.FusionTeam', return_value=self.team) as team:
            self.open_dialog()
            self.assertEqual(renew.call_args.args[:2], ('public-app-id', 'private-refresh'))
            self.assertEqual(self.saved, {'public-app-id': 'rotated'})
            self.assertEqual(team.call_args.args[0](), 'new-access')
            self.assertEqual(self.dialog.location.text(), 'Project')
            self.assertTrue(self.dialog.logout.isVisible())
            self.dialog.logout.click()
            self.wait()
            self.dialog.close()
            self.open_dialog()
            self.assertFalse(self.saved)
            self.assertTrue(self.dialog.login.isEnabled())
            self.assertFalse(self.dialog.browser.isVisible())
            renew.assert_called_once()
            interactive.assert_not_called()

    def test_transient_restore_failure_can_retry_and_revocation_returns_to_sign_in(self):
        self.dialog.close()
        self.saved['public-app-id'] = 'old'
        with patch.object(fusion_oauth, 'refresh', side_effect=[
                fusion_oauth.OAuthError('Connecting to Fusion Team…'), fusion_oauth.InvalidGrant()]), \
                patch.object(fusion_oauth, 'login_tokens') as login:
            self.open_dialog()
            self.assertTrue(self.saved)
            self.assertTrue(self.dialog.logout.isVisible())
            self.assertEqual(self.dialog.login.text(), 'Повторить подключение')
            self.assertIn('Проверьте подключение', self.dialog.message.text())
            self.dialog.login.click()
            self.wait()
            self.assertFalse(self.saved)
            self.assertIn('Войдите снова', self.dialog.message.text())
            self.assertEqual(self.dialog.login.text(), 'Войти через Autodesk')
            login.assert_not_called()

    def test_revocation_during_browsing_clears_cloud_view_and_saved_session(self):
        self.connect()
        self.dialog.team = FusionTeam(self.dialog.session.access_token, request=Mock(return_value=response(401)))
        with patch.object(fusion_oauth, 'refresh', side_effect=fusion_oauth.InvalidGrant()):
            self.dialog.refresh.click()
            self.wait()
        self.assertIsNone(self.dialog.team)
        self.assertFalse(self.dialog.browser.isVisible())
        self.assertEqual(self.dialog.files.count(), 0)
        self.assertFalse(self.dialog.location.text())
        self.assertFalse(self.saved)
        self.assertIn('Войдите снова', self.dialog.message.text())

    def test_retry_after_hub_listing_failure_uses_already_authorized_session(self):
        self.team.hubs.side_effect = [FusionError('Autodesk is busy. Wait before trying again.'),
                                      (Entry('h', 'Team', 'hubs'),)]
        tokens = fusion_oauth.Tokens('private-token', 'private-refresh', 3600)
        with patch.object(fusion_oauth, 'login_tokens', return_value=tokens) as login, \
                patch('UI.main.fusion_team_dialog.FusionTeam', return_value=self.team):
            self.dialog.login.click()
            self.wait()
            self.assertTrue(self.saved)
            self.assertEqual(self.dialog.login.text(), 'Повторить подключение')
            self.dialog.login.click()
            self.wait()
            self.assertEqual(self.dialog.location.text(), 'Project')
            login.assert_called_once()

    def test_browser_launch_failure_cancels_wait_and_leaves_retry_available(self):
        def launch(client, browser, cancelled):
            browser('https://developer.api.autodesk.com/authentication/v2/authorize')
            deadline = monotonic() + 2
            while not cancelled() and monotonic() < deadline:
                sleep(.01)
            raise fusion_oauth.OAuthError('Autodesk sign-in was cancelled.')

        with patch('UI.main.fusion_team_dialog.QtGui.QDesktopServices.openUrl', return_value=False) as browser, \
                patch.object(fusion_oauth, 'login_tokens', side_effect=launch):
            self.dialog.login.click()
            self.wait()
            browser.assert_called_once()
            self.assertTrue(self.dialog.isVisible())
            self.assertTrue(self.dialog.login.isEnabled())
            self.assertIn('Не удалось открыть браузер', self.dialog.message.text())
            self.save.assert_not_called()

    def test_cancel_or_leave_during_sign_in_ignores_a_late_browser_redirect(self):
        def late_redirect(client, browser, cancelled):
            deadline = monotonic() + 2
            while not cancelled() and monotonic() < deadline:
                sleep(.01)
            browser('https://developer.api.autodesk.com/authentication/v2/authorize')
            return fusion_oauth.Tokens('late', 'discard', 3600)

        with patch.object(fusion_oauth, 'login_tokens', side_effect=late_redirect), \
                patch('UI.main.fusion_team_dialog.QtGui.QDesktopServices.openUrl') as browser, \
                patch('UI.main.fusion_team_dialog.FusionTeam') as team:
            for cancel in (self.dialog.cancel_button.click, self.dialog.hide):
                self.dialog.login.click()
                self.assertTrue(self.dialog.cancel_button.isVisible())
                cancel()
                self.wait()
                self.dialog.show()
                self.assertTrue(self.dialog.login.isEnabled())
                self.assertFalse(self.dialog.cancel_button.isVisible())
            browser.assert_not_called()
            team.assert_not_called()
            self.save.assert_not_called()
