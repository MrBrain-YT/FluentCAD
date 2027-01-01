"""The version chip, pinned downloads and the safe boundary between copies and heads."""
from dataclasses import replace
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.project_drag_preview import render_project_thumb
from UI.main.project_panel_ui import MODIFIED_ROLE, VERSION_ROLE
from UI.model.fusion_team import Entry, FusionError, Revision
from UI.model.local_project_save import review_local_save, write_local_project
from UI.model.local_versions import current_number
from UI.model.snapshot import save_snapshot
from test_fusion_documents import block


class HistoryTests(TestCase):
    def setUp(self):
        from test_fusion_documents import CloudDocumentTest
        self.f = CloudDocumentTest()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.page = self.f.page
        self.panel = self.page.panel
        self.docs = self.f.docs
        self.team = self.f.team
        self.owner = self.f.owner
        self.owner.window.resize(1180, 900)
        self.page.previews.client = Mock()
        self.f.app.processEvents()

    def until(self, condition):
        until = monotonic() + 10
        while monotonic() < until:
            self.f.app.processEvents()
            if condition():
                return
            sleep(.01)
        self.fail('Project history did not settle')

    def history(self, files, wait=True):
        row = files.item(0)
        rect = files.itemDelegate().badge(files.visualItemRect(row), files.fontMetrics(), row.data(VERSION_ROLE))
        QtTest.QTest.mouseClick(files.viewport(), QtCore.Qt.LeftButton, pos=rect.center())
        view = self.panel.history
        self.assertTrue(view.isVisible())
        self.assertTrue(self.panel.scroll.isHidden())
        self.assertIsNone(self.f.app.activeModalWidget())
        if wait:
            self.until(lambda: view.cancel is None)
        return view

    def local(self):
        panel = self.panel
        panel.workspace.setCurrentIndex(panel.workspace.findData('local'))
        path = self.f.root / 'Plate.fcad'
        for width in (3, 10):
            graph = block(width)
            write_local_project(review_local_save(path), lambda stage: save_snapshot(
                stage, graph.latest_solid, [], [], feature_graph=graph))
        self.docs.remember(str(path))
        self.f.app.processEvents()
        return path

    def test_local_previous_preview_and_open_are_independent_of_the_original(self):
        path = self.local()
        contents = path.read_bytes()
        files = self.panel.projects
        row = files.item(0)
        self.assertEqual(row.data(VERSION_ROLE), 2)
        self.assertTrue(row.data(MODIFIED_ROLE))
        view = self.history(files)
        self.assertEqual(view.rows.count(), 2)
        self.until(lambda: not view.preview.image.isNull())
        image = view.preview.image
        view.rows.setCurrentRow(1)
        self.until(lambda: not view.preview.image.isNull())
        self.assertNotEqual(view.preview.image, image)
        self.assertIn('V1', view.rows.item(1).text())
        view.open_button.click()
        self.until(view.isHidden)
        copy = self.docs.current
        self.assertIsNone(copy.path)
        self.assertIsNone(copy.fusion)
        self.assertTrue(copy.dirty)
        self.assertEqual(copy.title, 'Plate · V1')
        self.assertAlmostEqual(self.owner.action_manager.current_part.volume, 144)
        target = self.f.root / 'Recovered.fcad'
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(target), '')):
            self.assertTrue(self.docs.save())
        self.assertEqual(current_number(target), 1)
        self.assertEqual(current_number(path), 2)
        self.assertEqual(path.read_bytes(), contents)
        self.team.publish.assert_not_called()

    def test_current_local_open_then_save_updates_card_and_reopens_correct_history(self):
        path = self.local()
        files = self.panel.projects
        self.panel.search.setText('Pla')
        files.setFocus()
        QtTest.QTest.keyClick(files, QtCore.Qt.Key_Return, QtCore.Qt.AltModifier)
        view = self.panel.history
        self.until(lambda: view.cancel is None)
        view.open_button.click()
        self.assertEqual(self.docs.current.path, str(path))
        self.f.install(block(8))
        self.assertTrue(self.docs.save())
        self.assertEqual(files.item(0).data(VERSION_ROLE), 3)
        view = self.history(files)
        self.assertEqual(view.rows.count(), 3)
        view.back()
        self.assertEqual(self.panel.search.text(), 'Pla')
        self.assertTrue(files.isVisible())

    def cloud_revisions(self):
        old = Revision(2, '2026-07-14T05:30:00Z', 'pin', 'file', 'test.fcad', 'Alex', 'old', 'items')
        latest = replace(old, id='head', number=3, thumbnail='head_pic')
        self.team.versions.return_value = (latest, old)
        self.team.revision_data.return_value = ('.fcad', self.f.payload)
        return old

    def test_cloud_history_reads_only_requested_version_and_never_binds_copy(self):
        old = self.cloud_revisions()
        self.page.previews.client.thumbnail.return_value = (Path(__file__).resolve().parents[1]
            / 'example' / 'Lessons' / '01-Solid.png').read_bytes()
        view = self.history(self.page.files)
        self.assertEqual(self.page.files.item(0).data(VERSION_ROLE), 3)
        self.assertIn('Alex', view.rows.item(1).text())
        self.assertEqual(view.rows.count(), 2)
        view.rows.setCurrentRow(1)
        self.until(lambda: not view.preview.image.isNull())
        self.page.previews.client.thumbnail.assert_called_with('old')
        self.team.revision_data.assert_not_called()
        view.open_button.click()
        self.f.wait()
        self.assertTrue(view.isHidden())
        self.assertEqual(self.team.revision_data.call_args.args[:2], ('p', old))
        self.team.tip.assert_not_called()
        self.team.publish.assert_not_called()
        self.assertIsNone(self.docs.current.fusion)
        self.assertTrue(self.docs.current.dirty)
        self.assertAlmostEqual(self.owner.action_manager.current_part.volume, 192)

    def test_old_fusion_version_keeps_its_own_verified_design_history(self):
        from io import BytesIO
        from test_fusion_source_history import binary_archive, _model, _NAMES
        from UI.model import fusion_documents
        self.cloud_revisions()
        self.team.revision_data.return_value = ('.f3d', binary_archive(*_model()))
        snapshot = fusion_documents.fcad_snapshot(BytesIO(self.f.payload))
        view = self.history(self.page.files)
        view.rows.setCurrentRow(1)
        with patch.object(fusion_documents, '_read_graph', side_effect=ValueError('unsupported CADIR')), \
                patch.object(fusion_documents, '_geometry', return_value=snapshot):
            view.open_button.click()
            self.f.wait()
        self.assertIsNone(self.docs.current.fusion)
        self.assertEqual([step.name for step in self.docs.current.fusion_history[0].steps], _NAMES)
        self.assertFalse(self.owner.fusion_history_button.isHidden())
        self.team.publish.assert_not_called()

    def test_failed_or_abandoned_cloud_read_cannot_replace_the_active_document(self):
        active = self.docs.current
        self.team.versions.side_effect = FusionError('Not available')
        view = self.history(self.page.files)
        self.assertIn('Not available', view.message.text())
        self.assertFalse(view.open_button.isEnabled())
        self.team.versions.side_effect = None
        self.cloud_revisions()
        view.reload.click()
        self.f.wait()
        view.rows.setCurrentRow(1)
        release = Event()
        self.team.revision_data.side_effect = lambda *_: (release.wait(5), ('.fcad', self.f.payload))[1]
        view.open_button.click()
        view.back()
        release.set()
        self.f.wait()
        self.assertIs(self.docs.current, active)
        self.assertTrue(self.page.files.isVisible())

    def test_missing_preview_only_downloads_on_request_and_caches_the_selected_version(self):
        old = replace(self.cloud_revisions(), thumbnail='')
        self.team.versions.return_value = (self.team.versions.return_value[0], old)
        view = self.history(self.page.files)
        view.rows.setCurrentRow(1)
        self.assertTrue(view.fetch.isVisible())
        self.team.revision_data.assert_not_called()
        view.fetch.click()
        self.f.wait()
        self.assertEqual(self.team.revision_data.call_args.args[:2], ('p', old))
        self.assertFalse(view.preview.image.isNull())
        view.rows.setCurrentRow(0)
        view.rows.setCurrentRow(1)
        self.assertFalse(view.preview.image.isNull())
        self.team.revision_data.assert_called_once()
        self.assertIsNone(self.docs.current.fusion)

    def test_active_history_follows_a_local_save(self):
        path = self.local()
        self.assertTrue(self.docs.open_file(path=str(path)))
        view = self.history(self.panel.projects)
        self.f.install(block(8))
        self.assertTrue(self.docs.save())
        self.until(lambda: view.rows.count() == 3)
        self.assertIn('V3', view.rows.item(0).text())
        self.assertEqual(view.rows.currentRow(), 0)

    def test_cloud_cards_request_only_visible_thumbnails_and_no_file_data(self):
        preview = self.page.previews.client.thumbnail
        preview.return_value = (Path(__file__).resolve().parents[1]
            / 'example' / 'Lessons' / '01-Solid.png').read_bytes()
        self.team.contents.return_value = tuple(Entry(str(i), f'Part {i}', 'designs', number=3,
            thumbnail=f'key-{i}') for i in range(50))
        self.page.reload_folder()
        self.f.wait()
        self.until(lambda: not self.page.files.item(0).icon().isNull())
        self.assertNotIn('key-49', [call.args[0] for call in preview.call_args_list])
        self.page.files.scrollToBottom()
        self.until(lambda: not self.page.files.item(49).icon().isNull())
        self.team.revision_data.assert_not_called()
        self.team.download.assert_not_called()
        self.team.archive.assert_not_called()

    def test_cloud_ctrl_s_updates_the_visible_revision_number(self):
        self.f.open_file()
        self.f.install(block(9))
        self.assertTrue(self.docs.save())
        self.f.wait()
        self.assertEqual(self.page.files.item(0).data(VERSION_ROLE), 2)
        self.assertEqual(self.page.files.item(0).data(QtCore.Qt.UserRole).number, 2)

    def test_reload_retries_failed_preview_and_new_version_drops_old_image(self):
        image = (Path(__file__).resolve().parents[1] / 'example' / 'Lessons' / '01-Solid.png').read_bytes()
        self.page.previews.client.thumbnail.side_effect = [FusionError('Unavailable'), image]
        self.team.contents.return_value = (Entry('file', 'test.fcad', 'items', number=1, thumbnail='key'),)
        self.page.reload_folder()
        self.f.wait()
        self.until(lambda: 'key' in self.page.previews.cache)
        self.assertTrue(self.page.files.item(0).icon().isNull())
        self.page.reload_folder()
        self.f.wait()
        self.until(lambda: not self.page.files.item(0).icon().isNull())
        self.page.update_card('file', replace(self.f.version, number=2))
        self.assertTrue(self.page.files.item(0).icon().isNull())


class SavedGeometryTests(TestCase):
    def test_surface_project_without_solid_has_a_preview(self):
        path = Path(__file__).resolve().parents[1] / 'example' / 'Lessons' / '02-Surface.fcad'
        self.assertFalse(render_project_thumb(path).isNull())
