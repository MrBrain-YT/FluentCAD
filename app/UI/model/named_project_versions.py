"""Read only the same local file that was reviewed, for version and package tools."""
from contextlib import contextmanager
from dataclasses import dataclass
from shutil import copyfileobj
from tempfile import NamedTemporaryFile
import unicodedata
import os
from pathlib import Path
import stat


_CHANGED = 'The reviewed file changed or is no longer a regular local file.'

_NONRESIDENT_ATTRIBUTES = (getattr(stat, 'FILE_ATTRIBUTE_OFFLINE', 0x1000)
                           | getattr(stat, 'FILE_ATTRIBUTE_RECALL_ON_OPEN', 0x40000)
                           | getattr(stat, 'FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS', 0x400000))
_LINK_OR_PLACEHOLDER = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400) | _NONRESIDENT_ATTRIBUTES


def _identity(info):
    """Stamp comparable file identity and observable revision metadata."""
    # On Windows CPython 3.12 lstat() exposes creation time as ctime, while
    # fstat() can expose the NTFS change time. Compare the explicit birth time
    # where available. Keep POSIX ctime and the descriptor-only check below.
    stable_time = getattr(info, 'st_birthtime_ns', info.st_ctime_ns)
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
            stable_time, stat.S_IFMT(info.st_mode), info.st_nlink)


def _descriptor_stamp(stream):
    info = os.fstat(stream.fileno())
    attrs = getattr(info, 'st_file_attributes', 0)
    if attrs & _LINK_OR_PLACEHOLDER:
        raise ValueError(_CHANGED)
    return _identity(info), info.st_ctime_ns, attrs


@contextmanager
def _reviewed_file(path, expected=None):
    """Pin a regular local file by path and descriptor for the whole read."""
    path = Path(path)
    if not path.is_absolute() or os.fspath(path).startswith(('//', '\\\\')):
        raise ValueError(_CHANGED)

    def current():
        if path.parent.resolve(strict=True) != path.parent:
            raise ValueError(_CHANGED)
        probe = path.lstat()
        attrs = getattr(probe, 'st_file_attributes', 0)
        if not stat.S_ISREG(probe.st_mode) or probe.st_nlink != 1 or attrs & _LINK_OR_PLACEHOLDER:
            raise ValueError(_CHANGED)
        return _identity(probe)

    stamp = current()
    if expected is not None and stamp != expected:
        raise ValueError(_CHANGED)
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NONBLOCK', 0)
    fd = os.open(path, flags)
    try:
        stream = os.fdopen(fd, 'rb')
    except BaseException:
        os.close(fd)
        raise
    with stream:
        descriptor = _descriptor_stamp(stream)
        if descriptor[0] != stamp or current() != stamp:
            raise ValueError(_CHANGED)
        yield stream
        if _descriptor_stamp(stream) != descriptor or current() != stamp:
            raise ValueError(_CHANGED)


_VERSION_ROOT = '.fluentcad-versions'
_MAX_VERSIONS = 128
_MAX_VERSION_BYTES = 512 * 1024 * 1024


@dataclass(frozen=True)
class ProjectVersion:
    name: str
    path: Path
    stamp: tuple


def project_revision(path):
    """Capture what the user reviewed without following a non-regular file."""
    with _reviewed_file(path) as stream:
        info = os.fstat(stream.fileno())
        if not 0 < info.st_size <= _MAX_VERSION_BYTES:
            raise ValueError('The local project is empty or too large for a named version.')
        return _identity(info)


def _version_name(name):
    if not isinstance(name, str):
        raise ValueError('Choose a valid local version name.')
    name = unicodedata.normalize('NFC', name.strip())
    reserved = {'CON', 'PRN', 'AUX', 'NUL', 'CONIN$', 'CONOUT$',
                *(f'{kind}{i}' for kind in ('COM', 'LPT') for i in '0123456789¹²³')}
    if (not 1 <= len(name) <= 64 or name.startswith('.') or name.endswith('.')
            or name.split('.')[0].rstrip().upper() in reserved
            or any(char in '<>:"/\\|?*' or unicodedata.category(char).startswith('C') for char in name)):
        raise ValueError('Choose a valid local version name.')
    return name


def _directory(project, *, create=False):
    project = Path(project)
    if not project.is_absolute() or project.suffix.casefold() != '.fcad':
        raise ValueError('Save the project as a native FluentCAD file first.')
    if project.parent.resolve(strict=True) != project.parent:
        raise ValueError('Named versions require a regular local project folder.')
    folder = project.parent
    for component in (_VERSION_ROOT, project.name):
        folder /= component
        try:
            info = folder.lstat()
        except FileNotFoundError:
            if not create:
                return None
            folder.mkdir(mode=0o700, exist_ok=True)
            info = folder.lstat()
        attrs = getattr(info, 'st_file_attributes', 0)
        if (not stat.S_ISDIR(info.st_mode) or attrs & _LINK_OR_PLACEHOLDER
                or folder.resolve(strict=True) != folder):
            raise ValueError('Named versions require a regular local project folder.')
    return folder


def list_named_versions(project):
    project_revision(project)
    folder = _directory(project)
    if folder is None:
        return ()
    rows = []
    for path in folder.iterdir():
        if path.suffix != '.fcad':
            continue
        try:
            if _version_name(path.stem) != path.stem:
                continue
            stamp = project_revision(path)
        except (OSError, ValueError):
            continue
        rows.append(ProjectVersion(path.stem, path, stamp))
        if len(rows) > _MAX_VERSIONS:
            raise ValueError('This project has too many local named versions.')
    return tuple(sorted(rows, key=lambda row: (-row.stamp[3], row.name.casefold(), row.name)))


def save_named_version(project, name, expected, *, unchanged=lambda: True):
    from UI.model.snapshot import _snapshot_archive

    project, name = Path(project), _version_name(name)
    versions = list_named_versions(project)
    if any(row.name.casefold() == name.casefold() for row in versions):
        raise ValueError('A local version with this name already exists.')
    if len(versions) >= _MAX_VERSIONS:
        raise ValueError('This project has too many local named versions.')
    if not unchanged():
        raise ValueError('The project or version changed; reopen Named Versions.')
    folder = _directory(project, create=True)
    destination, staged = folder / (name + '.fcad'), None
    folder_identity = _identity(folder.stat())[:2]
    try:
        with _reviewed_file(project, expected) as source:
            if not 0 < os.fstat(source.fileno()).st_size <= _MAX_VERSION_BYTES:
                raise ValueError('The local project is empty or too large for a named version.')
            with _snapshot_archive(source) as (manifest, _read, _archive):
                if manifest.get('sketch_draft') is not None:
                    raise ValueError('Save and finish the project before using Named Versions.')
            source.seek(0)
            with NamedTemporaryFile(dir=folder, prefix='.stage-version-', suffix='.tmp', delete=False) as stream:
                staged = Path(stream.name)
                copyfileobj(source, stream, length=1 << 20)
                stream.flush()
                os.fsync(stream.fileno())
        if (not unchanged() or project_revision(project) != expected or _directory(project) != folder
                or _identity(folder.stat())[:2] != folder_identity):
            raise ValueError('The project or version changed; reopen Named Versions.')
        if any(row.name.casefold() == name.casefold() for row in list_named_versions(project)):
            raise ValueError('A local version with this name already exists.')
        os.link(staged, destination)
    except FileExistsError as exc:
        raise ValueError('A local version with this name already exists.') from exc
    finally:
        if staged is not None:
            try:
                if _directory(project) == folder and _identity(folder.stat())[:2] == folder_identity:
                    staged.unlink(missing_ok=True)
            except (OSError, ValueError):
                pass
    return destination


def load_named_version(project, version, expected):
    from UI.model.snapshot import load_snapshot

    project = Path(project)
    if (not isinstance(version, ProjectVersion) or project_revision(project) != expected
            or _directory(project) != version.path.parent or _version_name(version.name) + '.fcad' != version.path.name):
        raise ValueError('The project or version changed; reopen Named Versions.')
    with _reviewed_file(version.path, version.stamp) as source:
        data = load_snapshot(source, include_planes=True, include_timeline=True, include_feature_graph=True,
                             include_graph_history=True, include_visibility=True, include_units=True,
                             include_sketch_draft=True, include_view=True, include_meshes=True, include_canvas_image=True)
    if data[9] is not None:
        raise ValueError('Save and finish the project before using Named Versions.')
    if project_revision(project) != expected:
        raise ValueError('The project or version changed; reopen Named Versions.')
    return data


def promote_named_version(project, version, expected, backup_name, *, unchanged=lambda: True):
    """Replace one reviewed local file only after preserving its exact prior bytes."""
    from UI.model.local_versions import replace_with_history
    project = Path(project)
    if not unchanged():
        raise ValueError('The project or version changed; reopen Named Versions.')
    data = load_named_version(project, version, expected)
    parent = project.parent
    parent_id = _identity(parent.stat())[:2]
    staged = None
    try:
        with _reviewed_file(version.path, version.stamp) as source:
            with NamedTemporaryFile(dir=parent, prefix='.stage-promote-', suffix='.tmp', delete=False) as stream:
                staged = Path(stream.name)
                copyfileobj(source, stream, length=1 << 20)
                stream.flush()
                os.fsync(stream.fileno())
        with _reviewed_file(staged) as stream:
            staged_stamp = _identity(os.fstat(stream.fileno()))
        backup = save_named_version(project, backup_name, expected, unchanged=unchanged)

        def recheck():
            if (not unchanged() or _identity(parent.stat())[:2] != parent_id
                    or parent.resolve(strict=True) != parent or project_revision(project) != expected
                    or project_revision(version.path) != version.stamp or project_revision(staged) != staged_stamp):
                raise ValueError('The project or version changed; reopen Named Versions.')

        recheck()
        replace_with_history(project, expected, staged, staged_stamp, recheck)
        return data, backup
    finally:
        if staged is not None:
            try:
                if parent.resolve(strict=True) == parent and _identity(parent.stat())[:2] == parent_id:
                    staged.unlink(missing_ok=True)
            except (OSError, ValueError):
                pass
