"""Open a pinned Fusion Team revision and publish verified FluentCAD snapshots.

No cloud path, signed URL or credential is stored in the document snapshot.
Fusion Designs are not writable core:File versions. Imports acquire their own
FCAD item on the first save, in the original folder.
"""
from dataclasses import dataclass, replace
from io import BytesIO
from pathlib import Path
import re
import struct
from tempfile import TemporaryDirectory
from zipfile import BadZipFile
import zlib

from UI.model.f3d_timeline import SourceStep, source_steps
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
class SourceTimeline:
    component: str
    steps: tuple[SourceStep, ...]


@dataclass(frozen=True)
class Opened:
    link: CloudFile
    snapshot: tuple
    geometry_only: bool = False
    source_history: tuple[SourceTimeline, ...] = ()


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


def fcad_snapshot(source):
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


def _read_graph(data, on_timeline):
    from UI.model.f3d_import import read_graph
    return read_graph(data, on_timeline=on_timeline)


def _graph_snapshot(graph):
    history = {'undo': [], 'redo': []}
    timeline = {'entries': [], 'cursor': 0}
    return graph.latest_solid, [], [], [], timeline, graph, history, None, 'mm', None, {}, (), None


def _geometry(data, suffix, step_loader=None):
    from UI.model import fusion_geometry
    with TemporaryDirectory(prefix='fluentcad-open-') as directory:
        root = Path(directory)
        source, target = root / ('model' + suffix), root / 'project.fcad'
        if suffix == '.f3d':
            from UI.model.f3d_import import _convert
            source = _convert(data, root, 'step')
        else:
            source.write_bytes(data)
        if source.suffix.lower() in ('.step', '.stp'):
            # The isolated reader verifies the stream and the decoded frozen
            # feature. No project file is being published on double-click.
            return _graph_snapshot((step_loader or fusion_geometry._solid)(source))
        fusion_geometry.convert(source, target)
        return fcad_snapshot(target)


def _archive(data, suffix, cancel, step_loader=None):
    _cancelled(cancel)
    recovered_geometry = False
    if suffix == '.f3z':
        from UI.model import f3z_import
        histories = []

        def read_part(raw):
            nonlocal recovered_geometry
            snapshot, frozen, history = _archive(raw, '.f3d', cancel)
            histories.append(history)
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
            return parts, None, ()
        # assemble() creates one component per read_part, in that order.
        # Repeated placements share a design. Never invent an assembly-wide
        # sequence by concatenating its independent timelines.
        components = graph.steps_of_kind('component_create')
        if not components and len(histories) == 1:
            history = histories[0]
        elif len(components) == len(histories):
            history = tuple(replace(t, component=c.name) for c, group in zip(components, histories) for t in group)
        else:
            history = ()
    else:
        steps = []
        try:
            graph = _read_graph(data, steps.extend)
        except ValueError:
            # Check the container independently. Never relax the native reader's
            # ZIP limits when attempting a solid-only recovery.
            _cancelled(cancel)
            try:
                from UI.model.f3d_import import _archive as validate_container
                streams = validate_container(data)
            except (ValueError, BadZipFile, OSError, RuntimeError, EOFError, struct.error, zlib.error):
                raise FusionError('Invalid or oversized Fusion archive.') from None
            # CADIR may have failed before projecting the feature timeline.
            # Only linked binary records may then provide display metadata.
            if not steps:
                steps.extend(source_steps(streams))
            del streams
            _cancelled(cancel)
            try:
                snapshot = _geometry(data, suffix, step_loader)
            except (ValueError, RuntimeError, OSError):
                raise FusionError('Could not reconstruct this Fusion model.') from None
            return snapshot, True, (SourceTimeline('', tuple(steps)),) if steps else ()
        history = (SourceTimeline('', tuple(steps)),) if steps else ()
    if graph.blocked or graph.link_issues or not graph.features:
        raise FusionError('Could not reconstruct this Fusion model.')
    return _graph_snapshot(graph), recovered_geometry, history


def open_entry(team, project, folder, entry, account, cancel, *, step_loader=None):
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
    snapshot, geometry_only, history = decode_snapshot(data, suffix, cancel, step_loader=step_loader,
                                                       include_source_history=True)
    if version is not None and team.tip(project, entry.id) != version:
        raise Conflict('The cloud version changed. Review the file again.')
    if suffix == '.fcad':
        link = CloudFile(project, folder, entry.id, version.name, version, account)
    else:
        link = CloudFile(project, folder, entry.id, _import_name(entry.name, entry.kind), None, account)
    if geometry_only is None:
        return AssemblyParts(link, snapshot)
    return Opened(link, snapshot, geometry_only, history)


def decode_snapshot(data, suffix, cancel, *, step_loader=None, include_source_history=False):
    """Optionally return the source timelines separately from the editable snapshot."""
    _cancelled(cancel)
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_PROJECT_BYTES:
        raise FusionError('Check the file, its size and local permissions.')
    geometry_only = False
    history = ()
    if suffix == '.fcad':
        snapshot = fcad_snapshot(BytesIO(data))
    elif suffix == '.fcadpack':
        with _read_package(BytesIO(data)) as (archive, root, pins):
            if pins:
                raise FusionError('Download this linked package and import it with its sources.')
            model = archive.read('project/' + root.name)
            if digest(model) != root.digest:
                raise FusionError('Invalid package digest.')
            snapshot = fcad_snapshot(BytesIO(model))
    elif suffix in ('.f3d', '.f3z'):
        snapshot, geometry_only, history = _archive(data, suffix, cancel, step_loader)
    else:
        snapshot = _geometry(data, suffix, step_loader)
    _cancelled(cancel)
    if include_source_history:
        return snapshot, geometry_only, history
    return snapshot, geometry_only


def open_member(assembly, index, cancel):
    member, data = assembly.entries[index]
    snapshot, geometry_only, history = _archive(data, '.f3d', cancel)
    _cancelled(cancel)
    name = _import_name(Path(member).name, 'items')
    return Opened(replace(assembly.link, name=name, member=member), snapshot, geometry_only, history)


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
