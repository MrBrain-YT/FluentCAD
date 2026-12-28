"""Portable native FluentCAD packages with explicitly selected exact sources.

A package is not an Autodesk archive. No URI or filename in a document is
opened automatically: the caller supplies the source bytes for every pin.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
from stat import S_IFMT, S_IFREG
import tempfile
from uuid import uuid4
from zipfile import BadZipFile, ZIP_STORED, ZipFile

from UI.model.component_graph import EXTERNAL_KIND
from UI.model.derive_sketch import DERIVE_SKETCH_KIND
from UI.model.derive_parameters import PARAMETER_PIN_KIND
from UI.model.derive_solid import DERIVE_KIND
from UI.model.drawing_flat_pattern import FLAT_DRAWING_KIND
from UI.model.named_project_versions import _identity, _reviewed_file
from UI.model.snapshot import _snapshot_archive, _snapshot_graph_records, load_snapshot


PACKAGE_SUFFIX = '.fcadpack'
PACKAGE_FORMAT = 'FluentCAD-portable-project'
MAX_PROJECT_BYTES = 128 * 1024 * 1024
MAX_PIN_BYTES = 16 * 1024 * 1024
MAX_PACKAGE_BYTES = 256 * 1024 * 1024
MAX_PINS = 16
PINNED_FEATURE_KINDS = frozenset((EXTERNAL_KIND, DERIVE_KIND, DERIVE_SKETCH_KIND, PARAMETER_PIN_KIND, FLAT_DRAWING_KIND))
_MANIFEST_LIMIT = 16384
_SHA = re.compile(r'[0-9a-f]{64}', re.ASCII)
_DEVICES = re.compile(r'(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[0-9¹²³]|LPT[0-9¹²³])', re.IGNORECASE)


def _safe_basename(name):
    if (not isinstance(name, str) or not 6 <= len(name) <= 150 or name != name.strip()
            or not name.lower().endswith('.fcad') or not name.isprintable()
            or any(c in name for c in '<>:"/\\|?*') or any(part in ('', '.', '..') for part in name.split('/'))
            or _DEVICES.fullmatch(name.split('.', 1)[0].rstrip(' '))):
        raise ValueError('A package requires a portable .fcad filename.')
    return name


def _digest(value):
    if not isinstance(value, str) or _SHA.fullmatch(value) is None:
        raise ValueError('A package revision digest is missing or invalid.')
    return value


@dataclass(frozen=True, order=True)
class Pin:
    name: str
    digest: str

    def __post_init__(self):
        _safe_basename(self.name)
        _digest(self.digest)

    @property
    def entry(self):
        return f'sources/{self.digest}/{self.name}'


def _references(data):
    with _snapshot_archive(BytesIO(data)) as (manifest, _, _):
        if manifest.get('sketch_draft') is not None:
            raise ValueError('Finish the sketch and save the project before creating a package.')
        return _references_in_manifest(manifest)


def _references_in_manifest(manifest):
    pins = set()
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for step in graph['features']:
            if not isinstance(step, dict) or step.get('kind') not in PINNED_FEATURE_KINDS:
                continue
            args = step.get('parameters')
            if not isinstance(args, dict):
                raise ValueError('The source link cannot be read from saved history.')
            pins.add(Pin(args.get('basename'), args.get('revision')))
            if len(pins) > MAX_PINS:
                raise ValueError('A package supports at most 16 linked revisions including Undo history.')
    # An archive must stay extractable on case-insensitive filesystems, too.
    if len({pin.entry.casefold() for pin in pins}) != len(pins):
        raise ValueError('Two linked sources would use the same portable filename.')
    return tuple(sorted(pins))


def _read_local(path, maximum, expected=None):
    raw = os.fspath(path)
    path = Path(raw)
    if not path.is_absolute() or raw.startswith(('//', '\\\\')) or path.is_symlink() or path.parent.resolve() != path.parent:
        raise ValueError('Select a regular local file, not a linked path.')
    with _reviewed_file(path, expected) as opened:
        state = os.fstat(opened.fileno())
        if not 0 < state.st_size <= maximum or state.st_nlink != 1:
            raise ValueError('The file is linked, empty or too large to package.')
        data = opened.read(maximum + 1)
        if len(data) != state.st_size:
            raise ValueError('The file changed while preparing the package.')
    return data, _identity(state)


@dataclass(frozen=True)
class ExportReview:
    project: Path
    stamp: tuple
    pins: tuple[Pin, ...]


def review_export(path):
    path = Path(path)
    _safe_basename(path.name)
    data, stamp = _read_local(path, MAX_PROJECT_BYTES)
    return ExportReview(path, stamp, _references(data))


def validate_pin(path, pin):
    path = Path(path)
    if path.name != pin.name:
        raise ValueError(f'Select the saved revision named {pin.name}.')
    data, stamp = _read_local(path, MAX_PIN_BYTES)
    if sha256(data).hexdigest() != pin.digest:
        raise ValueError(f'{pin.name} does not match the pinned revision.')
    if _references(data):
        raise ValueError('Nested linked source histories cannot be included in this package.')
    load_snapshot(BytesIO(data))
    return stamp


def _append_zip(target, root_data, sources, current):
    if target.suffix.lower() != PACKAGE_SUFFIX or not target.is_absolute():
        raise ValueError('Choose an absolute .fcadpack destination.')
    parent = target.parent
    if (parent.resolve(strict=True) != parent or not parent.is_dir()
            or os.fspath(parent).startswith(('//', '\\\\'))):
        raise ValueError('Choose a regular local package destination folder.')
    initial_dir = parent.stat()
    if not current():
        raise ValueError('The project changed. Review the package again.')
    archive_bytes = len(root_data.data) + sum(len(data) for _, data in sources)
    if archive_bytes > MAX_PACKAGE_BYTES:
        raise ValueError('The project and its linked sources exceed the package limit.')

    def stamp(info):
        return info.st_dev, info.st_ino

    metadata = {'format': PACKAGE_FORMAT, 'version': 1,
                'project': {'name': root_data.name, 'digest': sha256(root_data.data).hexdigest()},
                'sources': [{'name': pin.name, 'digest': pin.digest} for pin, _ in sources]}
    initial = None
    created = False
    try:
        # Stage privately next to the file, then publish by no-replace
        # hard link. No existing package or project file is overwritten.
        initial = parent / f'.fcad-package-{uuid4().hex}.tmp'
        with initial.open('xb') as staged:
            created = True
            with ZipFile(staged, 'w', compression=ZIP_STORED) as archive:
                archive.writestr('manifest.json', json.dumps(metadata, ensure_ascii=False))
                archive.writestr(f'project/{root_data.name}', root_data.data)
                for pin, data in sources:
                    archive.writestr(pin.entry, data)
            staged.flush()
            os.fsync(staged.fileno())
        if (stamp(parent.stat()) != stamp(initial_dir) or parent.resolve() != parent or not current()):
            raise ValueError('The project or destination changed. Review the package again.')
        os.link(initial, target, follow_symlinks=False)
        return target
    finally:
        if created:
            initial.unlink(missing_ok=True)


@dataclass(frozen=True)
class _Root:
    name: str
    data: bytes


def export_package(review, selections, target, current=lambda: True):
    project, _ = _read_local(review.project, MAX_PROJECT_BYTES, review.stamp)
    load_snapshot(BytesIO(project))
    if _references(project) != review.pins or set(selections) != set(review.pins):
        raise ValueError('Every pinned source must be explicitly selected.')
    sources = []
    for pin in review.pins:
        path, stamp = selections[pin]
        if Path(path).name != pin.name:
            raise ValueError('A selected source no longer has the pinned filename.')
        data, _ = _read_local(path, MAX_PIN_BYTES, stamp)
        if sha256(data).hexdigest() != pin.digest or _references(data):
            raise ValueError(f'{pin.name} does not match the supported pinned revision.')
        sources.append((pin, data))

    def still_current():
        if not current():
            return False
        with _reviewed_file(review.project, review.stamp):
            pass
        for path, stamp in selections.values():
            with _reviewed_file(path, stamp):
                pass
        return True

    return _append_zip(Path(target), _Root(review.project.name, project), sources, still_current)


@dataclass(frozen=True)
class ImportReview:
    package: Path
    stamp: tuple
    project: str
    pins: tuple[Pin, ...]


def _manifest_pin(row):
    if not isinstance(row, dict) or set(row) != {'name', 'digest'}:
        raise ValueError('Invalid native package file manifest.')
    return Pin(row['name'], row['digest'])


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('The native package manifest contains duplicate fields.')
        result[key] = value
    return result


@contextmanager
def _read_package(handle):
    try:
        with ZipFile(handle, 'r') as archive:
            entries = archive.infolist()
            listing = {entry.filename: entry for entry in entries}
            if (not 2 <= len(entries) <= MAX_PINS + 2 or len(listing) != len(entries)
                    or sum(e.file_size for e in entries) > MAX_PACKAGE_BYTES + _MANIFEST_LIMIT
                    or any(e.is_dir() or e.flag_bits & 1 or e.compress_type != ZIP_STORED
                           or S_IFMT(e.external_attr >> 16) not in (0, S_IFREG) for e in entries)):
                raise ValueError('Unsupported native package contents.')
            metadata = listing.get('manifest.json')
            if metadata is None or metadata.file_size > _MANIFEST_LIMIT:
                raise ValueError('The native package manifest is missing or too large.')
            manifest = json.loads(archive.read(metadata), object_pairs_hook=_unique_json_object)
            if (not isinstance(manifest, dict) or set(manifest) != {'format', 'version', 'project', 'sources'}
                    or manifest['format'] != PACKAGE_FORMAT or type(manifest['version']) is not int
                    or manifest['version'] != 1 or not isinstance(manifest['sources'], list)
                    or len(manifest['sources']) > MAX_PINS):
                raise ValueError('Unsupported FluentCAD package format.')
            root = _manifest_pin(manifest['project'])
            pins = tuple(sorted(_manifest_pin(row) for row in manifest['sources']))
            if len({pin.entry.casefold() for pin in pins}) != len(pins):
                raise ValueError('Native package contains duplicate source revisions.')
            root_path = f'project/{root.name}'
            if set(listing) != {'manifest.json', root_path, *(pin.entry for pin in pins)}:
                raise ValueError('Native package contains files outside its manifest.')
            if (not 0 < listing[root_path].file_size <= MAX_PROJECT_BYTES
                    or any(not 0 < listing[pin.entry].file_size <= MAX_PIN_BYTES for pin in pins)):
                raise ValueError('A project or linked revision is empty or too large.')
            yield archive, root, pins
    except (BadZipFile, UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError('The selected FluentCAD package cannot be read.') from error


def review_import(path):
    path = Path(path)
    if (path.suffix.lower() != PACKAGE_SUFFIX or not path.is_absolute() or path.parent.resolve() != path.parent
            or os.fspath(path).startswith(('//', '\\\\'))):
        raise ValueError('Choose a local FluentCAD package.')
    with _reviewed_file(path) as handle:
        state = os.fstat(handle.fileno())
        if not 0 < state.st_size <= MAX_PACKAGE_BYTES + 2 * _MANIFEST_LIMIT:
            raise ValueError('The FluentCAD package is empty or too large.')
        stamp = _identity(state)
        with _read_package(handle) as (_, root, pins):
            return ImportReview(path, stamp, root.name, pins)


def unpack_package(review, folder, current=lambda: True):
    parent = Path(folder)
    if (not parent.is_absolute() or parent.resolve(strict=True) != parent or not parent.is_dir()
            or os.fspath(parent).startswith(('//', '\\\\')) or not current()):
        raise ValueError('Choose a regular local extraction folder.')
    directory_state = parent.stat()
    with _reviewed_file(review.package, review.stamp) as handle, _read_package(handle) as (archive, root, pins):
        if root.name != review.project or pins != review.pins:
            raise ValueError('The package changed. Review it again.')
        project = archive.read(f'project/{root.name}')
        if sha256(project).hexdigest() != root.digest or _references(project) != pins:
            raise ValueError('The project digest or pinned revisions do not match the package.')
        load_snapshot(BytesIO(project))
        sources = []
        for pin in pins:
            data = archive.read(pin.entry)
            if sha256(data).hexdigest() != pin.digest or _references(data):
                raise ValueError(f'The packaged source {pin.name} does not match its saved revision.')
            load_snapshot(BytesIO(data))
            sources.append((pin, data))
    return _publish_reviewed_bundle(parent, root.name, project, sources, current,
                                    directory_state=directory_state)


def _publish_reviewed_bundle(parent, name, project, sources, current, *, directory_state=None):
    """Make a verified bundle visible only after its complete pin set is durable."""
    _safe_basename(name)
    parent = Path(parent)
    if directory_state is None:
        directory_state = parent.stat()

    def still_current():
        reviewed = parent.stat()
        return ((reviewed.st_dev, reviewed.st_ino) == (directory_state.st_dev, directory_state.st_ino)
                and parent.is_absolute() and parent.resolve() == parent and parent.is_dir()
                and not os.fspath(parent).startswith(('//', chr(92) * 2)) and current())

    if not still_current():
        raise ValueError('The target folder changed. Review the package again.')
    # Exclusive random directory: never overwrite existing designs or pick
    # a directory name supplied by an archive. Publish the project last.
    output = Path(tempfile.mkdtemp(prefix='FluentCAD-', dir=parent))
    files, directories = [], [output]

    def write(path, data):
        with path.open('xb') as file:
            files.append(path)
            file.write(data)
            file.flush()
            os.fsync(file.fileno())

    try:
        if not still_current():
            raise ValueError('The target folder changed. Review the package again.')
        if sources:
            container = output / 'Sources'
            container.mkdir()
            directories.append(container)
            for pin, data in sources:
                version = container / pin.digest
                if version not in directories:
                    version.mkdir()
                    directories.append(version)
                write(version / pin.name, data)
        staging = output / '.project.pending'
        write(staging, project)
        if not still_current():
            raise ValueError('The target folder changed. Review the package again.')
        project_path = output / name
        os.link(staging, project_path, follow_symlinks=False)
        files.append(project_path)
        if not still_current():
            raise ValueError('The target folder changed. Review the package again.')
        staging.unlink()
        return project_path
    except BaseException:
        for path in reversed(files):
            path.unlink(missing_ok=True)
        for directory in reversed(directories):
            try:
                directory.rmdir()
            except OSError:
                pass
        raise
