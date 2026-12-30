"""Russian Projects opt-in controls for one sealed retry scope."""
from threading import Event, get_ident
from unittest import TestCase

from PySide6 import QtTest

from UI.main.cloud_offline_dialog import CloudOfflineDialog
import test_cloud_offline_dialog as panels
import test_cloud_reconnect_delivery as model_tests


class CloudReconnectDialogTest(TestCase):
    setUpClass = classmethod(panels.CloudOfflineDialogTest.setUpClass.__func__)
    setUp = panels.CloudOfflineDialogTest.setUp
    await_qt = panels.CloudOfflineDialogTest.await_qt

    def prepare(self):
        checkout = self.fixture.checkout()
        data = self.fixture.save(checkout.local, 'Проверенная облачная редакция')
        job = self.model.prepare_upload(self.model.review(checkout.local))
        transport = model_tests.ControlledTransport(self.fixture.service)
        self.bound = transport
        self.selection_thread = get_ident()

        def configured(document):
            self.assertEqual(get_ident(), self.selection_thread)
            self.assertEqual(document, checkout.baseline.document)
            return self.bound

        dialog = CloudOfflineDialog(self.parent, self.model, checkout.local,
                                    current=lambda: self.current, tr_text=self.lang.text,
                                    transport_for=configured, reconnect_transport_for=configured)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.reject)
        dialog.open()
        return checkout, data, job, transport, dialog

    def test_explicit_opt_in_retries_same_saved_operation_after_transport_returns(self):
        checkout, data, job, transport, dialog = self.prepare()
        self.assertIn('Отправить эту версию', dialog.reconnect_button.text())
        self.assertFalse(dialog.reconnect_timer.isActive())
        QtTest.QTest.qWait(170)
        self.assertEqual(transport.writes, [])
        self.assertTrue(dialog.send_button.isEnabled())
        threads = []

        def lost_reply():
            threads.append(get_ident())
            if len(threads) == 1:
                raise TimeoutError('no reply')

        transport.after_commit = lost_reply
        dialog.reconnect_button.click()
        self.assertFalse(dialog.send_button.isEnabled())
        self.assertIn('только для этой версии', dialog.review_text.text())
        self.await_qt(lambda: 'той же версии' in dialog.review_text.text())
        self.assertEqual(len(transport.writes), 1)
        later = self.fixture.save(checkout.local, 'Новейшая ещё не проверенная правка')
        self.await_qt(lambda: dialog.reconnect_delivery is None)
        self.assertTrue(all(thread != self.selection_thread for thread in threads))
        self.assertEqual(len(threads), 2)
        self.assertEqual(transport.writes, [(job.baseline, job.operation, data, job.digest)] * 2)
        self.assertEqual(len(self.fixture.service.history()), 2)
        self.assertEqual(transport.reads, [self.fixture.service.head().revision.version])
        self.assertEqual(checkout.local.read_bytes(), later)
        self.assertIn('не отправлены', dialog.status.text())
        self.assertFalse(dialog.reconnect_timer.isActive())
        self.assertFalse(dialog.stop_reconnect_button.isVisible())

    def test_stop_after_timeout_leaves_queued_revision_without_further_attempts(self):
        checkout, data, job, transport, dialog = self.prepare()

        def unavailable():
            raise ConnectionError('offline')

        transport.before_commit = unavailable
        dialog.reconnect_button.click()
        self.await_qt(lambda: 'той же версии' in dialog.review_text.text())
        dialog.stop_reconnect_button.click()
        self.assertFalse(dialog.reconnect_timer.isActive())
        self.assertIn('остановлены', dialog.review_text.text())
        self.assertTrue(dialog.send_button.isEnabled())
        transport.before_commit = None
        QtTest.QTest.qWait(1200)
        self.assertEqual(len(transport.writes), 1)
        self.assertEqual(self.model.queue.retained_bytes(job.operation), data)
        self.assertEqual(self.model.status(checkout.local).state, 'uncertain')

    def test_changed_service_between_attempts_never_uses_old_or_new_transport(self):
        checkout, _, _, transport, dialog = self.prepare()

        def unavailable():
            raise ConnectionError('offline')

        transport.before_commit = unavailable
        dialog.reconnect_button.click()
        self.await_qt(lambda: 'той же версии' in dialog.review_text.text())
        replacement = model_tests.ControlledTransport(self.fixture.service)
        self.bound = replacement
        self.await_qt(lambda: dialog.reconnect_delivery is None)
        self.assertFalse(dialog.reconnect_timer.isActive())
        self.assertIn('настроенный сервис изменились', dialog.review_text.text())
        self.assertEqual(len(transport.writes), 1)
        self.assertEqual(replacement.writes, [])
        self.assertEqual(self.model.status(checkout.local).state, 'uncertain')

    def test_close_during_confirmed_write_prevents_followup_read_and_keeps_receipt(self):
        checkout, data, job, transport, dialog = self.prepare()
        entered, release = Event(), Event()
        self.addCleanup(release.set)

        def pending_reply():
            entered.set()
            if not release.wait(5):
                raise TimeoutError('reply blocked')

        transport.after_commit = pending_reply
        dialog.reconnect_button.click()
        try:
            self.await_qt(entered.is_set)
            dialog.reject()
            self.assertFalse(dialog.reconnect_timer.isActive())
        finally:
            release.set()
        self.await_qt(lambda: dialog.reconnect_worker is None)
        self.assertEqual(transport.reads, [])
        self.assertEqual(self.model.status(checkout.local).state, 'acknowledge')
        self.assertEqual(self.model.queue.job(job.operation).saved, self.fixture.service.head().revision)
        self.assertEqual(self.fixture.service.head().data, data)
        self.assertEqual(self.model.checkout(checkout.local).baseline, checkout.baseline)

    def test_factory_only_dialog_keeps_manual_action_and_never_arms(self):
        checkout, _, _, transport, _ = self.prepare()
        dialog = CloudOfflineDialog(self.parent, self.model, checkout.local, current=lambda: self.current,
                                    tr_text=self.lang.text, transport_for=lambda _: transport)
        self.addCleanup(dialog.deleteLater)
        dialog.open()
        self.assertTrue(dialog.send_button.isEnabled())
        self.assertFalse(dialog.reconnect_button.isVisible())
        dialog.arm_reconnect()
        self.assertFalse(dialog.reconnect_timer.isActive())
        self.assertEqual(transport.writes, [])
