"""User-selected shared-folder transport: immutable .fcad copies, no provider API."""

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
from stat import S_ISDIR, S_ISREG
import tempfile

from UI.model.named_project_versions import _reviewed_file
from UI.model.portable_project import MAX_PROJECT_BYTES, PACKAGE_SUFFIX, _read_local, _safe_basename
from UI.model.snapshot import load_snapshot


_STALE = 'The shared folder or selected project changed. Review the copy again.'
MAX_LIST = 5000


@dataclass(frozen=True)
class SharedProjectFolder:
    path: Path
    stamp: tuple

    @classmethod
    def from_path(cls, value):
        raw = os.fspath(value)
        folder = Path(raw)
        if (not folder.is_absolute() or raw.startswith(('//', '\\\\')) or folder.resolve(strict=True) != folder
                or getattr(folder, 'is_junction', lambda: False)()):
            raise ValueError('Choose an accessible local folder, optionally managed by your sync app.')
        info = folder.stat(follow_symlinks=False)
        if not S_ISDIR(info.st_mode):
            raise ValueError('Choose a project folder.')
        return cls(folder, (info.st_dev, info.st_ino))

    def unchanged(self):
        try:
            return self.from_path(self.path) == self
        except (OSError, ValueError):
            return False

    def projects(self, *, include_packages=False):
        if not self.unchanged():
            raise ValueError(_STALE)
        result = []
        suffixes = ('.fcad', PACKAGE_SUFFIX) if include_packages else ('.fcad',)
        for i, candidate in enumerate(self.path.iterdir()):
            if i >= MAX_LIST:
                raise ValueError('The selected folder exceeds the 5,000-entry project list limit.')
            if candidate.suffix.casefold() not in suffixes or candidate.name.startswith('.'):
                continue
            try:
                entry = candidate.lstat()
            except FileNotFoundError:
                continue
            if S_ISREG(entry.st_mode) and entry.st_nlink == 1:
                result.append(candidate)
        if not self.unchanged():
            raise ValueError(_STALE)
        return tuple(sorted(result, key=lambda path: (path.name.casefold(), path.name)))

    def open_copy(self, project):
        path = Path(project)
        if path.parent != self.path or not self.unchanged():
            raise ValueError(_STALE)
        _safe_basename(path.name)
        data, _ = _read_local(path, MAX_PROJECT_BYTES)
        if not self.unchanged():
            raise ValueError(_STALE)
        return _load(data)


def _load(data):
    return load_snapshot(BytesIO(data), include_planes=True, include_timeline=True, include_feature_graph=True,
                         include_graph_history=True, include_visibility=True, include_units=True,
                         include_sketch_draft=True, include_view=True, include_meshes=True, include_canvas_image=True)


@dataclass(frozen=True)
class SharedImport:
    source: Path
    source_stamp: tuple
    sha: str
    destination: SharedProjectFolder


def review_shared_import(source, folder):
    path = Path(source)
    _safe_basename(path.name)
    if path.parent == folder.path:
        raise ValueError('This project is already in the selected shared folder.')
    if not folder.unchanged():
        raise ValueError(_STALE)
    data, stamp = _read_local(path, MAX_PROJECT_BYTES)
    _load(data)
    if not folder.unchanged():
        raise ValueError(_STALE)
    return SharedImport(path, stamp, sha256(data).hexdigest(), folder)


def _shared_target(folder, name, current, *, package=False):
    if package:
        if not isinstance(name, str) or not name.casefold().endswith(PACKAGE_SUFFIX):
            raise ValueError('Choose a portable .fcadpack filename.')
        _safe_basename(name[:-len(PACKAGE_SUFFIX)] + '.fcad')
    else:
        _safe_basename(name)
    if name.startswith('.'):
        raise ValueError('The project copy name must not be hidden.')
    if not current() or not folder.unchanged():
        raise ValueError(_STALE)
    # Reject even aliases and names with different case for sync peers on
    # Windows. Count entries without following any ones we encounter.
    for i, entry in enumerate(folder.path.iterdir()):
        if i >= MAX_LIST:
            raise ValueError('The selected folder exceeds the 5,000-entry project list limit.')
        if entry.name.casefold() == name.casefold():
            raise FileExistsError('A project copy with that name already exists.')
    return folder.path / name


def _stage_shared_snapshot(folder, name, write, current):
    # Stage in a dedicated directory and publish with atomic no-replacement.
    # No peer sees a partially written .fcad.
    target = _shared_target(folder, name, current)
    with tempfile.TemporaryDirectory(prefix='.fcad-share-', dir=folder.path) as work:
        staged = Path(work) / 'revision'
        write(staged)
        data, _ = _read_local(staged, MAX_PROJECT_BYTES)
        _load(data)
        _shared_target(folder, name, current)
        os.link(staged, target, follow_symlinks=False)
        return target


def save_shared_snapshot(folder, name, write_snapshot, current=lambda: True):
    return _stage_shared_snapshot(folder, name, write_snapshot, current)


def publish_shared_copy(review, name, current=lambda: True):
    folder = review.destination
    if not current() or not folder.unchanged():
        raise ValueError(_STALE)
    data, _ = _read_local(review.source, MAX_PROJECT_BYTES, review.source_stamp)
    if sha256(data).hexdigest() != review.sha:
        raise ValueError(_STALE)

    def write(staged):
        with staged.open('xb') as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())

    def same_source():
        if not current():
            return False
        with _reviewed_file(review.source, review.source_stamp):
            return True

    return _stage_shared_snapshot(folder, name, write, same_source)
