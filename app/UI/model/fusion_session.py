"""A Fusion Team window serializes its sign-in and API jobs on worker threads."""
import os
import re
from time import monotonic

from UI.model import fusion_oauth, fusion_vault


# Public desktop app registration for distributed builds. Never put a secret here.
APS_CLIENT_ID = 'f4U9yiYDQH4m9lDwbRP8NTuK4likpGNqTM0YUAL8knbzG2hP'


def configured_client_id(previous=''):
    """Prefer an explicit override, then the bundled registration, then a legacy ID."""
    client = os.environ.get('FLUENTCAD_APS_CLIENT_ID', '').strip() or APS_CLIENT_ID or previous.strip()
    return client if re.fullmatch(r'[A-Za-z0-9._~-]{1,256}', client) else ''


_EXPIRED = 'Your Autodesk session expired. Sign in again.'
_FORGET_FAILED = 'Could not remove the saved sign-in. Try signing out again before closing.'


class FusionSession:
    def __init__(self, client_id):
        self.client_id = client_id
        self.saved = False
        self.notice = ''
        self._access = self._refresh = ''
        self._renew_at = 0

    @property
    def connected(self):
        return bool(self._access)

    @property
    def can_resume(self):
        return bool(self._access or self._refresh)

    def restore(self, cancelled):
        """Only opening Fusion Team online can trigger a silent refresh."""
        self.release()
        self.saved = False
        try:
            token = fusion_vault.load(self.client_id)
        except fusion_vault.VaultError as error:
            self.saved = isinstance(error, fusion_vault.UnreadableEntry)
            self.notice = 'Secure storage is unavailable. Sign in again to continue.'
            return False
        if not token:
            return False
        self.saved = True
        self._refresh = token
        self._renew(cancelled)
        return True

    def sign_in(self, open_browser, cancelled):
        tokens = fusion_oauth.login_tokens(self.client_id, open_browser, cancelled)
        if not cancelled():
            self._accept(tokens)

    def _accept(self, tokens):
        unchanged = self.saved and self._refresh and self._refresh == tokens.refresh_token
        self._access = tokens.access_token
        self._refresh = tokens.refresh_token
        self._renew_at = monotonic() + tokens.expires_in - min(60, tokens.expires_in / 5)
        self.notice = ''
        if unchanged:
            return
        # Persist a rotated refresh token before listing hubs or doing other I/O.
        # A temporary API outage after sign-in must not lose the new session.
        try:
            if self._refresh:
                fusion_vault.save(self.client_id, self._refresh)
                self.saved = True
                return
        except fusion_vault.VaultError:
            pass
        self.notice = 'Sign-in is available only in this window. It could not be saved securely.'
        if self.saved:
            self._forget()

    def _forget(self):
        try:
            fusion_vault.clear(self.client_id)
        except fusion_vault.VaultError:
            self.notice = _FORGET_FAILED
            raise fusion_oauth.OAuthError(_FORGET_FAILED) from None
        self.saved = False

    def release(self):
        """Closing the window releases in-memory grants but keeps the saved login."""
        self._access = self._refresh = ''
        self._renew_at = 0
        self.notice = ''

    def sign_out(self):
        self.release()
        if self.saved:
            self._forget()

    def _renew(self, cancelled):
        if self._refresh:
            try:
                tokens = fusion_oauth.refresh(self.client_id, self._refresh, cancelled)
            except fusion_oauth.InvalidGrant:
                # Only a definitive rejection invalidates the saved grant.
                self.sign_out()
                raise fusion_oauth.OAuthError(_EXPIRED) from None
            except fusion_oauth.OAuthError:
                raise fusion_oauth.OAuthError(
                    'Could not renew your Autodesk session. Check your connection and try again.') from None
            self._accept(tokens)
        else:
            self.sign_out()
            raise fusion_oauth.OAuthError(_EXPIRED)

    def preview_token(self, *, renew=False):
        """Parallel thumbnails may use a live grant, never rotate the refresh token."""
        token = self._access
        if not token or renew or monotonic() >= self._renew_at:
            raise fusion_oauth.OAuthError(_EXPIRED)
        return token

    def access_token(self, *, renew=False):
        if not self._access or renew or monotonic() >= self._renew_at:
            self._renew(lambda: False)
        return self._access
