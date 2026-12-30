"""Scoped wire adapters for the reference revision service.

The development listener is loopback-only. A separately configured HTTPS
origin can use the same verified request and receipt contract. Credentials
are injected by the caller and never written to the offline store or logs.
"""
from contextlib import contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
from hmac import compare_digest
from http.client import HTTPConnection, HTTPSConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
import json
import re
import ssl
from threading import Thread
from urllib.parse import urlsplit

from UI.model.offline_sync_queue import CloudDocument, CloudRevision, SyncConflict, SyncReceipt
from UI.model.portable_project import MAX_PROJECT_BYTES
from UI.model.reference_revision_store import BoundRevisionTransport, RevisionRecord


_HOST = '127.0.0.1'
_BASE = '/fluentcad/revisions/v1'
_HEAD = _BASE + '/head'
_REVISION = _BASE + '/version/'
_COMMIT = _BASE + '/commit'
_ID = re.compile(r'[0-9a-f]{32}', re.ASCII)
_HASH = re.compile(r'[0-9a-f]{64}', re.ASCII)
_TOKEN = re.compile(r'[A-Za-z0-9_-]{32,128}', re.ASCII)
_LENGTH = re.compile(r'[0-9]{1,9}', re.ASCII)
_TIMEOUT = 5
_WRONG = 'The revision service returned an unexpected response.'


def _token(value):
    if not isinstance(value, str) or not _TOKEN.fullmatch(value):
        raise ValueError('A scoped reference-service credential is required.')
    return 'Bearer ' + value


def _scope(document):
    raw = json.dumps((document.provider, document.project, document.item), ensure_ascii=True,
                     separators=(',', ':')).encode('ascii')
    return sha256(raw).hexdigest()


def _single(headers, key, pattern):
    values = headers.get_all(key) or ()
    if len(values) != 1 or not pattern.fullmatch(values[0]):
        raise ValueError(_WRONG)
    return values[0]


def _length(headers, maximum):
    if headers.get_all('Transfer-Encoding') or headers.get_all('Content-Encoding'):
        raise ValueError(_WRONG)
    size = int(_single(headers, 'Content-Length', _LENGTH))
    if size > maximum:
        raise ValueError(_WRONG)
    return size


def _read(stream, headers, maximum):
    size = _length(headers, maximum)
    data = stream.read(size)
    if len(data) != size:
        raise ConnectionError('The complete revision service response was not received.')
    return data


class _RevisionWire:
    __slots__ = ()

    def _exchange(self, method, path, body=None, headers=None, *, operation=None, version=None):
        request_headers = dict(headers or ())
        expected = _scope(self.document)
        request_headers.update(Authorization=_token(self.token), Connection='close')
        request_headers['X-FluentCAD-Scope'] = expected
        connection = self._connection()
        try:
            connection.request(method, path, body=body, headers=request_headers)
            with connection.getresponse() as response:
                if response.status == 403:
                    raise PermissionError('The reference service did not authorize this document.')
                statuses = (200, 409) if operation is not None else (200,)
                if (response.status not in statuses
                        or _single(response.headers, 'X-FluentCAD-Scope', _HASH) != expected):
                    raise ValueError(_WRONG)
                if operation is not None and _single(response.headers, 'X-FluentCAD-Operation', _ID) != operation:
                    raise ValueError(_WRONG)
                identifier = _single(response.headers, 'X-FluentCAD-Version', _ID)
                digest = _single(response.headers, 'X-FluentCAD-Digest', _HASH)
                revision = CloudRevision(self.document, identifier, digest)
                data = _read(response, response.headers, 0 if operation is not None else MAX_PROJECT_BYTES)
                if response.status == 409:
                    raise SyncConflict('The reviewed cloud revision did not match the service.',
                                       actual=revision, operation=operation)
                if operation is not None:
                    if digest != request_headers['X-FluentCAD-Digest'] or identifier == version:
                        raise ValueError(_WRONG)
                    return SyncReceipt(operation, revision)
                if ((version is not None and identifier != version) or not data
                        or sha256(data).hexdigest() != digest):
                    raise ValueError(_WRONG)
                return RevisionRecord(revision, data)
        finally:
            connection.close()

    def head(self):
        return self._exchange('GET', _HEAD)

    def read_version(self, version):
        if not isinstance(version, str) or not _ID.fullmatch(version):
            raise ValueError('An exact reference-service revision is required.')
        return self._exchange('GET', _REVISION + version, version=version)

    def commit(self, baseline, operation, data, digest):
        if (not isinstance(baseline, CloudRevision) or baseline.document != self.document
                or not _ID.fullmatch(baseline.version) or not isinstance(operation, str)
                or not _ID.fullmatch(operation) or type(data) is not bytes
                or not 0 < len(data) <= MAX_PROJECT_BYTES or sha256(data).hexdigest() != digest):
            raise ValueError('Choose the exact sealed request for this document.')
        headers = {'Content-Type': 'application/octet-stream',
                   'X-FluentCAD-Operation': operation, 'X-FluentCAD-Version': baseline.version,
                   'X-FluentCAD-Baseline-Digest': baseline.digest, 'X-FluentCAD-Digest': digest}
        return self._exchange('POST', _COMMIT, data, headers, operation=operation, version=baseline.version)


@dataclass(frozen=True, slots=True)
class LoopbackRevisionTransport(_RevisionWire):
    port: int
    document: CloudDocument
    token: str = field(repr=False)

    def __post_init__(self):
        if type(self.port) is not int or not 1 <= self.port <= 65535 or not isinstance(self.document, CloudDocument):
            raise ValueError('Choose an explicit loopback service port and document.')
        _token(self.token)

    def _connection(self):
        return HTTPConnection(_HOST, self.port, timeout=_TIMEOUT)


_DNS_LABEL = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', re.ASCII)


def _https_origin(value):
    fail = 'Enter an HTTPS origin without user information, path, query or fragment.'
    if (not isinstance(value, str) or not 1 <= len(value) <= 512
            or not value.isascii() or any(c.isspace() or not c.isprintable() for c in value)
            or any(c in value for c in '\\?#%@')):
        raise ValueError(fail)
    parsed = urlsplit(value)
    host = parsed.hostname
    port = parsed.port
    if (parsed.scheme != 'https' or host is None or parsed.path not in ('', '/')
            or parsed.netloc.endswith(':') or (port is not None and not 1 <= port <= 65535)):
        raise ValueError(fail)
    try:
        ip_address(host)
    except ValueError:
        if len(host) > 253 or not all(_DNS_LABEL.fullmatch(label) for label in host.split('.')):
            raise ValueError(fail) from None
    authority = f'[{host}]' if ':' in host else host
    if port is not None:
        authority += f':{port}'
    if parsed.netloc.lower() != authority:
        raise ValueError(fail)
    return host, port if port is not None else 443


@dataclass(frozen=True, slots=True)
class HTTPSRevisionTransport(_RevisionWire):
    origin: str
    document: CloudDocument
    token: str = field(repr=False)

    def __post_init__(self):
        _https_origin(self.origin)
        if not isinstance(self.document, CloudDocument):
            raise ValueError('Choose an exact cloud document.')
        _token(self.token)

    def _connection(self):
        host, port = _https_origin(self.origin)
        context = ssl.create_default_context(ssl.Purpose.SERVER_AUTH)
        return HTTPSConnection(host, port, timeout=_TIMEOUT, context=context)



def _handler(bound, credential):
    expected = _scope(bound.document)

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(_TIMEOUT)
            super().setup()

        def log_message(self, *_):
            pass

        def _respond(self, status, *, data=b'', revision=None, operation=None):
            self.close_connection = True
            self.send_response(status)
            self.send_header('Connection', 'close')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(data)))
            if revision is not None:
                self.send_header('X-FluentCAD-Scope', expected)
                self.send_header('X-FluentCAD-Version', revision.version)
                self.send_header('X-FluentCAD-Digest', revision.digest)
            if operation is not None:
                self.send_header('X-FluentCAD-Operation', operation)
            self.end_headers()
            if data:
                self.wfile.write(data)

        def _authorized(self):
            values = self.headers.get_all('Authorization') or ()
            scopes = self.headers.get_all('X-FluentCAD-Scope') or ()
            if (len(values) != 1 or not values[0].isascii() or not compare_digest(values[0], credential)
                    or scopes != [expected]):
                self._respond(403)
                return False
            return True

        def do_GET(self):
            if not self._authorized():
                return
            try:
                if self.path == _HEAD:
                    read = bound.head()
                elif self.path.startswith(_REVISION) and _ID.fullmatch(self.path[len(_REVISION):]):
                    read = bound.read_version(self.path[len(_REVISION):])
                else:
                    self._respond(404)
                    return
            except ValueError:
                self._respond(404)
                return
            self._respond(200, data=read.data, revision=read.revision)

        def do_POST(self):
            if not self._authorized():
                return
            if self.path != _COMMIT:
                self._respond(404)
                return
            try:
                operation = _single(self.headers, 'X-FluentCAD-Operation', _ID)
                version = _single(self.headers, 'X-FluentCAD-Version', _ID)
                baseline_digest = _single(self.headers, 'X-FluentCAD-Baseline-Digest', _HASH)
                digest = _single(self.headers, 'X-FluentCAD-Digest', _HASH)
                if self.headers.get_all('Content-Type') != ['application/octet-stream']:
                    raise ValueError(_WRONG)
                data = _read(self.rfile, self.headers, MAX_PROJECT_BYTES)
                baseline = CloudRevision(bound.document, version, baseline_digest)
                result = bound.commit(baseline, operation, data, digest)
            except SyncConflict as error:
                self._respond(409, revision=error.actual, operation=error.operation)
                return
            except (ValueError, ConnectionError):
                self._respond(400)
                return
            self._respond(200, revision=result.revision, operation=result.operation)

    return Handler


@contextmanager
def serve_loopback(bound, token, *, tls_context=None):
    """Serve one explicitly scoped development document on an ephemeral port."""
    if not isinstance(bound, BoundRevisionTransport):
        raise TypeError('An explicitly bound revision store is required.')
    with _serve_local_handler(_handler(bound, _token(token)), tls_context) as port:
        yield port


@contextmanager
def _serve_local_handler(handler, tls_context):
    if tls_context is not None and (not isinstance(tls_context, ssl.SSLContext)
                                    or tls_context.protocol != ssl.PROTOCOL_TLS_SERVER):
        raise ValueError('A server TLS context is required for the local test listener.')
    with ThreadingHTTPServer((_HOST, 0), handler) as server:
        if tls_context is not None:
            server.socket = tls_context.wrap_socket(server.socket, server_side=True,
                                                    do_handshake_on_connect=False)
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
        thread.start()
        try:
            yield server.server_address[1]
        finally:
            server.shutdown()
            thread.join()
