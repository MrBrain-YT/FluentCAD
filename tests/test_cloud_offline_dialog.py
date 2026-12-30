"""Russian Projects checkout status and approval before local staging."""
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace
from unittest import TestCase
from uuid import uuid4

from PySide6 import QtWidgets

from UI.main.cloud_offline_dialog import CloudOfflineDialog
from UI.main.project_data_panel import ProjectDataPanel
from UI.main.shell_language import ShellLanguage
from UI.model.cloud_offline_checkout import CloudOfflineCheckouts
from UI.model.offline_sync_queue import SyncConflict, _QUEUE_NAME
import test_cloud_offline_checkout as fixtures


class CloudOfflineDialogTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        fixture = fixtures.CloudOfflineCheckoutTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.fixture = fixture
        self.model = CloudOfflineCheckouts(fixture.workspace)
        self.parent = QtWidgets.QWidget()
        self.addCleanup(self.parent.deleteLater)
        self.lang = ShellLanguage(SimpleNamespace(window=self.parent))
        self.lang.locale = 'Russian'
        self.current = True

    def dialog(self, path, transport_for=None):
        return CloudOfflineDialog(self.parent, self.model, path, current=lambda: self.current,
                                  tr_text=self.lang.text, transport_for=transport_for)

    def await_qt(self, condition):
        until = monotonic() + 8
        while not condition() and monotonic() < until:
            # PySide's qWait can hold the GIL while the worker and the
            # loopback server both need it between I/O calls.
            sleep(.01)
            self.app.processEvents()
        self.assertTrue(condition())

    def test_project_menu_registers_only_bound_offline_files(self):
        path = self.fixture.checkout().local
        ordinary = self.fixture.local / 'Без привязки.fcad'
        ordinary.write_bytes(path.read_bytes())
        fake = SimpleNamespace(offline_path=str(path.parent), shared_path='', project_offline=False,
                               projects=self.parent, showing_offline_folder=lambda: True,
                               open_listed_project=lambda *_: None, show_cloud_offline_revision=lambda *_: None,
                               owner=SimpleNamespace(shell_language=self.lang, documents=SimpleNamespace(
                                   current=SimpleNamespace(path=path, dirty=False))))
        fake._cloud_offline_model = lambda local: ProjectDataPanel._cloud_offline_model(fake, local)
        menu = ProjectDataPanel.menu_for(fake, str(path))
        names = [action.text() for action in menu.actions()]
        self.assertIn('Автономная облачная версия…', names)
        self.assertNotIn('Автономная облачная версия…',
                         [action.text() for action in ProjectDataPanel.menu_for(fake, str(ordinary)).actions()])
        fake.owner.documents.current.dirty = True
        dirty_menu = ProjectDataPanel.menu_for(fake, str(path))
        action = next(a for a in dirty_menu.actions() if a.text() == 'Автономная облачная версия…')
        self.assertFalse(action.isEnabled())

    def test_review_alone_never_queues_then_explicit_button_seals_only_locally(self):
        path = self.fixture.checkout().local
        edited = self.fixture.save(path, 'Моя правка')
        dialog = self.dialog(path)
        self.assertIn('Подразделение', dialog.summary.text())
        self.assertFalse(dialog.prepare_button.isEnabled())
        dialog.review_button.click()
        self.assertIn('изменено 1', dialog.review_text.text())
        self.assertTrue(dialog.prepare_button.isEnabled())
        self.assertEqual(self.model.status(path).state, 'idle')
        self.assertEqual(self.fixture.service.history(), (self.fixture.base,))
        dialog.prepare_button.click()
        status = self.model.status(path)
        self.assertEqual(status.state, 'ready')
        self.assertIn('Ничего не отправлено', dialog.status.text())
        self.assertEqual(self.model.queue.retained_bytes(status.job.operation), edited)
        self.assertFalse(status.job.attempted)
        self.assertEqual(self.fixture.service.history(), (self.fixture.base,))

    def test_new_save_or_changed_selection_invalidates_local_approval(self):
        path = self.fixture.checkout().local
        self.fixture.save(path, 'Первая редакция')
        dialog = self.dialog(path)
        dialog.review_button.click()
        self.fixture.save(path, 'Другая редакция')
        dialog.prepare_button.click()
        self.assertIsNone(self.model.status(path).job)
        dialog.review_button.click()
        self.current = False
        dialog.prepare_button.click()
        self.assertFalse(dialog.prepare_button.isEnabled())
        self.assertIsNone(self.model.status(path).job)

    def test_reopened_conflict_status_reports_exact_peer_without_resending(self):
        path = self.fixture.checkout().local
        self.fixture.save(path, 'Моя правка')
        job = self.model.prepare_upload(self.model.review(path))
        payload = self.fixture.save(self.fixture.root / 'Версия коллеги.fcad', 'Коллега')
        peer = self.fixture.service.commit(self.fixture.base, uuid4().hex, payload, fixtures.digest(payload))
        with self.assertRaises(SyncConflict):
            self.model.queue.push(job.operation, self.fixture.service)
        dialog = self.dialog(path)
        self.assertIn(peer.revision.version, dialog.status.text())
        self.assertIn('сохранена в очереди', dialog.status.text())
        self.assertFalse(dialog.review_button.isEnabled())
        self.assertEqual(self.model.status(path).job.operation, job.operation)
        self.assertEqual(self.fixture.service.head().revision, peer.revision)

    def test_status_for_unbound_file_does_not_create_queue_database(self):
        path = Path(self.fixture.local, 'Обычный.fcad')
        path.write_bytes(self.fixture.original_data)
        database = self.fixture.local / _QUEUE_NAME
        self.assertFalse(database.exists())
        self.assertIsNone(self.model.status(path))
        self.assertFalse(database.exists())

    def test_status_after_receipt_waits_for_baseline_update(self):
        checkout = self.fixture.checkout()
        self.fixture.save(checkout.local, 'Моя правка')
        job = self.model.prepare_upload(self.model.review(checkout.local))
        receipt = self.model.queue.push(job.operation, self.fixture.service)
        dialog = self.dialog(checkout.local)
        self.assertIn('Отправка подтверждена', dialog.status.text())
        self.assertFalse(dialog.review_button.isEnabled())
        self.model.acknowledge(checkout, receipt, self.fixture.service.read_version(receipt.revision.version))
        dialog.refresh()
        self.assertIn('Подтверждённая версия сохранена', dialog.status.text())
        self.assertTrue(dialog.review_button.isEnabled())

    def test_worker_late_receipt_records_only_A_after_close_and_save_as_switch(self):
        checkout = self.fixture.checkout('A.fcad')
        sent_bytes = self.fixture.save(checkout.local, 'Первая редакция')
        job = self.model.prepare_upload(self.model.review(checkout.local))
        history = self.fixture.service
        reached, release = Event(), Event()
        self.addCleanup(release.set)

        class DelayedReply:
            document = checkout.baseline.document

            def commit(self, *args):
                receipt = history.commit(*args)
                reached.set()
                if not release.wait(5):
                    raise TimeoutError('reply release did not arrive')
                return receipt

            def read_version(self, version):
                return history.read_version(version)

        transport = DelayedReply()
        dialog = self.dialog(checkout.local, lambda _: transport)
        dialog.open()
        self.assertTrue(dialog.send_button.isEnabled())
        self.assertIsNone(self.model.queue.job(job.operation).saved)
        dialog.send_button.click()
        self.await_qt(reached.is_set)
        self.assertFalse(dialog.send_button.isEnabled())
        self.assertIsNone(self.model.queue.job(job.operation).saved)
        next_bytes = self.fixture.save(checkout.local, 'Новые изменения в A')
        copied = self.fixture.local / 'B Save As.fcad'
        copied.write_bytes(next_bytes)
        self.current = False
        dialog.reject()
        prior_status = dialog.status.text()
        release.set()
        self.await_qt(lambda: dialog.worker is None)
        self.assertEqual(dialog.status.text(), prior_status)
        self.assertIsNotNone(self.model.queue.job(job.operation).saved)
        self.assertEqual(history.head().data, sent_bytes)
        self.assertEqual(checkout.local.read_bytes(), next_bytes)
        self.assertEqual(copied.read_bytes(), next_bytes)
        self.assertIsNone(self.model.status(copied))
        self.current = True
        reopened = self.dialog(checkout.local)
        self.assertIn('не отправлены', reopened.status.text())
        self.assertTrue(reopened.review_button.isEnabled())

    def test_acknowledgement_recovery_is_read_only_and_wrong_transport_never_sends(self):
        checkout = self.fixture.checkout()
        self.fixture.save(checkout.local, 'Локальная версия')
        job = self.model.prepare_upload(self.model.review(checkout.local))
        wrong = self.dialog(checkout.local, lambda _: object())
        wrong.send_button.click()
        self.assertIn('не настроен', wrong.review_text.text())
        self.assertFalse(self.model.queue.job(job.operation).attempted)
        service = self.fixture.service
        receipt = self.model.queue.push(job.operation, service)
        self.assertEqual(self.model.status(checkout.local).state, 'acknowledge')
        calls = []

        class ReadOnly:
            document = checkout.baseline.document

            def commit(self, *args):
                calls.append('commit')
                raise AssertionError('Receipt-only recovery must not send.')

            def read_version(self, version):
                calls.append(version)
                return service.read_version(version)

        dialog = self.dialog(checkout.local, lambda _: ReadOnly())
        self.assertEqual(dialog.send_button.text(), 'Записать подтверждённую версию')
        dialog.send_button.click()
        self.await_qt(lambda: dialog.worker is None)
        self.assertEqual(calls, [receipt.revision.version])
        self.assertEqual(self.model.checkout(checkout.local).baseline, receipt.revision)
        self.assertEqual(service.history(), (self.fixture.base, receipt.revision))
