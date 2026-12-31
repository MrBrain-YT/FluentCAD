"""Open a pinned Fusion Team revision and publish verified FluentCAD snapshots.

No cloud path, signed URL or credential is stored in the document snapshot.
Fusion Designs are not writable core:File versions. Imports acquire their own
FCAD item on the first save, in the original folder.
"""
from dataclasses import dataclass, replace
from io import BytesIO
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from zipfile import BadZipFile

from UI.model.fusion_sync import _validate_content, digest
from UI.model.fusion_team import Conflict, FusionError, Version
from UI.model.portable_project import MAX_PROJECT_BYTES, _read_package
from UI.model.snapshot import load_snapshot


@dataclass(frozen=True)
class CloudFile:
    project: str
    folder: str
    source: str
    name: str
    version: Version | None
    account: object
    member: str = ''

    def matches(self, project, item, account):
        return (self.account is account and self.project == project
                and (self.version.item == item if self.version else not self.member and self.source == item))

    def available_name(self, existing):
        """Reserve no remote item. Recheck the proposed name again on save."""
        if self.version:
            return self
        names = {name.casefold() for name in existing}
        stem = Path(self.name).stem
        candidate = self.name
        number = 1
        while candidate.casefold() in names:
            number += 1
            candidate = f'{stem} ({number}).fcad'
        return replace(self, name=candidate)


@dataclass(frozen=True)
class Opened:
    link: CloudFile
    snapshot: tuple
    geometry_only: bool = False


@dataclass(frozen=True)
class AssemblyParts:
    link: CloudFile
    entries: tuple


def supported(entry):
    if entry.kind == 'designs':
        return True
    if entry.kind != 'items':
        return False
    suffix = Path(entry.name).suffix.lower()
    if suffix in ('.fcad', '.fcadpack', '.f3d', '.f3z'):
        return True
    from UI.model.fusion_geometry import SUPPORTED
    return suffix in SUPPORTED


def _snapshot(source):
    return load_snapshot(source, include_planes=True, include_timeline=True, include_feature_graph=True,
                         include_graph_history=True, include_visibility=True, include_units=True,
                         include_sketch_draft=True, include_view=True, include_meshes=True, include_canvas_image=True)


def _import_name(name, kind):
    # This is a proposed display name for APS, never a filesystem path.
    stem = name if kind == 'designs' and not name.lower().endswith(('.f3d', '.f3z')) else Path(name).stem
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', stem)[:120].strip(' .') or 'Fusion'
    return stem + '.fcad'


def _cancelled(cancel):
    if cancel.is_set():
        raise FusionError('Opening cancelled.')


def _read_graph(data):
    from UI.model.f3d_import import read_graph
    return read_graph(data)


def _geometry(data, suffix):
    from UI.model import fusion_geometry
    with TemporaryDirectory(prefix='fluentcad-open-') as directory:
        root = Path(directory)
        source, target = root / ('model' + suffix), root / 'project.fcad'
        if suffix == '.f3d':
            from UI.model.f3d_import import _convert
            source = _convert(data, root, 'step')
        else:
            source.write_bytes(data)
        fusion_geometry.convert(source, target)
        return _snapshot(target)


def _archive(data, suffix, cancel):
    _cancelled(cancel)
    recovered_geometry = False
    if suffix == '.f3z':
        from UI.model import f3z_import

        def read_part(raw):
            nonlocal recovered_geometry
            snapshot, frozen = _archive(raw, '.f3d', cancel)
            recovered_geometry |= frozen
            return snapshot[5]

        try:
            graph = f3z_import.read_graph(data, read_part)
        except (ValueError, FusionError):
            _cancelled(cancel)
            try:
                parts = tuple(f3z_import.parts(data))
            except ValueError:
                raise FusionError('Invalid or oversized Fusion archive.') from None
            return parts, None
    else:
        try:
            graph = _read_graph(data)
        except ValueError:
            # Check the container independently. Never relax the native reader's
            # ZIP limits when attempting a solid-only recovery.
            _cancelled(cancel)
            try:
                from UI.model.f3d_import import _archive as validate_container
                validate_container(data)
            except (ValueError, BadZipFile, OSError, RuntimeError):
                raise FusionError('Invalid or oversized Fusion archive.') from None
            try:
                return _geometry(data, suffix), True
            except (ValueError, RuntimeError, OSError):
                raise FusionError('Could not reconstruct this Fusion model.') from None
    if graph.blocked or graph.link_issues or not graph.features:
        raise FusionError('Could not reconstruct this Fusion model.')
    history = {'undo': [], 'redo': []}
    timeline = {'entries': [], 'cursor': 0}
    return (graph.latest_solid, [], [], [], timeline, graph, history, None, 'mm', None, {}, (), None), recovered_geometry


def open_entry(team, project, folder, entry, account, cancel):
    """Worker operation. Validate the revision before handing state to the UI."""
    if not supported(entry):
        raise FusionError('This file type cannot be opened in FluentCAD.')
    _cancelled(cancel)
    if entry.kind == 'designs':
        revision, formats = team.archive_formats(project, entry.id)
        fmt = next((ext for ext in ('f3z', 'f3d') if ext in formats), None)
        if not fmt:
            raise FusionError('This design has no available Fusion archive format.')
        _cancelled(cancel)
        fmt, data = team.archive(project, revision, fmt, cancel, with_format=True)
        suffix = '.' + fmt
        version = None
    else:
        version = team.tip(project, entry.id)
        suffix = Path(entry.name).suffix.lower()
        if version.item != entry.id or Path(version.name).suffix.lower() != suffix:
            raise Conflict('The cloud version changed. Review the file again.')
        _cancelled(cancel)
        data = team.download(version)
    _cancelled(cancel)
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_PROJECT_BYTES:
        raise FusionError('Check the file, its size and local permissions.')
    geometry_only = False
    if suffix == '.fcad':
        snapshot = _snapshot(BytesIO(data))
    elif suffix == '.fcadpack':
        with _read_package(BytesIO(data)) as (archive, root, pins):
            if pins:
                raise FusionError('Download this linked package and import it with its sources.')
            model = archive.read('project/' + root.name)
            if digest(model) != root.digest:
                raise FusionError('Invalid package digest.')
            snapshot = _snapshot(BytesIO(model))
    elif suffix in ('.f3d', '.f3z'):
        snapshot, geometry_only = _archive(data, suffix, cancel)
    else:
        snapshot = _geometry(data, suffix)
    _cancelled(cancel)
    if version is not None and team.tip(project, entry.id) != version:
        raise Conflict('The cloud version changed. Review the file again.')
    if suffix == '.fcad':
        link = CloudFile(project, folder, entry.id, version.name, version, account)
    else:
        link = CloudFile(project, folder, entry.id, _import_name(entry.name, entry.kind), None, account)
    if geometry_only is None:
        return AssemblyParts(link, snapshot)
    return Opened(link, snapshot, geometry_only)


def open_member(assembly, index, cancel):
    member, data = assembly.entries[index]
    snapshot, geometry_only = _archive(data, '.f3d', cancel)
    _cancelled(cancel)
    name = _import_name(Path(member).name, 'items')
    return Opened(replace(assembly.link, name=name, member=member), snapshot, geometry_only)


def publish_snapshot(team, link, data):
    """Never overwrite a different tip or silently adopt an existing namesake."""
    _validate_content(Path('project.fcad'), data)
    previous = link.version
    if previous is not None:
        if previous.name != link.name or team.tip(link.project, previous.item) != previous:
            raise Conflict('The cloud version changed. Use Save As to keep your edits.')
    else:
        def check_name():
            if any(e.name.casefold() == link.name.casefold() for e in team.contents(link.project, link.folder)):
                raise Conflict('This cloud filename already exists. Use Save As to keep your edits.')
        check_name()
    remote = team.publish(link.project, link.folder, link.name, data, previous,
                          before_commit=check_name if previous is None else None)
    if (remote.name != link.name or (previous and previous.item != remote.item)
            or team.download(remote) != data or team.tip(link.project, remote.item) != remote):
        raise Conflict('The uploaded bytes could not be verified. Check Fusion Team before retrying.')
    return replace(link, version=remote)
