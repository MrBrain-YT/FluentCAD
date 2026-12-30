"""Integration checks of explicit new-file grants on a trusted local TLS fixture."""
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from http.client import RemoteDisconnected
import os
from pathlib import Path
from secrets import token_urlsafe
import shutil
import sqlite3
import ssl
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

from UI.model import reference_project_upload_http as wire
from UI.model.reference_project_upload import (
    ProjectUploadNameConflict, ProjectUploadScope, review_project_upload, seal_project_upload,
)
from UI.model.reference_revision_http import HTTPSRevisionTransport, serve_loopback
from UI.model.reference_revision_store import ReferenceRevisionStore
from test_offline_shared_revision import save_steps, stock
from test_reference_revision_tls import local_tls_fixture


@skipUnless(shutil.which('openssl'), 'OpenSSL CLI is required for generating ephemeral TLS fixture keys')
class ProjectUploadTLSTest(TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.cert, self.context = local_tls_fixture(self.root)
        self.database = self.root / 'server.sqlite'
        self.store = ReferenceRevisionStore(self.database)
        self.scope = ProjectUploadScope(self.store.provider, 'Тестовый проект')
        self.bound = self.store.bind_project_upload(self.scope)
        self.token, self.version_token = token_urlsafe(32), token_urlsafe(32)
        self.path = self.root / 'Шестерня é.fcad'
        save_steps(self.path, (stock('Целое тело'),))
        self.upload = seal_project_upload(review_project_upload(self.scope, self.path))

    def test_exact_unicode_create_conflict_and_replay_through_tls(self):
        with wire.serve_project_upload_loopback(self.bound, self.token, tls_context=self.context) as port:
            with patch.dict(os.environ, SSL_CERT_FILE=str(self.cert)):
                client = wire.HTTPSProjectUpload(f'https://localhost:{port}', self.scope, self.token)
                receipt = self.upload.send(client)
                self.assertEqual(self.upload.send(client), receipt)
                competing = seal_project_upload(review_project_upload(self.scope, self.path, 'ШЕСТЕРНЯ e\u0301.FCAD'))
                with self.assertRaises(ProjectUploadNameConflict):
                    competing.send(client)
                self.assertEqual(self.upload.send(client), receipt)
        doc = self.store.bind(receipt.first_revision.document)
        self.assertEqual(receipt.name, self.path.name)
        self.assertEqual(doc.history(), (receipt.first_revision,))
        self.assertEqual(doc.head().data, self.path.read_bytes())

    def test_project_and_document_grants_are_not_interchangeable(self):
        base = self.store.create_document(self.scope.project, 'existing', b'existing fixture')
        with wire.serve_project_upload_loopback(self.bound, self.token, tls_context=self.context) as create_port:
            with serve_loopback(self.store.bind(base.document), self.version_token, tls_context=self.context) as edit_port:
                with patch.dict(os.environ, SSL_CERT_FILE=str(self.cert)):
                    create_origin = f'https://localhost:{create_port}'
                    edit_origin = f'https://localhost:{edit_port}'
                    upload_with_edit = wire.HTTPSProjectUpload(create_origin, self.scope, self.version_token)
                    with self.assertRaises(PermissionError):
                        self.upload.send(upload_with_edit)
                    edit_with_create = HTTPSRevisionTransport(edit_origin, base.document, self.token)
                    with self.assertRaises(PermissionError):
                        edit_with_create.head()
                    other = replace(self.scope, project='Другой проект')
                    mismatched = seal_project_upload(review_project_upload(other, self.path))
                    with self.assertRaises(PermissionError):
                        mismatched.send(wire.HTTPSProjectUpload(create_origin, other, self.token))
        self.assertEqual(self.store.bind(base.document).history(), (base,))
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM project_upload').fetchone(), (0,))

    def test_untrusted_or_wrong_host_never_enters_creation(self):
        with self.assertRaises(ValueError):
            with wire.serve_project_upload_loopback(self.bound, self.token, tls_context=None):
                self.fail('unexpected non-TLS listener')
        with wire.serve_project_upload_loopback(self.bound, self.token, tls_context=self.context) as port:
            client = wire.HTTPSProjectUpload(f'https://localhost:{port}', self.scope, self.token)
            with self.assertRaises(ssl.SSLCertVerificationError):
                self.upload.send(client)
            with patch.dict(os.environ, SSL_CERT_FILE=str(self.cert)):
                wrong_host = replace(client, origin=f'https://127.0.0.1:{port}')
                with self.assertRaises(ssl.SSLCertVerificationError):
                    self.upload.send(wrong_host)
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM version').fetchone(), (0,))

    def test_retry_after_disconnect_returns_first_version_not_the_peer_tip(self):
        handler_factory = wire._upload_handler
        committed = []

        def drop_first_confirmation(bound, credential):
            parent = handler_factory(bound, credential)

            class Handler(parent):
                def _respond(self, status, headers=()):
                    if status == 201 and not committed:
                        committed.append(dict(headers))
                        self.close_connection = True
                        return
                    return super()._respond(status, headers)

            return Handler

        with patch.object(wire, '_upload_handler', drop_first_confirmation):
            with wire.serve_project_upload_loopback(self.bound, self.token, tls_context=self.context) as port:
                with patch.dict(os.environ, SSL_CERT_FILE=str(self.cert)):
                    transport = wire.HTTPSProjectUpload(f'https://localhost:{port}', self.scope, self.token)
                    with self.assertRaises(RemoteDisconnected):
                        self.upload.send(transport)
                    first = self.bound.create(self.upload).first_revision
                    self.assertEqual(first.version, committed[0]['X-FluentCAD-Version'])
                    doc = self.store.bind(first.document)
                    save_steps(self.path, (stock('Новая геометрия'),))
                    newer = self.path.read_bytes()
                    peer = doc.commit(first, uuid4().hex, newer, sha256(newer).hexdigest())
                    receipt = self.upload.send(transport)
                    self.assertEqual(receipt.first_revision, first)
                    self.assertEqual(doc.history(), (first, peer.revision))
                    self.assertEqual(doc.head().data, newer)
                    self.assertEqual(doc.read_version(first.version).data, self.upload.payload)
