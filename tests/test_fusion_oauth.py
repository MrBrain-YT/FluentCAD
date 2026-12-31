"""Use a real loopback browser redirect and an entirely simulated APS connection."""
from base64 import urlsafe_b64encode
from contextlib import closing, redirect_stderr, redirect_stdout
from hashlib import sha256
from http.client import HTTPConnection
from io import StringIO
import json
import socket
from threading import Event, get_ident
from time import monotonic
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlencode, urlsplit

from UI.model import fusion_oauth as oauth


_SUCCESS = (b'{"token_type":"Bearer","access_token":"fake.access-token",'
            b'"refresh_token":"fake.refresh","expires_in":3599}')
_REFRESH = 'private+refresh/=&#%'
_INVALID_GRANT = b'{"error":"invalid_grant","error_description":"private"}'


class FusionOAuthTest(TestCase):
    def setUp(self):
        # Keep tests independent of another FluentCAD instance using the registered port.
        original = urlsplit(oauth.REDIRECT_URI)
        self.assertEqual(original.hostname, '127.0.0.1')
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            self.address = sock.getsockname()
        self.redirect = original._replace(netloc='%s:%d' % self.address)
        self.enterContext(patch.object(oauth, 'REDIRECT_URI', self.redirect.geturl()))
        self.enterContext(patch.object(oauth, '_CALLBACK_TIMEOUT', 2))
        self.https = self.enterContext(patch.object(oauth, 'HTTPSConnection'))
        self.connection = self.https.return_value
        self.response = self.connection.getresponse.return_value.__enter__.return_value
        self.response.status = 200
        self.response.read.return_value = _SUCCESS
        self.output = StringIO()
        self.enterContext(redirect_stderr(self.output))
        self.enterContext(redirect_stdout(self.output))
        self.replies = []

    def request(self, params, *, method='GET', path=None, host=None, language=None):
        headers = {} if host is None else {'Host': host}
        if language:
            headers['Accept-Language'] = language
        target = (path or self.redirect.path) + '?' + urlencode(params, doseq=True)
        with closing(HTTPConnection(*self.address, timeout=2)) as browser:
            browser.request(method, target, headers=headers)
            with browser.getresponse() as reply:
                self.replies.append((reply.status, reply.headers, reply.read()))

    def approve(self, url):
        self.url = urlsplit(url)
        self.params = parse_qs(self.url.query)
        self.request({'state': self.params['state'], 'code': 'private+code/='})

    def login(self, browser=None, cancelled=lambda: False):
        return oauth.login('desktop-id', browser or self.approve, cancelled)

    def refresh(self, cancelled=lambda: False):
        return oauth.refresh('desktop-id', _REFRESH, cancelled)

    def assert_port_released(self):
        with socket.socket() as sock:
            if not hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(self.address)

    def test_public_client_pkce_and_minimal_scopes(self):
        caller_threads = []

        def browser(url):
            caller_threads.append(get_ident())
            self.approve(url)

        def cancelled():
            caller_threads.append(get_ident())
            return False

        tokens = oauth.login_tokens('desktop-id', browser, cancelled)
        self.assertEqual(tokens, oauth.Tokens('fake.access-token', 'fake.refresh', 3599))
        self.assertNotIn('fake.', repr(tokens))
        self.assertEqual(set(caller_threads), {get_ident()})
        self.assertEqual(self.url._replace(query='').geturl(),
                         'https://developer.api.autodesk.com/authentication/v2/authorize')
        self.assertEqual(self.params['response_type'], ['code'])
        self.assertEqual(self.params['client_id'], ['desktop-id'])
        self.assertEqual(self.params['redirect_uri'], [oauth.REDIRECT_URI])
        self.assertEqual(self.params['scope'], ['data:read data:write data:create'])
        self.assertEqual(self.params['code_challenge_method'], ['S256'])
        self.assertGreaterEqual(len(self.params['state'][0]), 32)
        self.assertNotIn('client_secret', self.params)
        self.assertNotIn('code_verifier', self.params)
        self.assertNotIn('prompt', self.params)
        self.https.assert_called_once_with('developer.api.autodesk.com', timeout=oauth._TOKEN_TIMEOUT)
        self.connection.request.assert_called_once()
        method, path, body, headers = self.connection.request.call_args.args
        self.assertEqual((method, path), ('POST', '/authentication/v2/token'))
        self.assertEqual(headers, {'Content-Type': 'application/x-www-form-urlencoded',
                                   'Accept': 'application/json'})
        fields = parse_qs(body.decode('ascii'), keep_blank_values=True)
        verifier, = fields.pop('code_verifier')
        self.assertRegex(verifier, r'^[A-Za-z0-9._~-]{43,128}$')
        digest = sha256(verifier.encode('ascii')).digest()
        self.assertEqual(self.params['code_challenge'], [urlsafe_b64encode(digest).decode().rstrip('=')])
        self.assertEqual(fields, {'client_id': ['desktop-id'], 'grant_type': ['authorization_code'],
                                  'code': ['private+code/='], 'redirect_uri': [oauth.REDIRECT_URI]})
        self.connection.close.assert_called_once()
        status, headers, body = self.replies[0]
        self.assertEqual(status, 200)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertEqual(headers['Referrer-Policy'], 'no-referrer')
        for value in ('private', 'fake.', verifier, self.params['state'][0]):
            self.assertNotIn(value, body.decode() + self.output.getvalue())
        self.assert_port_released()

    def test_return_page_uses_only_static_messages_and_no_external_resources(self):
        def approve(url):
            state = parse_qs(urlsplit(url).query)['state'][0]
            self.request({'state': state, 'code': 'private-code'}, language='ru-RU,ru;q=0.9')

        self.login(approve)
        status, headers, body = self.replies[0]
        self.assertEqual(status, 200)
        self.assertEqual(headers['Content-Type'], 'text/html; charset=utf-8')
        self.assertIn("default-src 'none'", headers['Content-Security-Policy'])
        self.assertIn("frame-ancestors 'none'", headers['Content-Security-Policy'])
        self.assertIn('Вернитесь в FluentCAD', body.decode())
        self.assertNotIn(b'private-code', body)
        self.assertNotIn(b'<script', body)

    def test_public_client_refresh_rotates_without_browser_or_secret(self):
        with patch.object(oauth, '_Loopback') as listener:
            tokens = self.refresh()
        listener.assert_not_called()
        self.assertEqual(tokens, oauth.Tokens('fake.access-token', 'fake.refresh', 3599))
        self.https.assert_called_once_with('developer.api.autodesk.com', timeout=oauth._TOKEN_TIMEOUT)
        self.connection.set_debuglevel.assert_called_once_with(0)
        self.connection.request.assert_called_once()
        method, path, body, headers = self.connection.request.call_args.args
        self.assertEqual((method, path), ('POST', '/authentication/v2/token'))
        self.assertEqual(headers, {'Content-Type': 'application/x-www-form-urlencoded',
                                   'Accept': 'application/json'})
        self.assertEqual(parse_qs(body.decode('ascii'), keep_blank_values=True), {
            'client_id': ['desktop-id'], 'grant_type': ['refresh_token'], 'refresh_token': [_REFRESH],
        })
        self.connection.close.assert_called_once()
        for value in ('private', 'fake.'):
            self.assertNotIn(value, str(tokens) + self.output.getvalue())

    def test_missing_refresh_token_preserves_previous_only_on_renewal(self):
        self.response.read.return_value = b'{"token_type":"bearer","access_token":"fake.access"}'
        tokens = oauth.login_tokens('desktop-id', self.approve, lambda: False)
        self.assertEqual(tokens, oauth.Tokens('fake.access', '', 3600))
        self.assertEqual(self.refresh(), oauth.Tokens('fake.access', _REFRESH, 3600))
        self.response.read.return_value = b'{"token_type":"Bearer","access_token":"new","refresh_token":""}'
        self.assertEqual(self.refresh().refresh_token, _REFRESH)

    def test_invalid_refresh_input_and_cancellation_do_not_connect(self):
        for client, token in (('', _REFRESH), ('desktop-id', ''), ('desktop-id', 'private\r\n'),
                              ('desktop-id', None), ('desktop-id', ' ')):
            with self.assertRaises(oauth.OAuthError) as caught:
                oauth.refresh(client, token, lambda: False)
            self.assertNotIsInstance(caught.exception, oauth.InvalidGrant)
            self.assertNotIn('private', str(caught.exception))
        with self.assertRaisesRegex(oauth.OAuthError, 'cancelled'):
            self.refresh(cancelled=lambda: True)
        self.https.assert_not_called()

    def test_invalid_grant_only_for_explicit_refresh_rejection(self):
        self.response.status = 400
        self.response.read.return_value = _INVALID_GRANT
        with self.assertRaises(oauth.InvalidGrant) as rejected:
            self.refresh()
        self.assertIsInstance(rejected.exception, oauth.OAuthError)
        self.response.read.assert_called_once_with(oauth._MAX_RESPONSE + 1)
        self.connection.request.assert_called_once()
        with self.assertRaises(oauth.OAuthError) as failed_login:
            self.login()
        self.assertNotIsInstance(failed_login.exception, oauth.InvalidGrant)
        self.assertNotIn('private', str(rejected.exception) + str(failed_login.exception) + self.output.getvalue())

    def test_unreliable_refresh_errors_never_invalidate_saved_sign_in(self):
        for status, body in (
                (200, _INVALID_GRANT), (307, _INVALID_GRANT), (401, _INVALID_GRANT),
                (429, _INVALID_GRANT), (503, _INVALID_GRANT), (400, b'invalid_grant'),
                (400, b'{"error":"invalid_client","error_description":"invalid_grant"}'),
                (400, b'{"error":"invalid_request","error":"invalid_grant"}'),
                (400, b'{"error":"invalid_grant","error_description":NaN}'),
                (400, b'{"error":"invalid_grant","access_token":"private"}'),
                (400, _INVALID_GRANT + b' ' * oauth._MAX_RESPONSE),
                (400, TimeoutError('private invalid_grant'))):
            with self.subTest(status=status, kind=type(body)):
                self.connection.reset_mock()
                self.response.status = status
                self.response.read.return_value = body
                self.response.read.side_effect = body if isinstance(body, Exception) else None
                with self.assertRaises(oauth.OAuthError) as caught:
                    self.refresh()
                self.assertNotIsInstance(caught.exception, oauth.InvalidGrant)
                self.connection.request.assert_called_once()
                self.connection.close.assert_called_once()
                self.assertNotIn('private', str(caught.exception) + self.output.getvalue())

    def test_malformed_tokens_cannot_replace_saved_credentials(self):
        for key, value in (('refresh_token', 'private\n'), ('refresh_token', ['private']),
                           ('expires_in', True), ('expires_in', -1), ('expires_in', 'private')):
            with self.subTest(key=key, value=value):
                self.response.read.return_value = json.dumps({**json.loads(_SUCCESS), key: value}).encode()
                with self.assertRaisesRegex(oauth.OAuthError, 'access token') as caught:
                    self.refresh()
                self.assertNotIsInstance(caught.exception, oauth.InvalidGrant)
                self.assertNotIn('private', str(caught.exception) + self.output.getvalue())

    def test_invalid_requests_and_stale_state_do_not_consume_sign_in(self):
        self.login()
        previous = self.params
        self.replies.clear()
        self.connection.request.reset_mock()

        def browser(url):
            state = parse_qs(urlsplit(url).query)['state'][0]
            for other in (previous['state'][0], '', '☃', [state, state]):
                self.request({'state': other, 'code': 'private'})
            self.request({'code': 'private'})
            self.request({'state': 'wrong', 'error': 'access_denied'})
            good = {'state': state, 'code': 'private'}
            self.request(good, path='/unrelated')
            self.request(good, host='other.invalid')
            self.request(good, method='POST')
            self.approve(url)

        self.assertEqual(self.login(browser), 'fake.access-token')
        self.assertNotEqual(previous['state'], self.params['state'])
        self.assertNotEqual(previous['code_challenge'], self.params['code_challenge'])
        self.assertEqual(len(self.replies), 10)
        self.assertTrue(all(400 <= status < 600 for status, _, _ in self.replies[:-1]))
        self.assertEqual(self.replies[-1][0], 200)
        self.connection.request.assert_called_once()
        self.assertNotIn('private', self.output.getvalue())

    def test_denial_and_ambiguous_or_empty_code_never_trigger_exchange(self):
        for query in ({'error': 'access_denied', 'error_description': 'private'},
                      {'error': 'private', 'code': 'private'}, {'code': ['private', 'other']},
                      {'code': ''}, {}, {'code': 'private\r\n'}):
            with self.subTest(query=query):
                def browser(url):
                    self.request(dict(query, state=parse_qs(urlsplit(url).query)['state']))

                with self.assertRaisesRegex(oauth.OAuthError, 'did not grant') as caught:
                    self.login(browser)
                status, _, body = self.replies[-1]
                self.assertEqual(status, 400)
                self.assertNotIn('private', str(caught.exception) + body.decode() + self.output.getvalue())
        self.https.assert_not_called()

    def test_invalid_id_cancellation_and_busy_port_prevent_opening_browser(self):
        browser = Mock()
        for value in ('', ' ', 'id\r\nprivate'):
            with self.assertRaisesRegex(oauth.OAuthError, 'Client ID'):
                oauth.login(value, browser, lambda: False)
        with self.assertRaisesRegex(oauth.OAuthError, 'cancelled'):
            self.login(browser, lambda: True)
        with socket.socket() as busy:
            busy.bind(self.address)
            busy.listen()
            with self.assertRaisesRegex(oauth.OAuthError, 'port'):
                self.login(browser)
        browser.assert_not_called()
        self.https.assert_not_called()

    def test_browser_failure_sanitized_and_listener_closed(self):
        with self.assertRaisesRegex(oauth.OAuthError, 'browser') as caught:
            self.login(Mock(side_effect=RuntimeError('private')))
        self.assertNotIn('private', str(caught.exception) + self.output.getvalue())
        self.assert_port_released()
        self.https.assert_not_called()

    def test_cancel_while_waiting_for_incomplete_headers(self):
        polls = []

        def browser(url):
            connection = self.enterContext(socket.create_connection(self.address, timeout=1))
            connection.sendall(b'GET / HTTP/1.1\r\n')
            polls.append(monotonic())

        def cancel():
            if polls:
                polls.append(monotonic())
            return len(polls) >= 3

        with self.assertRaisesRegex(oauth.OAuthError, 'cancelled'):
            self.login(browser, cancel)
        self.assertLess(monotonic() - polls[0], 1)
        self.https.assert_not_called()
        self.assert_port_released()

    def test_timeout_and_cancellation_after_callback_do_not_exchange(self):
        with patch.object(oauth, '_CALLBACK_TIMEOUT', .05):
            with self.assertRaisesRegex(oauth.OAuthError, 'timed out'):
                self.login(lambda url: None)
        self.assert_port_released()
        with self.assertRaisesRegex(oauth.OAuthError, 'cancelled'):
            self.login(cancelled=lambda: bool(self.replies))
        self.https.assert_not_called()
        self.assert_port_released()

    def test_cancellation_during_tls_connect_does_not_send_credentials(self):
        for operation in (self.login, self.refresh):
            with self.subTest(operation=operation.__name__):
                self.assert_cancelled_before_request(operation)

    def assert_cancelled_before_request(self, operation):
        started, release, closed = Event(), Event(), Event()

        def connect():
            started.set()
            release.wait(3)

        self.connection.connect.side_effect = connect
        self.connection.close.side_effect = closed.set
        try:
            with self.assertRaisesRegex(oauth.OAuthError, 'cancelled'):
                operation(cancelled=started.is_set)
            self.assert_port_released()
        finally:
            release.set()
        self.assertTrue(closed.wait(2))
        self.connection.request.assert_not_called()

    def test_cancel_or_timeout_interrupts_pending_token_response(self):
        for operation, cancel in ((self.login, True), (self.login, False),
                                  (self.refresh, True), (self.refresh, False)):
            reader, peer = socket.socketpair()
            with self.subTest(operation=operation.__name__, cancel=cancel), reader, peer, reader.makefile('rb') as stream:
                started, closed = Event(), Event()
                reader.settimeout(3)
                peer.settimeout(1)

                def read(size):
                    started.set()
                    return stream.read(size)

                self.connection.sock = reader
                self.connection.close.side_effect = closed.set
                self.response.read.side_effect = read
                begin = monotonic()
                with patch.object(oauth, '_TOKEN_TIMEOUT', .3):
                    with self.assertRaisesRegex(oauth.OAuthError, 'cancelled' if cancel else 'timed out'):
                        operation(cancelled=lambda: cancel and started.is_set())
                self.assertLess(monotonic() - begin, 1)
                self.assertTrue(started.is_set())
                # Windows can leave the read pending until the peer also closes.
                self.assertEqual(peer.recv(1), b'')
                peer.close()
                self.assertTrue(closed.wait(1))

    def test_token_failures_never_redirect_or_include_raw_data(self):
        for status, body in ((307, _SUCCESS), (400, b'private'), (200, b'private'),
                             (200, b'[]'), (200, b'{"refresh_token":"private"}'),
                             (200, b'{"token_type":"Bearer","access_token":"private\\r\\n"}'),
                             (200, b'{"token_type":"Basic","access_token":"private"}'),
                             (200, _SUCCESS + b' ' * 65536), (200, TimeoutError('private'))):
            with self.subTest(status=status, kind=type(body)):
                self.connection.reset_mock()
                self.response.status = status
                self.response.read.return_value = body
                self.response.read.side_effect = body if isinstance(body, Exception) else None
                with self.assertRaisesRegex(oauth.OAuthError, 'access token') as caught:
                    self.login()
                self.connection.request.assert_called_once()
                self.connection.close.assert_called_once()
                self.assertNotIn('private', str(caught.exception) + self.output.getvalue())
