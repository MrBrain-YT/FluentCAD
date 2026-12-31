"""APS authorization and token renewal for the Fusion Team desktop client."""
from base64 import urlsafe_b64encode
from collections.abc import Callable
from contextlib import closing, suppress
from dataclasses import dataclass, field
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


class InvalidGrant(OAuthError):
    """APS explicitly rejected the refresh grant. Sign in again."""


@dataclass(frozen=True)
class Tokens:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_in: int


def _client_id(value):
    value = value.strip() if isinstance(value, str) else ''
    if not re.fullmatch(r'[A-Za-z0-9._~-]{1,256}', value):
        raise OAuthError('Enter the Client ID of an Autodesk Platform Services desktop app.')
    return value


def _authorize_url(client_id, state, verifier):
    challenge = urlsafe_b64encode(sha256(verifier.encode('ascii')).digest()).rstrip(b'=')
    query = urlencode({
        'response_type': 'code', 'client_id': client_id, 'redirect_uri': REDIRECT_URI,
        'scope': _SCOPES, 'state': state, 'nonce': token_urlsafe(32),
        'code_challenge': challenge, 'code_challenge_method': 'S256',
    }, quote_via=quote)
    return f'https://{_APS}/authentication/v2/authorize?{query}'


class _Callback(BaseHTTPRequestHandler):
    def log_message(self, *_):
        # The request line contains the authorization code and state.
        pass

    def _reply(self, status, body, *, style_nonce=None):
        self.close_connection = True
        self.send_response_only(status)
        content = 'text/html' if style_nonce else 'text/plain'
        self.send_header('Content-Type', content + '; charset=utf-8')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        policy = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        if style_nonce:
            policy += f"; style-src 'nonce-{style_nonce}'"
        self.send_header('Content-Security-Policy', policy)
        self.send_header('Connection', 'close')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_error(self, code, message=None, explain=None):
        # Never reflect malformed input, even on errors from the HTTP parser.
        self._reply(code, b'Invalid sign-in request.')

    def _return_to_app(self, granted):
        # This page precedes the token exchange. Never reflect callback parameters
        # or claim that the desktop app has already established the session.
        russian = self.headers.get('Accept-Language', '').lower().startswith('ru')
        if granted:
            title = 'Вернитесь в FluentCAD' if russian else 'Return to FluentCAD'
            detail = ('Вход завершится в приложении. Эту вкладку можно закрыть.' if russian else
                      'Sign-in will finish in the app. You can close this tab.')
        else:
            title = 'Доступ не предоставлен' if russian else 'Access was not granted'
            detail = ('Вернитесь в FluentCAD, чтобы повторить вход.' if russian else
                      'Return to FluentCAD to try signing in again.')
        nonce = token_urlsafe(24)
        page = f"""<!doctype html><html lang="{'ru' if russian else 'en'}">
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>FluentCAD · Fusion Team</title><style nonce="{nonce}">
body {{ margin:0; display:grid; min-height:100vh; place-items:center; background:#182331;
       color:#eff6fc; font:16px/1.5 system-ui,sans-serif }}
main {{ max-width:32rem; margin:1.5rem; border-top:3px solid #65bcee; padding:2rem;
       background:#223244; border-radius:4px }}
strong {{ color:#90cffe }} h1 {{ font-size:1.6rem; margin:1.3rem 0 .4rem }}
p {{ color:#cfdeed; margin:0 }}
</style><main><strong>FluentCAD · Fusion Team</strong><h1>{title}</h1><p>{detail}</p></main></html>"""
        self._reply(200 if granted else 400, page.encode('utf-8'), style_nonce=nonce)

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
            return self._return_to_app(False)
        self.server.code = codes[0]
        self._return_to_app(True)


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


def _unique_fields(pairs):
    # Never discard a saved session based on an ambiguous error response.
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError('Duplicate OAuth response field.')
    return data


def _reject_nonfinite(_):
    # Python's JSON decoder accepts NaN and Infinity by default.
    raise ValueError('Invalid number in OAuth response.')


def _exchange(connection, fields):
    form = urlencode(fields).encode('ascii')
    headers = {'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'}
    connection.request('POST', '/authentication/v2/token', form, headers)
    with connection.getresponse() as response:
        status = response.status
        if status != 200 and not (status == 400 and fields['grant_type'] == 'refresh_token'):
            return None, None
        raw = response.read(_MAX_RESPONSE + 1)
    if len(raw) > _MAX_RESPONSE:
        return None, None
    return status, json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_fields,
                              parse_constant=_reject_nonfinite)


def _valid_refresh_token(value):
    # APS refresh tokens are opaque, not necessarily Bearer tokens or JWTs.
    return (isinstance(value, str) and len(value) <= _MAX_RESPONSE
            and re.fullmatch(r'[!-~]+', value) is not None)


def _parse_tokens(status, data, fields):
    if not isinstance(data, dict):
        return None
    if (status == 400 and fields['grant_type'] == 'refresh_token'
            and data.get('error') == 'invalid_grant'
            and 'access_token' not in data and 'refresh_token' not in data):
        raise InvalidGrant('Autodesk rejected the saved sign-in. Please sign in again.')
    token_type = data.get('token_type')
    if status != 200 or 'error' in data or not isinstance(token_type, str) or token_type.lower() != 'bearer':
        return None
    access = data.get('access_token')
    if not isinstance(access, str) or not re.fullmatch(r'[A-Za-z0-9._~+/-]+=*', access):
        return None
    refresh_token = data.get('refresh_token', '')
    if refresh_token != '' and not _valid_refresh_token(refresh_token):
        return None
    expires_in = data.get('expires_in', 3600)
    if type(expires_in) is not int or expires_in <= 0:
        return None
    return Tokens(access, refresh_token or fields.get('refresh_token', ''), expires_in)


def _request_tokens(fields, cancelled) -> Tokens:
    _check_cancelled(cancelled)
    # Keep cancellation responsive during DNS, TLS and response reads as well.
    done = Event()
    active = status = data = None

    def request_token():
        nonlocal active, status, data
        try:
            # Direct, verified HTTPS. Never forward the form through a redirect.
            with closing(HTTPSConnection(_APS, timeout=_TOKEN_TIMEOUT)) as connection:
                connection.set_debuglevel(0)
                connection.connect()
                active = connection.sock
                if not done.is_set():
                    status, data = _exchange(connection, fields)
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
    tokens = _parse_tokens(status, data, fields)
    if tokens is None:
        raise OAuthError('Could not obtain an Autodesk access token. Check the APS app settings and connection.')
    return tokens


def login_tokens(client_id: str, open_browser: Callable[[str], None], cancelled: Callable[[], bool]) -> Tokens:
    """Run on a worker thread. Both callbacks run on that same thread."""
    client_id = _client_id(client_id)
    _check_cancelled(cancelled)
    state, verifier = token_urlsafe(32), token_urlsafe(64)
    url = _authorize_url(client_id, state, verifier)
    code = _authorization_code(url, state, open_browser, cancelled)
    return _request_tokens({
        'grant_type': 'authorization_code', 'client_id': client_id, 'code_verifier': verifier,
        'code': code, 'redirect_uri': REDIRECT_URI,
    }, cancelled)


def login(client_id: str, open_browser: Callable[[str], None], cancelled: Callable[[], bool]) -> str:
    """Compatibility entry point for callers that only need the access token."""
    return login_tokens(client_id, open_browser, cancelled).access_token


def refresh(client_id: str, refresh_token: str, cancelled: Callable[[], bool]) -> Tokens:
    """Renew without a browser. Use the returned refresh token for the next renewal."""
    client_id = _client_id(client_id)
    if not _valid_refresh_token(refresh_token):
        raise OAuthError('Invalid Autodesk refresh token.')
    return _request_tokens({
        'grant_type': 'refresh_token', 'client_id': client_id, 'refresh_token': refresh_token,
    }, cancelled)
