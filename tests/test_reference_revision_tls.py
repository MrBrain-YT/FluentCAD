"""Standard TLS verification over an isolated local CA and listener."""
from pathlib import Path
from secrets import token_urlsafe
import os
import shutil
import ssl
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

from UI.model.reference_revision_http import HTTPSRevisionTransport, _https_origin, serve_loopback
from UI.model.reference_revision_store import ReferenceRevisionStore
from test_reference_revision_http import digest


class HTTPSOriginTest(TestCase):
    def test_strict_origin_validation(self):
        for value in (None, '', 'http://example.test', 'https://user@example.test', 'https://a.test/p',
                      'https://a.test?redirect', 'https://a.test#frag', 'https://a.test:0',
                      'https://a.test:65536', 'https://a.test:', 'https://[::1]other',
                      'https://a%2etest', ' https://a.test', 'https://a.test\\foo', 'https://-a.test',
                      'https://example.test..', 'https://example.test:0443'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                _https_origin(value)
        self.assertEqual(_https_origin('https://Example.Test/'), ('example.test', 443))
        self.assertEqual(_https_origin('https://[::1]:444'), ('::1', 444))


def local_tls_fixture(root, *, include_loopback_ip=False):
    cert, key = root / 'fixture.pem', root / 'fixture.key'
    # Keep the default DNS-only certificate for the wrong-host tests.
    names = 'DNS:localhost,IP:127.0.0.1' if include_loopback_ip else 'DNS:localhost'
    subprocess.run(
        ['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
         '-keyout', str(key), '-out', str(cert), '-days', '1',
         '-subj', '/CN=localhost', '-addext', f'subjectAltName={names}',
         '-addext', 'extendedKeyUsage=serverAuth'],
        check=True, capture_output=True, timeout=20)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key)
    return cert, context


@skipUnless(shutil.which('openssl'), 'OpenSSL CLI is required for generating ephemeral TLS fixture keys')
class RevisionTLSTest(TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.cert, self.context = local_tls_fixture(self.root)
        store = ReferenceRevisionStore(self.root / 'references.sqlite')
        self.original = b'baseline fixture'
        self.base = store.create_document('project-a', 'document-a', self.original)
        self.bound = store.bind(self.base.document)
        self.token = token_urlsafe(32)

    def test_local_tls_round_trip_validates_certificate_hostname_and_scope(self):
        with serve_loopback(self.bound, self.token, tls_context=self.context) as port:
            with patch.dict(os.environ, SSL_CERT_FILE=str(self.cert)):
                client = HTTPSRevisionTransport(f'https://localhost:{port}', self.base.document, self.token)
                self.assertEqual(client.head().revision, self.base)
                new = b'scoped HTTPS save'
                receipt = client.commit(self.base, uuid4().hex, new, digest(new))
                self.assertEqual(client.read_version(receipt.revision.version).data, new)
                self.assertEqual(client.read_version(self.base.version).data, self.original)
                incorrect_host = HTTPSRevisionTransport(f'https://127.0.0.1:{port}', self.base.document, self.token)
                with self.assertRaises(ssl.SSLCertVerificationError):
                    incorrect_host.commit(receipt.revision, uuid4().hex, new, digest(new))
        self.assertEqual(self.bound.history(), (self.base, receipt.revision))

    def test_unknown_ca_does_not_send_bytes_and_plain_endpoint_is_not_a_fallback(self):
        new = b'must not be sent'
        with serve_loopback(self.bound, self.token, tls_context=self.context) as port:
            client = HTTPSRevisionTransport(f'https://localhost:{port}', self.base.document, self.token)
            with self.assertRaises(ssl.SSLCertVerificationError):
                client.commit(self.base, uuid4().hex, new, digest(new))
        with serve_loopback(self.bound, self.token) as port:
            client = HTTPSRevisionTransport(f'https://localhost:{port}', self.base.document, self.token)
            with self.assertRaises(ssl.SSLError):
                client.commit(self.base, uuid4().hex, new, digest(new))
        self.assertEqual(self.bound.history(), (self.base,))
