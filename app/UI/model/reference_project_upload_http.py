"""TLS-only new-file wire contract for the development reference service."""
from base64 import b64decode, b64encode
from contextlib import contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
from hmac import compare_digest
from http.client import HTTPSConnection
from http.server import BaseHTTPRequestHandler
import json
import re
import ssl

from UI.model.offline_sync_queue import CloudDocument, CloudRevision
from UI.model.portable_project import MAX_PROJECT_BYTES
from UI.model.reference_project_upload import (
    ProjectUploadNameConflict, ProjectUploadReceipt, ProjectUploadReview,
    ProjectUploadScope, SealedProjectUpload, upload_name_key,
)
from UI.model.reference_revision_http import (
    _HASH, _ID, _TIMEOUT, _https_origin, _read, _serve_local_handler, _single, _token,
)
from UI.model.reference_revision_store import BoundProjectUpload


_PATH = '/fluentcad/project-uploads/v1/create'
_NAME = re.compile(r'[A-Za-z0-9+/=]{4,800}', re.ASCII)
_ITEM = re.compile(r'item:[0-9a-f]{32}', re.ASCII)
_SCOPE_HEADER = 'X-FluentCAD-Create-Scope'
_OPERATION_HEADER = 'X-FluentCAD-Operation'
_NAME_HEADER = 'X-FluentCAD-Item-Name'
_DIGEST_HEADER = 'X-FluentCAD-Digest'
_ITEM_HEADER = 'X-FluentCAD-Item'
_VERSION_HEADER = 'X-FluentCAD-Version'
_WRONG = 'The project creation service returned an unexpected response.'


def _scope(scope):
    identity = (_PATH, scope.provider, scope.project)
    raw = json.dumps(identity, ensure_ascii=True, separators=(',', ':')).encode('ascii')
    return sha256(raw).hexdigest()


def _encode_name(name):
    upload_name_key(name)
    return b64encode(name.encode('utf-8')).decode('ascii')


def _decode_name(value):
    name = b64decode(value, validate=True).decode('utf-8')
    if _encode_name(name) != value:
        raise ValueError('The new item name is not canonical on the wire.')
    return name


@dataclass(frozen=True, slots=True)
class HTTPSProjectUpload:
    origin: str
    scope: ProjectUploadScope
    token: str = field(repr=False)

    def __post_init__(self):
        _https_origin(self.origin)
        if not isinstance(self.scope, ProjectUploadScope):
            raise ValueError('Choose an exact new-file destination project.')
        _token(self.token)

    def create(self, sealed):
        if (not isinstance(sealed, SealedProjectUpload) or not isinstance(sealed.review, ProjectUploadReview)
                or sealed.review.scope != self.scope or not isinstance(sealed.operation, str)
                or not _ID.fullmatch(sealed.operation) or type(sealed.payload) is not bytes
                or not 0 < len(sealed.payload) <= MAX_PROJECT_BYTES or len(sealed.payload) != sealed.review.size
                or sha256(sealed.payload).hexdigest() != sealed.review.digest):
            raise ValueError('Choose the exact reviewed and sealed new-file request.')
        expected = {
            _SCOPE_HEADER: _scope(self.scope),
            _OPERATION_HEADER: sealed.operation,
            _NAME_HEADER: _encode_name(sealed.review.name),
            _DIGEST_HEADER: sealed.review.digest,
        }
        host, port = _https_origin(self.origin)
        context = ssl.create_default_context(ssl.Purpose.SERVER_AUTH)
        connection = HTTPSConnection(host, port, timeout=_TIMEOUT, context=context)
        try:
            headers = dict(expected, Authorization=_token(self.token), Connection='close')
            headers['Content-Type'] = 'application/octet-stream'
            connection.request('POST', _PATH, body=sealed.payload, headers=headers)
            with connection.getresponse() as response:
                if response.status == 403:
                    raise PermissionError('The reference service did not authorize new files in this project.')
                if response.status not in (201, 409):
                    raise ValueError(_WRONG)
                for key, pattern in ((_SCOPE_HEADER, _HASH), (_OPERATION_HEADER, _ID),
                                     (_NAME_HEADER, _NAME), (_DIGEST_HEADER, _HASH)):
                    if _single(response.headers, key, pattern) != expected[key]:
                        raise ValueError(_WRONG)
                _read(response, response.headers, 0)
                if response.status == 409:
                    if response.headers.get_all(_ITEM_HEADER) or response.headers.get_all(_VERSION_HEADER):
                        raise ValueError(_WRONG)
                    raise ProjectUploadNameConflict('This name is already in use in the selected project.')
                item = _single(response.headers, _ITEM_HEADER, _ITEM)
                version = _single(response.headers, _VERSION_HEADER, _ID)
                document = CloudDocument(self.scope.provider, self.scope.project, item)
                first = CloudRevision(document, version, sealed.review.digest)
                return ProjectUploadReceipt(sealed.operation, self.scope, sealed.review.name, first)
        finally:
            connection.close()


def _upload_handler(bound, credential):
    expected_scope = _scope(bound.scope)

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(_TIMEOUT)
            super().setup()

        def log_message(self, *_):
            pass

        def _respond(self, status, headers=()):
            self.close_connection = True
            self.send_response(status)
            self.send_header('Connection', 'close')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', '0')
            for key, value in headers:
                self.send_header(key, value)
            self.end_headers()

        def do_POST(self):
            tokens = self.headers.get_all('Authorization') or ()
            if (len(tokens) != 1 or not tokens[0].isascii() or not compare_digest(tokens[0], credential)
                    or self.headers.get_all(_SCOPE_HEADER) != [expected_scope]):
                self._respond(403)
                return
            if self.path != _PATH:
                self._respond(404)
                return
            try:
                operation = _single(self.headers, _OPERATION_HEADER, _ID)
                wire_name = _single(self.headers, _NAME_HEADER, _NAME)
                name = _decode_name(wire_name)
                digest = _single(self.headers, _DIGEST_HEADER, _HASH)
                if self.headers.get_all('Content-Type') != ['application/octet-stream']:
                    raise ValueError(_WRONG)
                body = _read(self.rfile, self.headers, MAX_PROJECT_BYTES)
                echo = [(_SCOPE_HEADER, expected_scope), (_OPERATION_HEADER, operation),
                        (_NAME_HEADER, wire_name), (_DIGEST_HEADER, digest)]
                result = bound.submit(operation, name, body, digest)
            except ProjectUploadNameConflict:
                self._respond(409, echo)
                return
            except (ValueError, ConnectionError):
                self._respond(400)
                return
            self._respond(201, echo + [(_ITEM_HEADER, result.first_revision.document.item),
                                       (_VERSION_HEADER, result.first_revision.version)])

    return Handler


@contextmanager
def serve_project_upload_loopback(bound, token, *, tls_context):
    """Serve one project create grant on localhost, never a document-version grant."""
    if not isinstance(bound, BoundProjectUpload):
        raise TypeError('An explicitly bound new-file project grant is required.')
    if tls_context is None:
        raise ValueError('New-file project uploads require TLS.')
    with _serve_local_handler(_upload_handler(bound, _token(token)), tls_context) as port:
        yield port
