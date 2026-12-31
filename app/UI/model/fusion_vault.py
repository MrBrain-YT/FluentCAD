"""Store one Fusion Team refresh token per APS client for the current Windows user."""
from contextlib import suppress
import ctypes
from ctypes import wintypes
from hashlib import sha256
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile


_CRYPTPROTECT_UI_FORBIDDEN = 0x01
_LOAD_LIBRARY_SEARCH_SYSTEM32 = 0x0800
_MAX_BLOB = 128 * 1024


class VaultError(Exception):
    """A storage failure that can be shown without exposing credentials."""


class UnreadableEntry(VaultError):
    """A previous sign-in may still be on disk and must remain removable."""


class _Blob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]

    @classmethod
    def from_bytes(cls, data):
        return cls(len(data), (ctypes.c_ubyte * len(data)).from_buffer_copy(data))


def _dpapi(data: bytes, entropy: bytes, *, decrypt: bool) -> bytes:
    crypt = ctypes.WinDLL('crypt32.dll', winmode=_LOAD_LIBRARY_SEARCH_SYSTEM32)
    transform = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    blob = ctypes.POINTER(_Blob)
    transform.argtypes = (blob, ctypes.c_void_p, blob, ctypes.c_void_p, ctypes.c_void_p,
                          wintypes.DWORD, blob)
    transform.restype = wintypes.BOOL
    free = ctypes.WinDLL('kernel32.dll', winmode=_LOAD_LIBRARY_SEARCH_SYSTEM32).LocalFree
    free.argtypes = (ctypes.c_void_p,)
    free.restype = ctypes.c_void_p

    source = _Blob.from_bytes(data)
    scope = _Blob.from_bytes(entropy)
    output = _Blob()
    try:
        # Leave CRYPTPROTECT_LOCAL_MACHINE unset. No description or prompt.
        ok = transform(ctypes.byref(source), None, ctypes.byref(scope), None, None,
                       _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(output))
        if not ok or not output.data or not 0 < output.size <= _MAX_BLOB:
            raise VaultError('Windows could not process the saved sign-in.')
        return ctypes.string_at(output.data, output.size)
    finally:
        ctypes.memset(source.data, 0, source.size)
        if output.data:
            ctypes.memset(output.data, 0, output.size)
            free(output.data)


def _entry(client_id: str) -> tuple[Path, bytes]:
    root = Path(os.environ.get('LOCALAPPDATA', ''))
    if sys.platform != 'win32' or not root.is_absolute():
        raise VaultError('Windows sign-in storage is unavailable.')
    client_id = client_id.strip() if isinstance(client_id, str) else ''
    if not re.fullmatch(r'[A-Za-z0-9._~-]{1,256}', client_id):
        raise VaultError('Invalid Autodesk client ID.')
    # Bind the DPAPI blob to its client even if someone moves it to another entry.
    scope = sha256(b'FluentCAD/FusionTeam/' + client_id.encode('ascii')).digest()
    return root / 'FluentCAD' / 'FusionTeam' / f'{scope.hex()}.dpapi', scope


def _token(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r'[!-~]{1,65536}', value):
        raise VaultError('Invalid Fusion Team refresh token.')
    return value


def load(client_id: str) -> str | None:
    """Return None only when this client has no saved sign-in."""
    path, scope = _entry(client_id)
    # Raise outside the handler so VaultError cannot retain sensitive exceptions.
    with suppress(Exception):
        try:
            stream = path.open('rb')
        except FileNotFoundError:
            return None
        with stream:
            data = stream.read(_MAX_BLOB + 1)
        if 0 < len(data) <= _MAX_BLOB:
            return _token(_dpapi(data, scope, decrypt=True).decode('ascii'))
    raise UnreadableEntry('Could not read the saved Fusion Team sign-in.')


def save(client_id: str, refresh_token: str) -> None:
    """Encrypt before staging, then replace the previous entry in one step."""
    path, scope = _entry(client_id)
    with suppress(Exception):
        encrypted = _dpapi(_token(refresh_token).encode('ascii'), scope, decrypt=False)
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, delete_on_close=False) as staged:
            staged.write(encrypted)
            staged.flush()
            os.fsync(staged.fileno())
            # Windows needs the handle closed before replacement. The context
            # still removes the temporary file if replacement fails.
            staged.close()
            os.replace(staged.name, path)
        return
    raise VaultError('Could not save the Fusion Team sign-in.')


def clear(client_id: str) -> None:
    """Forget this client's sign-in, even if the stored blob is unreadable."""
    path, _ = _entry(client_id)
    with suppress(OSError):
        path.unlink(missing_ok=True)
        return
    raise VaultError('Could not remove the saved Fusion Team sign-in.')
