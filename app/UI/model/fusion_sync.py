"""Explicit, two-way synchronization of a single saved file with Fusion Team."""
from dataclasses import asdict, dataclass
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4
from zipfile import is_zipfile

from UI.model.fusion_team import Conflict, FusionError, Version
from UI.model.portable_project import MAX_PROJECT_BYTES, _read_local
from UI.model.snapshot import _snapshot_archive


# Only open user-selected paths. Cloud filenames never select the destination.
DOWNLOAD_TYPES = frozenset(('.fcad', '.fcadpack', '.step', '.stp', '.stl', '.3mf',
                            '.dxf', '.f3d', '.f3z', '.obj', '.iges', '.igs', '.pdf'))


def digest(data):
    return sha256(data).hexdigest()


def binding_key(project, item):
    scope = json.dumps([project, item], ensure_ascii=True).encode()
    return 'fusion_team/files/' + digest(scope)


@dataclass(frozen=True)
class Binding:
    project: str
    item: str
    path: str
    version: str
    checksum: str

    def encode(self):
        return json.dumps(asdict(self))

    @classmethod
    def load(cls, raw, project, item):
        try:
            binding = cls(**json.loads(raw))
            if (binding.project == project and binding.item == item
                    and all(isinstance(s, str) and s for s in (binding.version, binding.path, binding.checksum))
                    and len(binding.checksum) == 64 and Path(binding.path).is_absolute()):
                return binding
        except (ValueError, TypeError):
            pass
        return None


@dataclass(frozen=True)
class Review:
    action: str
    project: str
    folder: str
    path: Path
    local: str
    version: Version | None


def _local(path):
    data, stamp = _read_local(path, MAX_PROJECT_BYTES)
    return data, stamp


def _validate_download(path, name):
    suffix = path.suffix.lower()
    if (suffix not in DOWNLOAD_TYPES or suffix != Path(name).suffix.lower()
            or not path.is_absolute() or str(path).startswith(('//', '\\'))
            or ':' in path.name or path.parent.resolve(strict=True) != path.parent):
        raise FusionError('Select a local CAD file with the same extension.')


def review(team, project, folder, path, *, item=None, binding=None):
    """Nothing is written until the caller approves this exact review."""
    path = Path(path)
    if not item:
        data, _ = _local(path)
        if any(row.name.casefold() == path.name.casefold() for row in team.contents(project, folder)):
            raise Conflict('This name is in use. Select the existing file or choose another name.')
        return Review('create', project, folder, path, digest(data), None)

    remote = team.tip(project, item)
    _validate_download(path, remote.name)
    if binding is None:
        if os.path.lexists(path):
            raise Conflict('Choose a new path. Download never replaces an existing file.')
        return Review('download', project, folder, path, '', remote)
    if (project, item, str(path)) != (binding.project, binding.item, binding.path):
        raise Conflict('The saved link belongs to a different file.')
    data, _ = _local(path)
    checksum = digest(data)
    if remote.id == binding.version:
        action = 'same' if checksum == binding.checksum else 'push'
    elif binding.checksum == checksum:
        action = 'pull'
    elif digest(team.download(remote)) == checksum:
        # A previous write may have succeeded even if its acknowledgement was lost.
        action = 'match'
    else:
        raise Conflict('Both copies changed. Download a separate copy to compare. Neither file was replaced.')
    return Review(action, project, folder, path, checksum, remote)


def _stage(path, data, expected):
    """Publish without clobbering a new file. Preserve the old bytes for pulls."""
    if path.suffix.lower() == '.fcad':
        with _snapshot_archive(BytesIO(data)):
            pass
    staged = backup = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix='.fusion-', delete=False) as stream:
            staged = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if expected:
            original, stamp = _local(path)
            if digest(original) != expected:
                raise Conflict('Local changes detected. Review the file again.')
            backup = path.with_name(f'{path.stem}.before-sync-{uuid4().hex[:12]}{path.suffix}')
            with backup.open('xb') as stream:
                stream.write(original)
                stream.flush()
                os.fsync(stream.fileno())
            _read_local(path, MAX_PROJECT_BYTES, stamp)
            os.replace(staged, path)
        else:
            os.link(staged, path)
        return backup
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def save_archive(path, fmt, data):
    """Keep Autodesk's exact output. Never synthesize or rename a CAD archive."""
    path = Path(path)
    if fmt not in ('f3d', 'f3z') or not is_zipfile(BytesIO(data)):
        raise FusionError('Autodesk did not return a readable archive.')
    _validate_download(path, 'archive.' + fmt)
    _stage(path, data, '')


def apply_review(team, plan):
    path, remote = plan.path, plan.version
    backup = None
    if plan.action in ('push', 'create'):
        data, _ = _local(path)
        if digest(data) != plan.local:
            raise Conflict('Local changes detected. Review the file again.')
        name = remote.name if remote else path.name
        remote = team.publish(plan.project, plan.folder, name, data, remote)
        if digest(team.download(remote)) != plan.local:
            raise Conflict('The uploaded bytes could not be verified. Check Fusion Team before retrying.')
        checksum = plan.local
    elif plan.action in ('download', 'pull'):
        _validate_download(path, remote.name)
        data = team.download(remote)
        if team.tip(plan.project, remote.item) != remote:
            raise Conflict('The cloud version changed. Review the file again.')
        backup = _stage(path, data, plan.local)
        checksum = digest(data)
    elif plan.action in ('same', 'match'):
        if digest(_local(path)[0]) != plan.local or team.tip(plan.project, remote.item) != remote:
            raise Conflict('The file changed during review.')
        checksum = plan.local
    else:
        raise FusionError('Unknown synchronization request.')
    return Binding(plan.project, remote.item, str(path), remote.id, checksum), backup
