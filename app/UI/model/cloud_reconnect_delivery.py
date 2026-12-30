"""One explicitly authorized sealed upload, with bounded in-session reconnect."""
from dataclasses import dataclass, field
from errno import ECONNABORTED, ECONNREFUSED, ECONNRESET, EHOSTUNREACH, ENETDOWN, ENETUNREACH, ETIMEDOUT
from pathlib import Path
from socket import EAI_AGAIN, gaierror
from ssl import SSLCertVerificationError
from threading import Lock
from time import monotonic

from UI.model.cloud_offline_checkout import CheckoutStatus
from UI.model.offline_sync_queue import SyncConflict


_RETRY_DELAYS = (1., 3., 9.)
_LIFETIME = 120.
_ACTIONABLE = ('ready', 'uncertain', 'acknowledge')
_NETWORK = frozenset({ECONNABORTED, ECONNREFUSED, ECONNRESET, EHOSTUNREACH, ENETDOWN, ENETUNREACH, ETIMEDOUT})
_WAITING = 'waiting'
_SENDING = 'sending'


@dataclass(frozen=True, slots=True, eq=False)
class ReconnectScope:
    """Identity owned by the active document and configured service session.

    The caller must replace this object on any project, checkout, credential
    or service change. Its transport is used unchanged, not rebuilt on retry.
    """
    local: Path
    transport: object = field(repr=False)


@dataclass(frozen=True, slots=True)
class ReconnectProgress:
    state: str
    attempts: int
    retry_at: float | None = None


class _ScopeEnded(ValueError):
    pass


def _transient(error):
    # Permission, invalid receipts, TLS trust failures and regular local IO
    # errors do not get automatic retries. An uncertain remote operation
    # retains its original durable ID whether this attempt continues or not.
    return (isinstance(error, (ConnectionError, TimeoutError))
            or isinstance(error, gaierror) and error.errno == EAI_AGAIN
            or isinstance(error, OSError) and error.errno in _NETWORK)


@dataclass(frozen=True, slots=True)
class _GuardedTransport:
    document: object
    base: object = field(repr=False)
    require_current: object = field(repr=False)

    def commit(self, baseline, operation, data, digest):
        self.require_current()
        return self.base.commit(baseline, operation, data, digest)

    def read_version(self, version):
        self.require_current()
        return self.base.read_version(version)


class CloudReconnectDelivery:
    """Owned by one session and armed only after approving this queued revision.

    One poll performs at most one synchronous attempt, intended for a worker.
    An already dispatched request cannot be recalled; a verified receipt can
    still be stored by the durable queue, but no further request is started
    after the session is revoked. No local edit is staged here.
    """
    def __init__(self, model, selected, scope, current_scope, *, clock=monotonic):
        if (not isinstance(scope, ReconnectScope) or not isinstance(selected, CheckoutStatus)
                or selected.state not in _ACTIONABLE or selected.job is None
                or scope.local != selected.checkout.local
                or getattr(scope.transport, 'document', None) != selected.checkout.baseline.document
                or selected.job.checkout_token != selected.checkout.token
                or selected.job.baseline != selected.checkout.baseline
                or current_scope() is not scope or model.status(scope.local) != selected):
            raise ValueError('Approve an exact pending revision in its current offline checkout.')
        self._model = model
        self._checkout = selected.checkout
        self._job = selected.job
        self._scope = scope
        self._current_scope = current_scope
        self._clock = clock
        now = clock()
        self._expires = now + _LIFETIME
        self._lock = Lock()
        self._progress = ReconnectProgress(_WAITING, 0, now)

    @property
    def progress(self):
        with self._lock:
            return self._progress

    def _finish_locked(self, state):
        self._scope = None
        self._progress = ReconnectProgress(state, self._progress.attempts)
        return self._progress

    def cancel(self):
        with self._lock:
            if self._progress.state in (_WAITING, _SENDING):
                return self._finish_locked('cancelled')
            return self._progress

    def _scope_failure(self, scope, now):
        if (self._current_scope() is not scope
                or getattr(scope.transport, 'document', None) != self._checkout.baseline.document):
            return 'scope_changed'
        if now >= self._expires:
            return 'expired'
        return None

    def _require_current(self, scope):
        with self._lock:
            if self._scope is not scope or self._progress.state != _SENDING:
                raise _ScopeEnded()
            if state := self._scope_failure(scope, self._clock()):
                self._finish_locked(state)
                raise _ScopeEnded()

    def _matches_job(self, selected):
        if selected is None or selected.checkout != self._checkout or selected.job is None:
            return False
        previous, current = self._job, selected.job
        return (current.operation, current.baseline, current.digest, current.checkout_token) == (
            previous.operation, previous.baseline, previous.digest, previous.checkout_token)

    def poll(self, *, connected):
        with self._lock:
            if (previous := self._progress).state != _WAITING:
                return previous
            scope = self._scope
            now = self._clock()
            if state := self._scope_failure(scope, now):
                return self._finish_locked(state)
            if connected is not True or now < previous.retry_at:
                return previous
            # Reserve this attempt before inspecting SQLite or calling transport.
            self._progress = ReconnectProgress(_SENDING, previous.attempts + 1)

        try:
            self._require_current(scope)
            selected = self._model.status(scope.local)
            if not self._matches_job(selected):
                state = 'review_required'
            elif selected.state == 'conflict':
                state = 'conflict'
            elif selected.state not in _ACTIONABLE:
                state = 'review_required'
            else:
                guarded = _GuardedTransport(self._checkout.baseline.document, scope.transport,
                                            lambda: self._require_current(scope))
                self._model.send_reviewed(selected, guarded)
                state = 'synced'
        except _ScopeEnded:
            return self.progress
        except SyncConflict:
            state = 'conflict'
        except PermissionError:
            state = 'unauthorized'
        except SSLCertVerificationError:
            state = 'certificate_failed'
        except Exception as error:
            # Do not keep arbitrary transport exception text or credentials.
            state = 'retry' if _transient(error) else 'review_required'

        with self._lock:
            if self._scope is not scope:
                return self._progress
            now = self._clock()
            if ended := self._scope_failure(scope, now):
                return self._finish_locked(ended)
            if state != 'retry':
                return self._finish_locked(state)
            index = self._progress.attempts - 1
            if index >= len(_RETRY_DELAYS):
                return self._finish_locked('retry_limit')
            retry_at = now + _RETRY_DELAYS[index]
            if retry_at >= self._expires:
                return self._finish_locked('expired')
            self._progress = ReconnectProgress(_WAITING, self._progress.attempts, retry_at)
            return self._progress
