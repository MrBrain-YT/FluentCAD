"""Russian new-file confirmation with exact visible destination and local path."""
from contextlib import closing
import os
from pathlib import Path
from secrets import token_urlsafe
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from PySide6 import QtWidgets

from UI.main.reference_project_upload_dialog import ReferenceProjectUploadDialog
from UI.main.shell_language import ShellLanguage
from UI.model import reference_project_upload_http as wire
from UI.model.reference_project_upload import ProjectUploadScope
from UI.model.reference_revision_store import ReferenceRevisionStore
from test_offline_shared_revision import save_steps, stock
from test_reference_revision_tls import local_tls_fixture


@skipUnless(shutil.which('openssl'), 'OpenSSL CLI is required for generating ephemeral TLS fixture keys')
class ReferenceProjectUploadDialogTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.cert, self.context = local_tls_fixture(self.root)
        self.parent = QtWidgets.QWidget()
        self.addCleanup(self.parent.deleteLater)
        self.language = ShellLanguage(SimpleNamespace(window=self.parent))
        self.language.locale = 'Russian'
        self.active = True
        self.dialog = ReferenceProjectUploadDialog(self.parent, current=lambda: self.active, tr_text=self.language.text)
        self.addCleanup(self.dialog.close)
        self.path = self.root / 'Одна модель.fcad'
        save_steps(self.path, (stock('Первое тело'),))
        self.dialog.fields['source'].setText(str(self.path))

    def await_qt(self, condition):
        until = monotonic() + 10
        while not condition() and monotonic() < until:
            sleep(.01)
            self.app.processEvents()
        self.assertTrue(condition())

    def fields(self, store, port, token, project='Цех'):
        self.dialog.fields['origin'].setText(f'https://localhost:{port}')
        self.dialog.fields['provider'].setText(store.provider)
        self.dialog.fields['project'].setText(project)
        self.dialog.fields['token'].setText(token)

    def test_same_project_label_in_two_services_cannot_dispatch_a_stale_approval(self):
        a = ReferenceRevisionStore(self.root / 'a.sqlite')
        b = ReferenceRevisionStore(self.root / 'b.sqlite')
        grant_a, grant_b = token_urlsafe(32), token_urlsafe(32)
        scope_a = ProjectUploadScope(a.provider, 'Цех')
        scope_b = ProjectUploadScope(b.provider, 'Цех')
        posts = []
        handler_factory = wire._upload_handler

        def observe(bound, authorization):
            parent = handler_factory(bound, authorization)

            class Handler(parent):
                def do_POST(self):
                    posts.append(bound.scope)
                    return super().do_POST()

            return Handler

        with patch.object(wire, '_upload_handler', observe):
            with wire.serve_project_upload_loopback(a.bind_project_upload(scope_a), grant_a, tls_context=self.context) as port_a:
                with wire.serve_project_upload_loopback(b.bind_project_upload(scope_b), grant_b, tls_context=self.context) as port_b:
                    with patch.dict(os.environ, SSL_CERT_FILE=str(self.cert)):
                        self.fields(a, port_a, grant_a)
                        self.dialog.open()
                        self.dialog.review_button.click()
                        self.await_qt(self.dialog.send_button.isEnabled)
                        self.assertIn(self.path.name, self.dialog.details.text())
                        self.assertIn(str(self.path), self.dialog.details.text())
                        self.assertIn(a.provider, self.dialog.details.text())
                        self.assertIn('ID проекта: Цех', self.dialog.details.text())
                        self.assertIn(f'https://localhost:{port_a}', self.dialog.details.text())
                        self.assertNotIn(grant_a, self.dialog.details.text())
                        self.dialog.fields['origin'].setText(f'https://localhost:{port_b}')
                        self.assertEqual(self.dialog.fields['token'].text(), '')
                        self.fields(b, port_b, grant_b)
                        self.assertFalse(self.dialog.send_button.isEnabled())
                        self.dialog.confirm()
                        self.assertEqual(self.dialog.details.text(), '')
                        self.assertEqual(posts, [])
                        for store in (a, b):
                            with closing(sqlite3.connect(store.path)) as db:
                                self.assertEqual(db.execute('SELECT COUNT(*) FROM project_upload').fetchone(), (0,))
                        self.dialog.review_button.click()
                        self.await_qt(self.dialog.send_button.isEnabled)
                        self.assertIn(b.provider, self.dialog.details.text())
                        self.assertNotIn(a.provider, self.dialog.details.text())
                        self.assertEqual(self.dialog.send_button.text(), 'Загрузить как новый файл')
                        self.dialog.send_button.click()
                        self.await_qt(lambda: self.dialog.receipt is not None)
                        self.assertIn('Сервис подтвердил', self.dialog.status.text())
                        self.assertEqual(self.dialog.fields['token'].text(), '')
                        self.assertEqual(self.dialog.receipt.scope, scope_b)
                        self.assertEqual(posts, [scope_b])
                        doc = b.bind(self.dialog.receipt.first_revision.document)
                        self.assertEqual(doc.head().data, self.path.read_bytes())
        with closing(sqlite3.connect(a.path)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM project_upload').fetchone(), (0,))
        with closing(sqlite3.connect(b.path)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM project_upload').fetchone(), (1,))

    def test_changed_file_or_parent_context_must_be_reviewed_again(self):
        store = ReferenceRevisionStore(self.root / 'data.sqlite')
        self.fields(store, 49239, token_urlsafe(32))
        self.dialog.review_button.click()
        self.await_qt(self.dialog.send_button.isEnabled)
        self.active = False
        self.dialog.send_button.click()
        self.assertFalse(self.dialog.send_button.isEnabled())
        self.active = True
        self.dialog.review_button.click()
        self.await_qt(self.dialog.send_button.isEnabled)
        save_steps(self.path, (stock('Второе тело'),))
        self.dialog.send_button.click()
        self.await_qt(lambda: self.dialog._worker is None)
        self.assertIn('изменились', self.dialog.status.text())
        self.assertIsNone(self.dialog.receipt)
        self.assertFalse(self.dialog.send_button.isEnabled())

    def test_unknown_receipt_keeps_exact_payload_and_destination_locked_for_retry(self):
        store = ReferenceRevisionStore(self.root / 'data.sqlite')
        scope = ProjectUploadScope(store.provider, 'Цех')
        token = token_urlsafe(32)
        handler_factory = wire._upload_handler
        successful = []

        def intercept(bound, authorization):
            parent = handler_factory(bound, authorization)

            class Handler(parent):
                def _respond(self, status, headers=()):
                    if status == 201:
                        successful.append(dict(headers))
                        if len(successful) == 1:
                            self.close_connection = True
                            return
                    return super()._respond(status, headers)

            return Handler

        original = self.path.read_bytes()
        with patch.object(wire, '_upload_handler', intercept):
            with wire.serve_project_upload_loopback(store.bind_project_upload(scope), token, tls_context=self.context) as port:
                with patch.dict(os.environ, SSL_CERT_FILE=str(self.cert)):
                    self.fields(store, port, token)
                    self.dialog.review_button.click()
                    self.await_qt(self.dialog.send_button.isEnabled)
                    self.dialog.send_button.click()
                    self.await_qt(lambda: self.dialog._worker is None and bool(successful))
                    self.assertIn('Результат пока неизвестен', self.dialog.status.text())
                    self.assertFalse(self.dialog.fields['project'].isEnabled())
                    self.assertFalse(self.dialog.browse.isEnabled())
                    self.assertFalse(self.dialog.review_button.isEnabled())
                    self.assertEqual(self.dialog.send_button.text(), 'Повторить загрузку того же файла')
                    save_steps(self.path, (stock('Другая локальная правка'),))
                    self.dialog.send_button.click()
                    self.await_qt(lambda: self.dialog.receipt is not None)
        self.assertEqual(len(successful), 2)
        self.assertEqual(successful[0], successful[1])
        self.assertEqual(store.bind(self.dialog.receipt.first_revision.document).head().data, original)
