"""Interactive APS authorization for the Fusion Team desktop client."""
from base64 import urlsafe_b64encode
from collections.abc import Callable
from contextlib import closing, suppress
from hashlib import sha256
from http.client import HTTPSConnection
from http.server import BaseHTTPRequestHandler
import json
import re
from secrets import compare_digest, token_urlsafe
import socket
from socketserver import TCPServer
from threading import Event, Thread
from time import monotonic
from urllib.parse import parse_qs, quote, urlencode, urlsplit


REDIRECT_URI = 'http://127.0.0.1:43821/oauth/callback'
_APS = 'developer.api.autodesk.com'
_SCOPES = 'data:read data:write data:create'
_CALLBACK_TIMEOUT = 300
_TOKEN_TIMEOUT = 15
_POLL = .1
_MAX_RESPONSE = 64 * 1024


class OAuthError(Exception):
    """A sign-in failure that can be shown to the user."""


def _authorize_url(client_id, state, verifier):
    challenge = urlsafe_b64encode(sha256(verifier.encode('ascii')).digest()).rstrip(b'=')
    query = urlencode({
        'response_type': 'code', 'client_id': client_id, 'redirect_uri': REDIRECT_URI,
        'scope': _SCOPES, 'prompt': 'login', 'state': state, 'nonce': token_urlsafe(32),
        'code_challenge': challenge, 'code_challenge_method': 'S256',
    }, quote_via=quote)
    return f'https://{_APS}/authentication/v2/authorize?{query}'


class _Callback(BaseHTTPRequestHandler):
    def log_message(self, *_):
        # The request line contains the authorization code and state.
        pass

    def _reply(self, status, body):
        self.close_connection = True
        self.send_response_only(status)
        self.send_header('Content-Type', 'text/plain; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'none'")
        self.send_header('Connection', 'close')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_error(self, code, message=None, explain=None):
        # Never reflect malformed input, even on errors from the HTTP parser.
        self._reply(code, b'Invalid sign-in request.')

    def do_GET(self):
        if (self.headers.get_all('Host') != [self.server.redirect.netloc]
                or not self.requestline.startswith(f'GET {self.server.redirect.path}?')):
            return self.send_error(404)
        query = self.path.partition('?')[2]
        try:
            params = parse_qs(query, keep_blank_values=True, max_num_fields=16, errors='strict')
        except ValueError:
            return self.send_error(400)
        states = params.get('state', [])
        if (len(states) != 1 or not states[0].isascii()
                or not compare_digest(states[0], self.server.state)):
            # Ignore unrelated requests and callbacks from expired attempts.
            return self.send_error(400)

        codes = params.get('code', [])
        if 'error' in params or len(codes) != 1 or not re.fullmatch(r'[!-~]{1,4096}', codes[0]):
            self.server.code = ''
            return self._reply(400, b'Access was not granted. Return to FluentCAD.')
        self.server.code = codes[0]
        self._reply(200, b'Return to FluentCAD to finish signing in. You can close this tab.')


class _Loopback(TCPServer):
    # Windows SO_REUSEADDR can let a second listener bind to the same port.
    allow_reuse_address = not hasattr(socket, 'SO_EXCLUSIVEADDRUSE')
    timeout = _POLL

    def __init__(self, state):
        self.redirect = urlsplit(REDIRECT_URI)
        self.state = state
        self.code = None
        self.done = Event()
        self.active = None
        super().__init__(('127.0.0.1', self.redirect.port), _Callback)
        self.socket.settimeout(_POLL)

    def server_bind(self):
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def finish_request(self, request, client_address):
        self.active = request
        request.settimeout(.2)
        if not self.done.is_set():
            super().finish_request(request, client_address)

    def handle_error(self, request, client_address):
        # A browser can disconnect mid-request. Suppress socketserver tracebacks.
        pass

    def listen(self):
        while self.code is None and not self.done.is_set():
            self.handle_request()
        self.done.set()


def _interrupt(active):
    # Stop TCP traffic, leaving the owning thread to clean up its TLS state.
    if active is not None:
        with suppress(OSError):
            socket.socket.shutdown(active, socket.SHUT_RDWR)


def _check_cancelled(cancelled):
    try:
        stopped = cancelled()
    except Exception:
        raise OAuthError('Could not check the Autodesk sign-in status.') from None
    if stopped:
        raise OAuthError('Autodesk sign-in was cancelled.')


def _wait(done, cancelled, timeout):
    deadline = monotonic() + timeout
    while True:
        _check_cancelled(cancelled)
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise OAuthError('Autodesk sign-in timed out. Please try again.')
        if done.wait(min(remaining, _POLL)):
            _check_cancelled(cancelled)
            return


def _authorization_code(url, state, open_browser, cancelled):
    try:
        server = _Loopback(state)
    except OSError:
        raise OAuthError('Cannot open the local sign-in port. Close other sign-in windows and retry.') from None
    with server:
        listener = Thread(target=server.listen, daemon=True)
        listener.start()
        try:
            try:
                open_browser(url)
            except Exception:
                raise OAuthError('Could not open the browser for Autodesk sign-in.') from None
            _wait(server.done, cancelled, _CALLBACK_TIMEOUT)
        finally:
            if not server.done.is_set():
                server.done.set()
                _interrupt(server.active)
            listener.join()
    if not server.code:
        raise OAuthError('Autodesk did not grant access to Fusion Team.')
    return server.code


def _exchange(connection, client_id, verifier, code):
    form = urlencode({
        'grant_type': 'authorization_code', 'client_id': client_id, 'code_verifier': verifier,
        'code': code, 'redirect_uri': REDIRECT_URI,
    }).encode('ascii')
    headers = {'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'}
    connection.request('POST', '/authentication/v2/token', form, headers)
    with connection.getresponse() as response:
        if response.status != 200:
            return None
        raw = response.read(_MAX_RESPONSE + 1)
    if len(raw) > _MAX_RESPONSE:
        return None
    data = json.loads(raw)
    if not isinstance(data, dict) or 'error' in data or str(data.get('token_type')).lower() != 'bearer':
        return None
    token = data.get('access_token')
    if isinstance(token, str) and re.fullmatch(r'[A-Za-z0-9._~+/-]+=*', token):
        return token
    return None


def login(client_id: str, open_browser: Callable[[str], None], cancelled: Callable[[], bool]) -> str:
    """Run on a worker thread. Both callbacks run on that same thread."""
    client_id = client_id.strip() if isinstance(client_id, str) else ''
    if not re.fullmatch(r'[A-Za-z0-9._~-]{1,256}', client_id):
        raise OAuthError('Enter the Client ID of an Autodesk Platform Services desktop app.')
    _check_cancelled(cancelled)
    state, verifier = token_urlsafe(32), token_urlsafe(64)
    url = _authorize_url(client_id, state, verifier)
    code = _authorization_code(url, state, open_browser, cancelled)
    _check_cancelled(cancelled)

    # Keep cancellation responsive during DNS, TLS and response reads as well.
    done = Event()
    active = token = None

    def request_token():
        nonlocal active, token
        try:
            # Direct, verified HTTPS. Never forward the form through a redirect.
            with closing(HTTPSConnection(_APS, timeout=_TOKEN_TIMEOUT)) as connection:
                connection.set_debuglevel(0)
                connection.connect()
                active = connection.sock
                if not done.is_set():
                    token = _exchange(connection, client_id, verifier, code)
        except Exception:
            # Never propagate transport errors or response text to the UI or logs.
            pass
        finally:
            done.set()

    Thread(target=request_token, daemon=True).start()
    try:
        _wait(done, cancelled, _TOKEN_TIMEOUT)
    finally:
        if not done.is_set():
            done.set()
            _interrupt(active)
    if token is None:
        raise OAuthError('Could not obtain an Autodesk access token. Check the APS app settings and connection.')
    return token
