"""One real loopback checkout initiated by the Russian Projects dialog."""
import os
from secrets import token_urlsafe
import shutil
from time import monotonic, sleep
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from PySide6 import QtWidgets

from UI.main.cloud_offline_dialog import CloudOfflineDialog
from UI.main.project_data_panel import ProjectDataPanel
from UI.main.reference_checkout_dialog import ReferenceCheckoutDialog
from UI.main.shell_language import ShellLanguage
from UI.model.cloud_offline_checkout import CloudOfflineCheckouts
from UI.model.reference_revision_http import HTTPSRevisionTransport, serve_loopback
import test_cloud_offline_checkout as fixtures
import test_reference_revision_tls as tls_fixture


class ReferenceCheckoutDialogTest(TestCase):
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
        self.session = {}
        self.current = True

    def await_qt(self, condition):
        until = monotonic() + 8
        while not condition() and monotonic() < until:
            sleep(.01)
            self.app.processEvents()
        self.assertTrue(condition())

    def form(self, port, credential, fixed=None):
        dialog = ReferenceCheckoutDialog(self.parent, self.model, current=lambda: self.current,
                                         bind=lambda item: self.session.update({item.document: item}),
                                         fixed_document=fixed, tr_text=self.lang.text)
        dialog.port.setValue(port)
        identity = self.fixture.base.document
        for key in ('provider', 'project', 'item'):
            if not dialog.fields[key].isReadOnly():
                dialog.fields[key].setText(getattr(identity, key))
        dialog.fields['token'].setText(credential)
        if 'filename' in dialog.fields:
            dialog.fields['filename'].setText('Выбранная копия.fcad')
        return dialog

    def test_explicit_read_then_keep_and_send_using_only_session_transport(self):
        token = token_urlsafe(32)
        with serve_loopback(self.fixture.service, token) as port:
            dialog = self.form(port, token)
            dialog.open()
            path = self.fixture.local / 'Выбранная копия.fcad'
            self.assertFalse(path.exists())
            self.assertFalse(self.session)
            self.assertFalse(dialog.keep_button.isEnabled())
            dialog.review_button.click()
            self.await_qt(dialog.keep_button.isEnabled)
            self.assertIn(self.fixture.base.version, dialog.status.text())
            self.assertFalse(path.exists())
            self.assertFalse(self.session)
            self.assertEqual(self.fixture.service.history(), (self.fixture.base,))
            dialog.keep_button.click()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
            self.assertEqual(dialog.fields['token'].text(), '')
            self.assertEqual(path.read_bytes(), self.fixture.original_data)
            self.assertNotIn(token, repr(self.session))
            self.assertNotIn(token.encode(), b''.join(p.read_bytes() for p in path.parent.iterdir() if p.is_file()))
            changed = self.fixture.save(path, 'Мой сохранённый результат')
            self.model.prepare_upload(self.model.review(path))
            send = CloudOfflineDialog(self.parent, self.model, path, current=lambda: True,
                                      tr_text=self.lang.text, transport_for=self.session.get)
            send.send_button.click()
            self.await_qt(lambda: send.worker is None)
            self.assertIn('подтверждена', send.review_text.text())
            self.assertEqual(self.fixture.service.head().data, changed)
            self.assertEqual(len(self.fixture.service.history()), 2)

    def test_cancel_changed_fields_or_bad_credential_never_keep_or_bind(self):
        token = token_urlsafe(32)
        with serve_loopback(self.fixture.service, token) as port:
            dialog = self.form(port, token)
            dialog.review_button.click()
            self.await_qt(dialog.keep_button.isEnabled)
            dialog.fields['filename'].setText('Позже.fcad')
            self.assertFalse(dialog.keep_button.isEnabled())
            dialog.confirm()
            self.assertFalse(self.session)
            self.assertFalse((self.fixture.local / 'Позже.fcad').exists())
            other = self.form(port, token_urlsafe(32))
            other.review_button.click()
            self.await_qt(lambda: other._worker is None)
            self.assertFalse(other.keep_button.isEnabled())
            self.assertFalse(self.session)
            self.assertFalse((self.fixture.local / 'Выбранная копия.fcad').exists())

    def test_bind_existing_document_keeps_exact_scope_and_does_not_create_new_copy(self):
        checkout = self.fixture.checkout()
        files = set(self.fixture.local.iterdir())
        token = token_urlsafe(32)
        with serve_loopback(self.fixture.service, token) as port:
            dialog = self.form(port, token, checkout.baseline.document)
            self.assertNotIn('filename', dialog.fields)
            self.assertTrue(dialog.fields['item'].isReadOnly())
            dialog.review_button.click()
            self.await_qt(dialog.keep_button.isEnabled)
            self.assertFalse(self.session)
            dialog.keep_button.click()
            self.assertEqual(set(self.fixture.local.iterdir()), files)
            self.assertEqual(self.model.checkout(checkout.local), checkout)
            panel = SimpleNamespace(project_offline=True, _session_cloud_transports=self.session,
                                    owner=SimpleNamespace())
            self.assertIsNone(ProjectDataPanel._transport_for_checkout(panel, checkout.baseline.document))
            panel.project_offline = False
            self.assertIs(ProjectDataPanel._transport_for_checkout(panel, checkout.baseline.document),
                          self.session[checkout.baseline.document])

    @skipUnless(shutil.which('openssl'), 'OpenSSL is needed for ephemeral test fixture certificates.')
    def test_explicit_https_checkout_and_send_against_a_verified_isolated_service(self):
        suite = tls_fixture.RevisionTLSTest()
        self.addCleanup(suite.doCleanups)
        suite.setUp()
        token = token_urlsafe(32)
        with serve_loopback(self.fixture.service, token, tls_context=suite.context) as port:
            with patch.dict(os.environ, SSL_CERT_FILE=str(suite.cert)):
                dialog = self.form(port, token)
                dialog.mode.setCurrentIndex(dialog.mode.findData('https'))
                self.assertEqual(dialog.fields['token'].text(), '')
                origin = f'https://localhost:{port}'
                dialog.origin.setText(origin)
                dialog.fields['token'].setText(token)
                dialog.review_button.click()
                self.await_qt(dialog.keep_button.isEnabled)
                self.assertIn(origin, dialog.status.text())
                self.assertNotIn(token, dialog.status.text())
                self.assertFalse(self.session)
                dialog.keep_button.click()
                self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
                path = self.fixture.local / 'Выбранная копия.fcad'
                self.assertEqual(path.read_bytes(), self.fixture.original_data)
                self.assertIsInstance(self.session[self.fixture.base.document], HTTPSRevisionTransport)
                changed = self.fixture.save(path, 'Через HTTPS')
                self.model.prepare_upload(self.model.review(path))
                send = CloudOfflineDialog(self.parent, self.model, path, current=lambda: True,
                                          tr_text=self.lang.text, transport_for=self.session.get)
                send.send_button.click()
                self.await_qt(lambda: send.worker is None)
                self.assertIn('подтверждена', send.review_text.text())
                self.assertEqual(self.fixture.service.head().data, changed)
                self.assertEqual(len(self.fixture.service.history()), 2)

    def test_invalid_https_never_falls_back_to_configured_loopback_port(self):
        token = token_urlsafe(32)
        with serve_loopback(self.fixture.service, token) as port:
            dialog = self.form(port, token)
            dialog.mode.setCurrentIndex(dialog.mode.findData('https'))
            dialog.origin.setText(f'http://127.0.0.1:{port}')
            dialog.fields['token'].setText(token)
            dialog.review_button.click()
            self.assertIsNone(dialog._worker)
            self.assertFalse(dialog.keep_button.isEnabled())
            self.assertFalse(self.session)
            self.assertFalse((self.fixture.local / 'Выбранная копия.fcad').exists())
            dialog.origin.setText('https://localhost:12345')
            self.assertEqual(dialog.fields['token'].text(), '')
