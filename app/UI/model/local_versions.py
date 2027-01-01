"""Automatic history for normal local .fcad saves, separate from named versions.

The current file is V1 until it has an index. A replacement gets a new file
identity, so we can write its entire index *before* replacing the project.
The same atomic rename that publishes the project makes its history visible.
Renaming the file in place preserves the key, copying it starts a new V1.

The per-user FluentCAD/local-versions folder holds one small JSONL index per
live revision and immutable snapshots. Keep the latest 100 previous versions
within 1 GiB per project. Trimming never renumbers the remaining versions.
"""

from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass, field
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
from uuid import uuid4

from UI.model.named_project_versions import (
    _descriptor_stamp, _identity, _LINK_OR_PLACEHOLDER, _MAX_VERSION_BYTES, _reviewed_file,
)


_MAX_HISTORY = 100
_MAX_HISTORY_BYTES = 1 << 30
_MAX_INDEX_BYTES = 32 << 10
_CHANGED = 'The project or local version changed. Open the version list again.'
_INVALID = 'The local version history is invalid.'


@dataclass(frozen=True)
class LocalVersion:
    number: int
    path: Path
    modified: float
    size: int
    current: bool
    _stamp: tuple = field(repr=False)
    _digest: str = field(repr=False)
    _snapshot_stamp: tuple | None = field(default=None, repr=False)


def _root():
    local = os.environ.get('LOCALAPPDATA') or os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share'
    root = Path(local) / 'FluentCAD' / 'local-versions'
    if not root.is_absolute() or str(root).startswith(('//', '\\\\')):
        raise ValueError('Choose a local application data folder for version history.')
    return root


def _index(root, revision):
    # Device, file ID, size and mtime survive rename. ctime need not.
    key = sha256(str(revision[:4]).encode('ascii')).hexdigest()
    return root / (key + '.jsonl')


@dataclass(frozen=True)
class _Snapshot:
    modified_ns: int
    size: int
    token: str
    digest: str

    def path(self, root):
        return root / (self.token + '.snapshot')


def _history(index, *, number_only=False):
    """The first line identifies this revision and gives its number in constant space."""
    try:
        index.lstat()
    except FileNotFoundError:
        return 1, []
    with _reviewed_file(index) as stream:
        header = json.loads(stream.readline(128))
        if (not isinstance(header, dict) or header.get('key') != index.stem
                or type(header.get('number')) is not int or not 2 <= header['number'] < 2**63):
            raise ValueError(_INVALID)
        if number_only:
            return header['number'], []
        data = stream.read(_MAX_INDEX_BYTES + 1)
    if len(data) > _MAX_INDEX_BYTES:
        raise ValueError(_INVALID)
    try:
        records = json.loads(data)
        if not isinstance(records, list) or not 1 <= len(records) <= _MAX_HISTORY:
            raise ValueError(_INVALID)
        rows = [_Snapshot(**record) for record in records]
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError(_INVALID) from exc
    for row in rows:
        if (type(row.modified_ns) is not int or abs(row.modified_ns) >= 2**64
                or type(row.size) is not int or not 0 < row.size <= _MAX_VERSION_BYTES
                or not isinstance(row.token, str) or not re.fullmatch('[0-9a-f]{32}', row.token)
                or not isinstance(row.digest, str) or not re.fullmatch('[0-9a-f]{64}', row.digest)):
            raise ValueError(_INVALID)
    if len(rows) >= header['number'] or len({row.token for row in rows}) != len(rows):
        raise ValueError(_INVALID)
    return header['number'], rows


def _regular(info):
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and not getattr(info, 'st_file_attributes', 0) & _LINK_OR_PLACEHOLDER)


def current_number(path) -> int:
    """Best-effort panel badge. Never open the project or scan its snapshots."""
    try:
        path = Path(path)
        if not path.is_absolute() or path.suffix.casefold() != '.fcad' or str(path).startswith(('//', '\\\\')):
            return 1
        info = path.lstat()
        if not _regular(info):
            return 1
        number, _ = _history(_index(_root(), _identity(info)), number_only=True)
        return number
    except (OSError, ValueError, RuntimeError):
        return 1


def _project_stamp(path):
    # Descriptor change time also detects an in-place edit with a restored
    # mtime on Windows, where lstat's ctime can be just the creation time.
    with _reviewed_file(path) as stream:
        stamp = _descriptor_stamp(stream)
        if not 0 < stamp[0][2] <= _MAX_VERSION_BYTES:
            raise ValueError('The local project is empty or too large.')
        return stamp


def list_versions(path) -> tuple[LocalVersion, ...]:
    """Return the reviewed current project followed by newest-to-oldest copies."""
    path = Path(path)
    if path.suffix.casefold() != '.fcad':
        raise ValueError('Choose a local .fcad project.')
    stamp = _project_stamp(path)
    revision = stamp[0]
    root = _root()
    number, rows = _history(_index(root, revision))
    versions = [LocalVersion(number, path, revision[3] / 1e9, revision[2], True, stamp, '')]
    for i, row in enumerate(rows, 1):
        # The preview worker consumes these paths directly. Never give it
        # a link or a placeholder, and preserve gaps if a copy is missing.
        snapshot = row.path(root)
        try:
            info = snapshot.lstat()
        except FileNotFoundError:
            continue
        if _regular(info) and info.st_size == row.size:
            versions.append(LocalVersion(number - i, snapshot, row.modified_ns / 1e9,
                                         row.size, False, stamp, row.digest, _identity(info)))
    return tuple(versions)


def read_version(path, version) -> bytes:
    """Read only a listed version of this unchanged project. Never restore in place."""
    if not isinstance(version, LocalVersion) or version not in list_versions(path):
        raise ValueError(_CHANGED)
    with _reviewed_file(version.path, version._snapshot_stamp or version._stamp[0]) as stream:
        if os.fstat(stream.fileno()).st_size != version.size:
            raise ValueError(_CHANGED)
        data = stream.read(version.size + 1)
    if (len(data) != version.size or (not version.current and sha256(data).hexdigest() != version._digest)
            or _project_stamp(path) != version._stamp):
        raise ValueError(_CHANGED)
    return data


def _discard(path, folder_id):
    # Cleanup must never turn a committed save into a reported failure.
    with suppress(OSError, ValueError, RuntimeError):
        if path.parent.resolve(strict=True) == path.parent and _identity(path.parent.lstat())[:2] == folder_id:
            path.unlink(missing_ok=True)


@contextmanager
def _create(path, rollback, folder_id):
    with path.open('xb') as stream:
        rollback.callback(_discard, path, folder_id)
        yield stream
        stream.flush()
        os.fsync(stream.fileno())


def replace_with_history(path, previous, staged, staged_revision, recheck):
    """Recheck the save after staging the previous bytes, then publish both at once."""
    from PySide6.QtCore import QLockFile

    root = _root()
    if root.resolve() != root:
        raise ValueError(_INVALID)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = root.lstat()
    if (not stat.S_ISDIR(info.st_mode) or getattr(info, 'st_file_attributes', 0) & _LINK_OR_PLACEHOLDER
            or root.resolve(strict=True) != root):
        raise ValueError(_INVALID)
    folder_id = _identity(info)[:2]
    old_index = _index(root, previous)
    new_index = _index(root, staged_revision)
    lock = QLockFile(str(old_index.with_suffix('.lock')))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        raise ValueError('Could not lock the local project history for saving.')
    try:
        number, rows = _history(old_index)
        token = uuid4().hex
        snapshot = root / (token + '.snapshot')
        with ExitStack() as rollback:
            digest = sha256()
            with _reviewed_file(path, previous) as source, _create(snapshot, rollback, folder_id) as target:
                while chunk := source.read(1 << 20):
                    target.write(chunk)
                    digest.update(chunk)
                if target.tell() != previous[2]:
                    raise ValueError(_CHANGED)
            saved = _project_stamp(snapshot)
            rows.insert(0, _Snapshot(previous[3], previous[2], token, digest.hexdigest()))
            expired = []
            total = sum(row.size for row in rows)
            while len(rows) > _MAX_HISTORY or total > _MAX_HISTORY_BYTES:
                expired.append(rows.pop())
                total -= expired[-1].size
            with _create(new_index, rollback, folder_id) as stream:
                stream.write(json.dumps({'key': new_index.stem, 'number': number + 1}).encode('ascii') + b'\n')
                stream.write(json.dumps([vars(row) for row in rows]).encode('ascii'))
            recheck()
            if (root.resolve(strict=True) != root or _identity(root.lstat())[:2] != folder_id
                    or saved[0][2] != previous[2] or _project_stamp(snapshot) != saved
                    or _history(new_index) != (number + 1, rows)
                    or _identity(staged.lstat()) != staged_revision or _identity(path.lstat()) != previous):
                raise ValueError(_CHANGED)
            os.replace(staged, path)
            rollback.pop_all()
        _discard(old_index, folder_id)
        for row in expired:
            _discard(row.path(root), folder_id)
    finally:
        lock.unlock()
