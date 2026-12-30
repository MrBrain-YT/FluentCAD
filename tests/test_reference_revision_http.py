"""Loopback HTTP integration; no real cloud credentials, accounts or services."""
from email.message import Message
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from UI.model.offline_project_copy import OfflineWorkspace
from UI.model.offline_sync_queue import OfflineSyncQueue, SyncConflict
from UI.model.reference_revision_http import LoopbackRevisionTransport, _handler, _scope, serve_loopback
from UI.model.reference_revision_store import ReferenceRevisionStore
from test_offline_shared_revision import save_steps, stock


def digest(data):
    return sha256(data).hexdigest()


class ReferenceRevisionHTTPTest(TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.store = ReferenceRevisionStore(self.root / 'server.sqlite')
        self.original = self.root / 'Исходник.fcad'
        self.first = stock('Исходное тело')
        save_steps(self.original, (self.first,))
        self.base = self.store.create_document('проект-а', 'деталь', self.original.read_bytes())
        self.bound = self.store.bind(self.base.document)
        self.token = token_urlsafe(32)

    def offline(self, name):
        from dataclasses import replace
        directory = self.root / name
        directory.mkdir()
        local = directory / 'Работа.fcad'
        save_steps(local, (replace(self.first, name=name),))
        queue = OfflineSyncQueue(OfflineWorkspace.from_path(directory))
        job = queue.stage(local, self.base, self.original.read_bytes())
        return local, queue, job

    def test_exact_head_versions_scope_and_conditional_conflict_over_real_http(self):
        left, aq, a = self.offline('Клиент A')
        right, bq, b = self.offline('Клиент Б')
        with serve_loopback(self.bound, self.token) as port:
            a_service = LoopbackRevisionTransport(port, self.base.document, self.token)
            b_service = LoopbackRevisionTransport(port, self.base.document, self.token)
            self.assertEqual(a_service.head().revision, self.base)
            self.assertEqual(b_service.head().revision, self.base)
            receipt = aq.push(a.operation, a_service)
            self.assertEqual(a_service.head().data, left.read_bytes())
            with self.assertRaises(SyncConflict) as loss:
                bq.push(b.operation, b_service)
            self.assertEqual(loss.exception.actual, receipt.revision)
            self.assertEqual(loss.exception.operation, b.operation)
            self.assertEqual(bq.retained_bytes(b.operation), right.read_bytes())
            self.assertEqual(b_service.read_version(self.base.version).data, self.original.read_bytes())
        self.assertEqual(self.bound.history(), (self.base, receipt.revision))

    def test_wrong_credential_or_project_cannot_read_or_write(self):
        other = self.store.create_document('проект-б', 'деталь', self.original.read_bytes())
        with serve_loopback(self.bound, self.token) as port:
            invalid = LoopbackRevisionTransport(port, self.base.document, token_urlsafe(32))
            wrong_project = LoopbackRevisionTransport(port, other.document, self.token)
            self.assertNotIn(self.token, repr(wrong_project))
            for client, revision in ((invalid, self.base), (wrong_project, other)):
                with self.assertRaises(PermissionError):
                    client.head()
                with self.assertRaises(PermissionError):
                    client.commit(revision, uuid4().hex, b'data', digest(b'data'))
        self.assertEqual(self.bound.history(), (self.base,))
        self.assertEqual(self.store.bind(other.document).history(), (other,))

    def test_disconnect_after_commit_is_reconciled_over_new_listener(self):
        from http.client import RemoteDisconnected

        local, queue, job = self.offline('Первая правка')

        def lose_after_commit(bound, credential):
            class DropsReceipt(_handler(bound, credential)):
                def _respond(self, status, *, data=b'', revision=None, operation=None):
                    if status == 200 and operation is not None:
                        self.close_connection = True
                        return
                    super()._respond(status, data=data, revision=revision, operation=operation)

            return DropsReceipt

        with patch('UI.model.reference_revision_http._handler', side_effect=lose_after_commit):
            with serve_loopback(self.bound, self.token) as port:
                service = LoopbackRevisionTransport(port, self.base.document, self.token)
                with self.assertRaises(RemoteDisconnected):
                    queue.push(job.operation, service)
        accepted = self.bound.head().revision
        self.assertIsNone(queue.job(job.operation).saved)
        self.assertEqual(self.bound.head().data, local.read_bytes())
        reopened = ReferenceRevisionStore(self.root / 'server.sqlite').bind(self.base.document)
        with serve_loopback(reopened, self.token) as port:
            service = LoopbackRevisionTransport(port, self.base.document, self.token)
            receipt = OfflineSyncQueue(queue.workspace).push(job.operation, service)
        self.assertEqual(receipt.revision, accepted)
        self.assertEqual(reopened.history(), (self.base, accepted))

    def test_redirect_or_ambiguous_conflict_does_not_count_as_service_receipt(self):
        local, queue, job = self.offline('Неопределённая отправка')
        with serve_loopback(self.bound, self.token) as port:
            service = LoopbackRevisionTransport(port, self.base.document, self.token)
            with patch('UI.model.reference_revision_http.HTTPConnection') as opened:
                response = opened.return_value.getresponse.return_value.__enter__.return_value
                response.headers = Message()
                response.headers['Location'] = 'https://example.invalid/never-follow'
                response.status = 302
                with self.assertRaisesRegex(ValueError, 'unexpected response'):
                    queue.push(job.operation, service)
                opened.assert_called_once()
                response.status = 409
                with self.assertRaisesRegex(ValueError, 'unexpected response'):
                    queue.push(job.operation, service)
            self.assertIsNone(queue.job(job.operation).saved)
            self.assertIsNone(queue.job(job.operation).conflict)
            self.assertEqual(queue.retained_bytes(job.operation), local.read_bytes())
        self.assertEqual(self.bound.history(), (self.base,))

    def test_partial_download_and_duplicate_version_headers_are_not_verified(self):
        client = LoopbackRevisionTransport(12345, self.base.document, self.token)
        with patch('UI.model.reference_revision_http.HTTPConnection') as opened:
            response = opened.return_value.getresponse.return_value.__enter__.return_value
            response.headers = Message()
            response.headers['Content-Length'] = '8'
            response.headers['X-FluentCAD-Scope'] = _scope(self.base.document)
            response.headers['X-FluentCAD-Version'] = self.base.version
            response.headers['X-FluentCAD-Digest'] = self.base.digest
            response.status = 200
            response.read.return_value = b'short'
            with self.assertRaisesRegex(ConnectionError, 'complete'):
                client.head()
            response.headers['X-FluentCAD-Version'] = uuid4().hex
            with self.assertRaisesRegex(ValueError, 'unexpected response'):
                client.head()
