"""Explicit, two-way synchronization of a single saved file with Fusion Team."""
from contextlib import contextmanager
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
from UI.model.portable_project import MAX_PROJECT_BYTES, _read_local, _read_package
from UI.model.snapshot import _snapshot_archive


# Only open user-selected paths. Cloud filenames never select the destination.
DOWNLOAD_TYPES = frozenset(('.fcad', '.fcadpack', '.step', '.stp', '.stl', '.3mf',
                            '.dxf', '.f3d', '.f3z', '.obj', '.iges', '.igs', '.pdf'))
_LOCAL_CHANGED = 'Local changes detected. Review the file again.'
_REMOTE_CHANGED = 'The cloud version changed. Review the file again.'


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
                    and len(binding.checksum) == 64 and all(c in '0123456789abcdef' for c in binding.checksum)
                    and Path(binding.path).is_absolute() and '\x00' not in binding.path):
                return binding
        except (ValueError, TypeError, RecursionError):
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
    stamp: tuple | None = None
    binding: Binding | None = None
    cloud: str = ''
    cloud_size: int = 0

    @property
    def local_size(self):
        return self.stamp[2] if self.stamp else 0

    @property
    def local_modified(self):
        return self.stamp[3] / 1e9 if self.stamp else None


def _checked_local(path, checksum, stamp):
    try:
        data, _ = _read_local(path, MAX_PROJECT_BYTES, stamp)
    except (OSError, ValueError):
        raise Conflict(_LOCAL_CHANGED) from None
    if digest(data) != checksum:
        raise Conflict(_LOCAL_CHANGED)
    return data


def _check_tip(team, project, remote):
    if team.tip(project, remote.item) != remote:
        raise Conflict(_REMOTE_CHANGED)


def _validate_download(path, name):
    suffix = path.suffix.lower()
    if (suffix not in DOWNLOAD_TYPES or suffix != Path(name).suffix.lower()
            or not path.is_absolute() or str(path).startswith(('//', '\\'))
            or ':' in path.name or path.parent.resolve(strict=True) != path.parent):
        raise FusionError('Select a local CAD file with the same extension.')


def review(team, project, folder, path, *, item=None, binding=None, allow_conflict=False):
    """Nothing is written until the caller approves this exact review."""
    path = Path(path)
    if not item:
        data, stamp = _read_local(path, MAX_PROJECT_BYTES)
        if any(row.name.casefold() == path.name.casefold() for row in team.contents(project, folder)):
            raise Conflict('This name is in use. Select the existing file or choose another name.')
        return Review('create', project, folder, path, digest(data), None, stamp)

    remote = team.tip(project, item)
    _validate_download(path, remote.name)
    if binding is None:
        if os.path.lexists(path):
            raise Conflict('Choose a new path. Download never replaces an existing file.')
        return Review('download', project, folder, path, '', remote)
    if (project, item, str(path)) != (binding.project, binding.item, binding.path):
        raise Conflict('The saved link belongs to a different file.')
    data, stamp = _read_local(path, MAX_PROJECT_BYTES)
    checksum = digest(data)
    del data
    if remote.id == binding.version:
        action = 'same' if checksum == binding.checksum else 'push'
    elif binding.checksum == checksum:
        action = 'pull'
    else:
        # A lost acknowledgement can leave two identical copies. Compare
        # actual bytes, and never cache a signed URL or the file in the GUI.
        data = team.download(remote)
        cloud, size = digest(data), len(data)
        del data
        _check_tip(team, project, remote)
        _checked_local(path, checksum, stamp)
        action = 'match' if cloud == checksum else 'conflict'
        if action == 'conflict' and not allow_conflict:
            raise Conflict('Both copies changed. Download a separate copy to compare. Neither file was replaced.')
        return Review(action, project, folder, path, checksum, remote, stamp, binding, cloud, size)
    return Review(action, project, folder, path, checksum, remote, stamp, binding)


def _validate_content(path, data):
    if not 0 < len(data) <= MAX_PROJECT_BYTES:
        raise FusionError('Check the file, its size and local permissions.')
    if path.suffix.lower() == '.fcad':
        with _snapshot_archive(BytesIO(data)):
            pass
    elif path.suffix.lower() == '.fcadpack':
        with _read_package(BytesIO(data)) as (archive, root, pins):
            if (digest(archive.read(f'project/{root.name}')) != root.digest
                    or any(digest(archive.read(pin.entry)) != pin.digest for pin in pins)):
                raise ValueError('Invalid package digest.')


@contextmanager
def _staged(path, data):
    staged = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix='.fusion-', delete=False) as stream:
            staged = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        yield staged
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def _publish_new(staged, destination):
    """Create from a verified file in the same folder, refusing concurrent replacement."""
    if os.name == 'nt':
        # Windows rename fails on an existing destination, including on
        # removable filesystems which cannot create hard links.
        os.rename(staged, destination)
    else:
        # POSIX rename would replace a destination created during review.
        os.link(staged, destination)


def _backup(path, data, *, version=None):
    suffix = f'.cloud-v{version}' if version else ''
    backup = path.with_name(f'{path.stem}{suffix}.before-sync-{uuid4().hex[:12]}{path.suffix}')
    with _staged(path, data) as staged:
        if _read_local(staged, MAX_PROJECT_BYTES)[0] != data:
            raise FusionError('Could not verify the backup. Synchronization stopped.')
        _publish_new(staged, backup)
    return backup


def _stage(path, data, expected, *, stamp=None, before_commit=None):
    """Publish without clobbering a new file. Preserve the old bytes for pulls."""
    _validate_content(path, data)
    with _staged(path, data) as staged:
        backup = _backup(path, _checked_local(path, expected, stamp)) if expected else None
        if before_commit is not None:
            before_commit()
        if _read_local(staged, MAX_PROJECT_BYTES)[0] != data:
            raise FusionError('Check the file, its size and local permissions.')
        if backup:
            _checked_local(backup, expected, None)
            _checked_local(path, expected, stamp)
            os.replace(staged, path)
        else:
            _publish_new(staged, path)
        return backup


def save_archive(path, fmt, data):
    """Keep Autodesk's exact output. Never synthesize or rename a CAD archive."""
    path = Path(path)
    if fmt not in ('f3d', 'f3z') or not is_zipfile(BytesIO(data)):
        raise FusionError('Autodesk did not return a readable archive.')
    _validate_download(path, 'archive.' + fmt)
    _stage(path, data, '')


def _download(team, plan):
    if plan.action == 'conflict':
        _checked_local(plan.path, plan.local, plan.stamp)
        _check_tip(team, plan.project, plan.version)
    data = team.download(plan.version)
    if plan.cloud and digest(data) != plan.cloud:
        raise Conflict(_REMOTE_CHANGED)
    _check_tip(team, plan.project, plan.version)
    if plan.cloud:
        _checked_local(plan.path, plan.local, plan.stamp)
    return data


def _publish(team, plan, backup):
    def before_commit():
        if backup:
            _checked_local(backup, plan.cloud, None)
        _checked_local(plan.path, plan.local, plan.stamp)

    data = _checked_local(plan.path, plan.local, plan.stamp)
    _validate_content(plan.path, data)
    name = plan.version.name if plan.version else plan.path.name
    remote = team.publish(plan.project, plan.folder, name, data, plan.version, before_commit=before_commit)
    del data
    if digest(team.download(remote)) != plan.local:
        raise Conflict('The uploaded bytes could not be verified. Check Fusion Team before retrying.')
    _check_tip(team, plan.project, remote)
    _checked_local(plan.path, plan.local, plan.stamp)
    return remote


def apply_review(team, plan, *, resolution=None, copy_to=None):
    """A divergent review has no implicit direction, even on a retry."""
    path, remote, checksum = plan.path, plan.version, plan.local
    action = plan.action
    backup = None
    if action == 'conflict':
        if (resolution not in ('push', 'pull', 'copy') or not plan.cloud or not plan.binding
                or not plan.stamp or plan.cloud == plan.local):
            raise Conflict('Choose how to resolve the conflict.')
        action = resolution
    elif resolution is not None:
        raise Conflict('The file changed during review.')
    if (action == 'copy') != (copy_to is not None):
        raise FusionError('Choose a new path. Download never replaces an existing file.')

    if action in ('push', 'create'):
        if plan.action == 'conflict':
            backup = _backup(path, _download(team, plan), version=remote.number)
        remote = _publish(team, plan, backup)
    elif action in ('download', 'pull', 'copy'):
        if action == 'copy':
            path = Path(copy_to)
        _validate_download(path, remote.name)
        if action == 'copy' and os.path.lexists(path):
            raise Conflict('Choose a new path. Download never replaces an existing file.')
        data = _download(team, plan)

        def verify_download():
            _check_tip(team, plan.project, remote)
            if action == 'copy':
                _checked_local(plan.path, plan.local, plan.stamp)

        backup = _stage(path, data, plan.local if action == 'pull' else '',
                        stamp=plan.stamp, before_commit=verify_download)
        checksum = digest(data)
    elif action == 'match':
        _download(team, plan)
    elif action == 'same':
        _check_tip(team, plan.project, remote)
        _checked_local(path, plan.local, plan.stamp)
    else:
        raise FusionError('Unknown synchronization request.')
    return Binding(plan.project, remote.item, str(path), remote.id, checksum), backup
