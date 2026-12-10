"""Validate the exact FluentCAD-managed tree before moving it to the OS trash."""

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import stat

from UI.model.slicer_catalog import CHUNK, MAX_MEMBERS, SLICERS, VERSION, InstallCancelled, _executable

MARKER = '.fluentcad-slicer-package.json'
UNMANAGED = 'Only versions installed by FluentCAD with an installation record can be removed.'
CHANGED = 'This slicer folder contains changed or extra files. Nothing was removed.'
UNSAFE = 'The slicer folder contains a link or unsafe entry. Nothing was removed.'
MAX_RECORD = 32 * 1024 ** 2


@dataclass(frozen=True)
class Removal:
    directory: Path
    fingerprint: tuple


def _plain(path, *, directory=None):
    info = path.lstat()
    if (stat.S_ISLNK(info.st_mode)
            or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode))
            or directory is not None and stat.S_ISDIR(info.st_mode) != directory):
        raise ValueError(UNSAFE)
    return info


def _root_directory(path):
    # Check every existing component instead of resolving through a junction.
    for part in reversed((path, *path.parents)):
        _plain(part, directory=True)


def _fingerprint(info):
    return (stat.S_ISDIR(info.st_mode), info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino)


def _tree(directory, *, hashes=False, cancelled=None):
    pending, snapshot, digests = [directory], {'.': _fingerprint(_plain(directory, directory=True))}, {}
    while pending:
        parent = pending.pop()
        with os.scandir(parent) as entries:
            for entry in entries:
                if cancelled and cancelled():
                    raise InstallCancelled('Slicer installation cancelled.')
                path = Path(entry.path)
                info = _plain(path)
                relative = path.relative_to(directory).as_posix()
                is_directory = stat.S_ISDIR(info.st_mode)
                snapshot[relative] = _fingerprint(info)
                if len(snapshot) > MAX_MEMBERS * 2:
                    raise ValueError(CHANGED)
                if relative == MARKER:
                    if is_directory:
                        raise ValueError(UNSAFE)
                    continue
                if is_directory:
                    pending.append(path)
                elif path.suffix.casefold() == '.fcad':
                    raise ValueError(CHANGED)
                if hashes:
                    digest = None
                    if not is_directory:
                        result = hashlib.sha256()
                        with path.open('rb') as source:
                            while chunk := source.read(CHUNK):
                                result.update(chunk)
                                if cancelled and cancelled():
                                    raise InstallCancelled('Slicer installation cancelled.')
                        if _fingerprint(_plain(path)) != snapshot[relative]:
                            raise ValueError(CHANGED)
                        digest = result.hexdigest()
                    digests[relative] = digest
    return tuple(sorted(snapshot.items())), digests


def write_installation_record(directory, key, version, executable, platform_name, cancelled=None):
    """Make an inventory before publishing the installation atomically."""
    _, digests = _tree(directory, hashes=True, cancelled=cancelled)
    marker = directory / MARKER
    with marker.open('x', encoding='utf-8') as output:
        json.dump({'schema': 1, 'key': key, 'version': version, 'platform': platform_name,
                   'executable': executable.relative_to(directory).as_posix(), 'files': digests},
                  output, ensure_ascii=True, separators=(',', ':'))


def managed_directory(root, key, executable, platform_name):
    """Return a known-version directory, never an arbitrary selected path."""
    root, executable = Path(root).absolute(), Path(executable).absolute()
    if '..' in root.parts or '..' in executable.parts:
        raise ValueError(UNSAFE)
    try:
        version, *relative = executable.relative_to(root / key).parts
    except ValueError as error:
        raise ValueError(UNMANAGED) from error
    if not relative or not VERSION.fullmatch(version):
        raise ValueError(UNMANAGED)
    directory = root / key / version
    try:
        _root_directory(executable.parent)
        _plain(executable, directory=False)
        if _executable(SLICERS[key], directory, platform_name) != executable:
            raise ValueError(UNMANAGED)
    except FileNotFoundError as error:
        raise ValueError(UNMANAGED) from error
    return directory


def _record(directory):
    marker = directory / MARKER
    try:
        if _plain(marker, directory=False).st_size > MAX_RECORD:
            raise ValueError(CHANGED)
        with marker.open('rb') as source:
            result = json.loads(source.read(MAX_RECORD + 1))
    except (FileNotFoundError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(UNMANAGED) from error
    if not isinstance(result, dict):
        raise ValueError(UNMANAGED)
    return result


def has_installation_record(root, key, executable, platform_name):
    if not root or not executable:
        return False
    try:
        path = managed_directory(root, key, executable, platform_name)
        _plain(path / MARKER, directory=False)
    except (OSError, ValueError):
        return False
    return True


def prepare_removal(root, key, executable, platform_name):
    path = managed_directory(root, key, executable, platform_name)
    record = _record(path)
    if (record.get('schema') != 1 or record.get('key') != key or record.get('version') != path.name
            or record.get('platform') != platform_name
            or record.get('executable') != Path(executable).absolute().relative_to(path).as_posix()):
        raise ValueError(UNMANAGED)

    expected = record.get('files')
    inspected, _ = _tree(path)
    if not isinstance(expected, dict) or set(expected) != {name for name, _ in inspected} - {'.', MARKER}:
        raise ValueError(CHANGED)
    fingerprint, hashes = _tree(path, hashes=True)
    if inspected != fingerprint or hashes != expected:
        raise ValueError(CHANGED)
    return Removal(path, fingerprint)


def recheck_removal(removal):
    # Reject changes while confirmation/validation was running. The final
    # filesystem action is an OS trash move, not recursive deletion.
    _root_directory(removal.directory)
    fingerprint, _ = _tree(removal.directory)
    if fingerprint != removal.fingerprint:
        raise ValueError(CHANGED)
