"""Loopback HTTPS reconnect after a lost response and fail-closed certificate control."""
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import ssl
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

from PySide6 import QtTest

from UI.main.cloud_offline_dialog import CloudOfflineDialog
from UI.model import reference_revision_http as wire
import test_cloud_offline_checkout as checkouts
import test_cloud_offline_dialog as panels
import test_reference_revision_tls as tls_fixture


@skipUnless(shutil.which('openssl'), 'OpenSSL is needed for ephemeral test fixture certificates.')
class CloudReconnectTLSTest(TestCase):
    setUpClass = classmethod(panels.CloudOfflineDialogTest.setUpClass.__func__)
    setUp = panels.CloudOfflineDialogTest.setUp

    def await_tls(self, condition, dialog, posts, gets, connections, failures):
        # A retry may involve two verified HTTPS connections (POST and exact
        # version GET), each with its own socket timeout and system CA loading.
        # Keep a bounded wait specific to this integration fixture rather than
        # applying the 8-second budget for a single ordinary GUI operation.
        until = monotonic() + 45
        while not condition() and monotonic() < until:
            sleep(.01)
            self.app.processEvents()
        if not condition():
            delivery = dialog.reconnect_delivery
            progress = delivery.progress if delivery is not None else None
            self.fail(
                'TLS reconnect did not reach the expected stage: '
                f'progress={progress}, worker={dialog.reconnect_worker is not None}, '
                f'posts={len(posts)}, exact_version_gets={len(gets)}, '
                f'connections_started={len(connections)}, '
                f'certificate_failures={len(failures)}')

    def use_fixture_certificate(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        return tls_fixture.local_tls_fixture(root, include_loopback_ip=True)

    def queue(self):
        checkout = self.fixture.checkout()
        data = self.fixture.save(checkout.local, 'Проверенная облачная редакция')
        job = self.model.prepare_upload(self.model.review(checkout.local))
        return checkout, data, job

    def open_status(self, checkout, port):
        # Match the IPv4-only listener. On Windows each localhost connection
        # can otherwise spend seconds trying ::1 before reaching the server.
        client = wire.HTTPSRevisionTransport(
            f'https://127.0.0.1:{port}', checkout.baseline.document, self.fixture_token)
        dialog = CloudOfflineDialog(self.parent, self.model, checkout.local,
                                    current=lambda: self.current, tr_text=self.lang.text,
                                    transport_for=lambda _: client, reconnect_transport_for=lambda _: client)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.reject)
        dialog.open()
        return dialog

    @contextmanager
    def listened(self, context, *, drop_receipt=False):
        self.fixture_token = tls_fixture.token_urlsafe(32)
        posts, gets, connections, failures = [], [], [], []
        dropped = Event()
        raw_handler, raw_connection = wire._handler, wire.HTTPSRevisionTransport._connection

        def handler(bound, token):
            original = raw_handler(bound, token)

            class Observed(original):
                def do_POST(self):
                    posts.append(tuple(self.headers.get(name) for name in (
                        'X-FluentCAD-Operation', 'X-FluentCAD-Version',
                        'X-FluentCAD-Baseline-Digest', 'X-FluentCAD-Digest')))
                    super().do_POST()

                def do_GET(self):
                    gets.append(self.path)
                    super().do_GET()

                def _respond(self, status, *, data=b'', revision=None, operation=None):
                    if drop_receipt and status == 200 and operation is not None and not dropped.is_set():
                        # The bound repository has committed and closed its
                        # transaction. Return without transmitting the receipt.
                        self.close_connection = True
                        dropped.set()
                        return
                    super()._respond(status, data=data, revision=revision, operation=operation)

            return Observed

        def connection(transport):
            actual = raw_connection(transport)
            connect = actual.connect
            connections.append(transport.origin)

            def observe_connect():
                try:
                    connect()
                except ssl.SSLCertVerificationError as error:
                    failures.append(type(error))
                    raise

            actual.connect = observe_connect
            return actual

        with patch.object(wire, '_handler', handler), patch.object(wire.HTTPSRevisionTransport, '_connection', connection):
            with wire.serve_loopback(self.fixture.service, self.fixture_token, tls_context=context) as port:
                yield port, posts, gets, connections, failures, dropped

    def test_trusted_connection_recovers_exact_ack_despite_lost_response_and_moved_tip(self):
        checkout, data, job = self.queue()
        cert, context = self.use_fixture_certificate()
        with patch.dict(os.environ, SSL_CERT_FILE=str(cert)):
            with self.listened(context, drop_receipt=True) as (port, posts, gets, connections, failures, dropped):
                dialog = self.open_status(checkout, port)
                self.assertEqual(connections, [])
                self.assertTrue(dialog.reconnect_button.isEnabled())
                dialog.reconnect_button.click()
                delivery = dialog.reconnect_delivery
                self.await_tls(lambda: 'той же версии' in dialog.review_text.text(),
                               dialog, posts, gets, connections, failures)
                self.assertEqual(delivery.progress.state, 'waiting')
                self.assertEqual(delivery.progress.attempts, 1)
                self.assertTrue(dropped.is_set())
                self.assertEqual(len(posts), 1)
                self.assertEqual(gets, [])
                original_ack = self.fixture.service.head()
                self.assertEqual(original_ack.data, data)
                self.assertIsNone(self.model.queue.job(job.operation).saved)
                later = self.fixture.save(checkout.local, 'Более свежий локальный чертёж')
                peer_payload = self.fixture.save(self.fixture.root / 'Коллега.fcad', 'Правка коллеги')
                peer = self.fixture.service.commit(
                    original_ack.revision, uuid4().hex, peer_payload, checkouts.digest(peer_payload))
                self.assertEqual(len(posts), 1)
                self.await_tls(lambda: dialog.reconnect_delivery is None,
                               dialog, posts, gets, connections, failures)
                self.assertEqual(delivery.progress.state, 'synced')
                self.assertEqual(delivery.progress.attempts, 2)
                self.assertFalse(dialog.reconnect_timer.isActive())
                request = (job.operation, job.baseline.version, job.baseline.digest, job.digest)
                self.assertEqual(posts, [request, request])
                self.assertEqual(gets, [wire._REVISION + original_ack.revision.version])
                self.assertEqual(connections, [f'https://127.0.0.1:{port}'] * 3)
                self.assertEqual(failures, [])
                self.assertEqual(self.fixture.service.history(), (
                    checkout.baseline, original_ack.revision, peer.revision))
                self.assertEqual(self.model.queue.job(job.operation).saved, original_ack.revision)
                self.assertEqual(self.model.checkout(checkout.local).baseline, original_ack.revision)
                self.assertEqual(checkout.local.read_bytes(), later)
                self.assertIn('не отправлены', dialog.status.text())
                self.assertNotIn(self.fixture_token, dialog.status.text() + dialog.review_text.text())

    def test_untrusted_certificate_makes_one_handshake_and_no_post_or_retry(self):
        checkout, data, job = self.queue()
        _, server = self.use_fixture_certificate()
        unrelated, _ = self.use_fixture_certificate()
        with patch.dict(os.environ, SSL_CERT_FILE=str(unrelated)):
            with self.listened(server) as (port, posts, gets, connections, failures, _):
                dialog = self.open_status(checkout, port)
                self.assertEqual(connections, [])
                dialog.reconnect_button.click()
                delivery = dialog.reconnect_delivery
                self.await_tls(lambda: dialog.reconnect_delivery is None,
                               dialog, posts, gets, connections, failures)
                self.assertEqual(delivery.progress.state, 'certificate_failed')
                self.assertEqual(delivery.progress.attempts, 1)
                self.assertIn('Не удалось проверить сертификат сервиса', dialog.review_text.text())
                self.assertIn('Автоматического повтора не будет', dialog.review_text.text())
                self.assertFalse(dialog.reconnect_timer.isActive())
                QtTest.QTest.qWait(1200)
                self.assertEqual(connections, [f'https://127.0.0.1:{port}'])
                self.assertEqual(failures, [ssl.SSLCertVerificationError])
                self.assertEqual(posts, [])
                self.assertEqual(gets, [])
                self.assertEqual(self.fixture.service.history(), (self.fixture.base,))
                self.assertIsNone(self.model.queue.job(job.operation).saved)
                self.assertEqual(self.model.queue.retained_bytes(job.operation), data)
                self.assertEqual(self.model.checkout(checkout.local), checkout)
                self.assertNotIn(self.fixture_token, dialog.status.text() + dialog.review_text.text())
