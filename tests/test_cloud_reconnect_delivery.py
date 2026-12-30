"""Retry one explicitly approved sealed revision without following active edits."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from UI.model.cloud_offline_checkout import CloudOfflineCheckouts
from UI.model.cloud_reconnect_delivery import CloudReconnectDelivery, ReconnectScope
import test_cloud_offline_checkout as checks


class ControlledTransport:
    def __init__(self, service):
        self.service = service
        self.document = service.document
        self.writes = []
        self.reads = []
        self.before_commit = None
        self.after_commit = None
        self.before_read = None

    def commit(self, baseline, operation, data, digest):
        self.writes.append((baseline, operation, data, digest))
        if self.before_commit:
            self.before_commit()
        receipt = self.service.commit(baseline, operation, data, digest)
        if self.after_commit:
            self.after_commit()
        return receipt

    def read_version(self, version):
        self.reads.append(version)
        if self.before_read:
            self.before_read()
        return self.service.read_version(version)


class CloudReconnectDeliveryTest(TestCase):
    setUp = checks.CloudOfflineCheckoutTest.setUp
    checkout = checks.CloudOfflineCheckoutTest.checkout
    save = checks.CloudOfflineCheckoutTest.save

    def queued(self):
        self.original_checkout = self.checkout()
        self.model = CloudOfflineCheckouts(self.workspace)
        self.sealed = self.save(self.original_checkout.local, 'Согласованная редакция')
        self.job = self.model.prepare_upload(self.model.review(self.original_checkout.local))
        self.selected = self.model.status(self.original_checkout.local)
        self.transport = ControlledTransport(self.service)
        self.scope = ReconnectScope(self.original_checkout.local, self.transport)
        self.active_scope = self.scope
        self.now = 0.
        return CloudReconnectDelivery(self.model, self.selected, self.scope,
                                      lambda: self.active_scope, clock=lambda: self.now)

    def fail(self, error):
        raise error

    def test_disconnect_then_send_sealed_revision_even_after_newer_local_save(self):
        delivery = self.queued()
        self.assertEqual(delivery.poll(connected=False).attempts, 0)
        self.assertEqual(self.transport.writes, [])
        self.transport.before_commit = lambda: self.fail(ConnectionError('offline'))
        self.assertEqual(delivery.poll(connected=True).retry_at, 1.)
        self.now = .5
        self.assertEqual(delivery.poll(connected=True).attempts, 1)
        self.saved_later = self.save(self.original_checkout.local, 'Не проверенные новые правки')
        self.transport.before_commit = None
        self.now = 1.
        self.assertEqual(delivery.poll(connected=True).state, 'synced')
        request = (self.job.baseline, self.job.operation, self.sealed, self.job.digest)
        self.assertEqual(self.transport.writes, [request, request])
        self.assertEqual(self.service.head().data, self.sealed)
        self.assertEqual(self.original_checkout.local.read_bytes(), self.saved_later)
        self.assertEqual(self.model.checkout(self.original_checkout.local).baseline, self.service.head().revision)
        self.assertEqual(len(self.service.history()), 2)

    def test_missing_commit_reply_reuses_original_operation_not_new_cloud_head(self):
        delivery = self.queued()
        self.transport.after_commit = lambda: self.fail(TimeoutError('reply gone'))
        self.assertEqual(delivery.poll(connected=True).state, 'waiting')
        historical = self.service.head()
        self.assertEqual(historical.data, self.sealed)
        peer = self.save(self.root / 'Коллега.fcad', 'Другая облачная запись')
        self.service.commit(historical.revision, uuid4().hex, peer, checks.digest(peer))
        self.transport.after_commit = None
        self.now = 1.
        self.assertEqual(delivery.poll(connected=True).state, 'synced')
        self.assertEqual(self.transport.writes[0], self.transport.writes[1])
        self.assertEqual(self.transport.reads, [historical.revision.version])
        self.assertEqual(self.service.head().data, peer)
        self.assertEqual(len(self.service.history()), 3)
        self.assertEqual(self.model.checkout(self.original_checkout.local).baseline, historical.revision)

    def test_failed_ack_fetch_retries_read_only_and_cancel_keeps_verified_receipt(self):
        delivery = self.queued()
        self.transport.before_read = lambda: self.fail(ConnectionError('read offline'))
        self.assertEqual(delivery.poll(connected=True).retry_at, 1.)
        self.assertEqual(self.model.status(self.original_checkout.local).state, 'acknowledge')
        self.transport.before_read = None
        self.now = 1.
        self.assertEqual(delivery.poll(connected=True).state, 'synced')
        self.assertEqual(len(self.transport.writes), 1)
        self.assertEqual(self.transport.reads, [self.service.head().revision.version] * 2)

    def test_cancel_during_inflight_leaves_acknowledgement_for_manual_recovery(self):
        delivery = self.queued()
        entered, release = Event(), Event()

        def inflight():
            entered.set()
            if not release.wait(5):
                raise TimeoutError()

        self.transport.after_commit = inflight
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(delivery.poll, connected=True)
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(delivery.poll(connected=True).state, 'sending')
                self.assertEqual(delivery.cancel().state, 'cancelled')
            finally:
                release.set()
            self.assertEqual(result.result(timeout=5).state, 'cancelled')
        self.assertEqual(len(self.transport.writes), 1)
        self.assertEqual(self.transport.reads, [])
        self.assertEqual(self.model.status(self.original_checkout.local).state, 'acknowledge')
        self.assertEqual(self.model.checkout(self.original_checkout.local).baseline, self.base)

    def test_changed_active_scope_refuses_even_same_path_and_same_transport(self):
        delivery = self.queued()
        self.active_scope = ReconnectScope(self.original_checkout.local, self.transport)
        self.assertEqual(delivery.poll(connected=True).state, 'scope_changed')
        self.assertEqual(self.transport.writes, [])
        self.active_scope = self.scope
        self.assertEqual(delivery.poll(connected=True).state, 'scope_changed')
        self.assertEqual(self.service.history(), (self.base,))

    def test_changed_selected_revision_never_inherits_approval(self):
        delivery = self.queued()
        later = checks.replace(self.job, digest=checks.digest(b'unreviewed different revision'))
        with patch.object(self.model, 'status', return_value=checks.replace(self.selected, job=later)):
            self.assertEqual(delivery.poll(connected=True).state, 'review_required')
        self.assertEqual(self.transport.writes, [])
        self.assertFalse(self.model.queue.job(self.job.operation).attempted)

    def test_conflict_stops_and_keeps_sealed_edit(self):
        delivery = self.queued()
        peer = self.save(self.root / 'Коллега.fcad', 'Изменилось облачное тело')
        peer_saved = self.service.commit(self.base, uuid4().hex, peer, checks.digest(peer))
        self.assertEqual(delivery.poll(connected=True).state, 'conflict')
        self.now = 9.
        self.assertEqual(delivery.poll(connected=True).attempts, 1)
        self.assertEqual(self.model.queue.job(self.job.operation).conflict, peer_saved.revision)
        self.assertEqual(self.model.queue.retained_bytes(self.job.operation), self.sealed)
        self.assertEqual(self.service.head().data, peer)

    def test_authority_and_protocol_failures_never_automatically_retry(self):
        for error, state in ((PermissionError('secret'), 'unauthorized'),
                             (ValueError('bad receipt with private details'), 'review_required')):
            with self.subTest(state=state):
                # The same sealed uncertain operation may be explicitly
                # authorized again, but an ended coordinator never retries.
                if not hasattr(self, 'job'):
                    delivery = self.queued()
                else:
                    delivery = CloudReconnectDelivery(self.model, self.model.status(self.scope.local), self.scope,
                                                      lambda: self.active_scope, clock=lambda: self.now)
                self.transport.before_commit = lambda: self.fail(error)
                self.assertEqual(delivery.poll(connected=True).state, state)
                self.now += 30.
                self.assertEqual(delivery.poll(connected=True).attempts, 1)
        self.assertEqual(len(self.service.history()), 1)

    def test_retry_limit_expiry_and_stale_initial_approval(self):
        delivery = self.queued()
        self.transport.before_commit = lambda: self.fail(ConnectionError('offline'))
        for clock, retry in ((0., 1.), (1., 4.), (4., 13.)):
            self.now = clock
            self.assertEqual(delivery.poll(connected=True).retry_at, retry)
        self.now = 13.
        self.assertEqual(delivery.poll(connected=True).state, 'retry_limit')
        self.assertEqual(len(self.transport.writes), 4)
        with self.assertRaisesRegex(ValueError, 'exact pending revision'):
            CloudReconnectDelivery(self.model, self.selected, self.scope, lambda: self.active_scope)
        fresh = CloudReconnectDelivery(self.model, self.model.status(self.scope.local), self.scope,
                                       lambda: self.active_scope, clock=lambda: self.now)
        self.now += 120.
        self.assertEqual(fresh.poll(connected=False).state, 'expired')
        self.assertEqual(len(self.transport.writes), 4)
