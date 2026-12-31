"""Read local Fusion distributed archives. Never extract member paths to disk."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
from io import BytesIO
import json
from pathlib import PureWindowsPath
import stat
import struct
from typing import TYPE_CHECKING
import unicodedata
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
import zlib

if TYPE_CHECKING:
    from UI.model.feature_graph import FeatureGraph


_MIB = 1024 * 1024
_MAX_BYTES = 128 * _MIB
_MAX_EXPANDED = 256 * _MIB
_MAX_ENTRIES = 4096
_MAX_DOCUMENTS = 128
_MAX_JSON = 4 * _MIB
_MANIFEST = 'Manifest.json'
_DESCRIPTION = 'DesignDescription.json'


def _path_key(name):
    # orig_filename retains NULs and backslashes that ZipInfo normalizes on Windows.
    fields = name.removesuffix('/').split('/')
    if (len(name) > 1024 or not name.isprintable() or '\\' in name or ':' in name
            or any(not item or item.endswith((' ', '.')) or PureWindowsPath(item).is_reserved()
                   for item in fields)):
        raise ValueError('Unsafe member path in Fusion archive.')
    return unicodedata.normalize('NFC', '/'.join(fields)).casefold()


@contextmanager
def _archive(data, *, nested=False):
    if not isinstance(data, bytes) or not data.startswith(b'PK\x03\x04'):
        raise ValueError('Expected a Fusion ZIP archive.')
    if len(data) > _MAX_BYTES:
        raise ValueError('Fusion archive is too large.')
    # Bound the central directory before zipfile allocates a ZipInfo per entry.
    # Split and ZIP64 directories are outside the supported archive limits.
    end = data.rfind(b'PK\x05\x06', max(0, len(data) - 65557))
    if end < 0 or end + 22 > len(data):
        raise ValueError('Incomplete Fusion ZIP directory.')
    disk, start, local, count, size, offset, comment = struct.unpack_from('<4H2IH', data, end + 4)
    if (disk or start or count != local or count > _MAX_ENTRIES or size > 2 * _MIB
            or offset + size != end or end + 22 + comment != len(data)):
        raise ValueError('Invalid or oversized Fusion ZIP directory.')
    try:
        with ZipFile(BytesIO(data)) as archive:
            if len(archive.infolist()) != count:
                raise ValueError('Inconsistent Fusion ZIP entry count.')
            paths = set()
            total = 0
            previous_end = 0
            for info in sorted(archive.infolist(), key=lambda item: item.header_offset):
                key = _path_key(info.orig_filename)
                if key in paths:
                    raise ValueError('Duplicate member path in Fusion archive.')
                paths.add(key)
                mode = stat.S_IFMT(info.external_attr >> 16)
                if (mode not in (0, stat.S_IFDIR if info.is_dir() else stat.S_IFREG)
                        or info.flag_bits & 1 or info.is_dir() and info.file_size):
                    raise ValueError('Unsupported encrypted or special Fusion ZIP entry.')
                # Check local names too, including entries handed directly to
                # a different ZIP implementation (native Zstandard reader).
                pos = info.header_offset
                if (pos < previous_end or pos + 30 > offset or data[pos:pos+4] != b'PK\x03\x04'):
                    raise ValueError('Invalid or overlapping Fusion ZIP entries.')
                flags, method = struct.unpack_from('<HH', data, pos + 6)
                length, extra = struct.unpack_from('<HH', data, pos + 26)
                name = data[pos+30:pos+30+length].decode('utf-8' if flags & 0x800 else 'cp437')
                previous_end = pos + 30 + length + extra + info.compress_size
                if (previous_end > offset or name != info.orig_filename or flags != info.flag_bits
                        or method != info.compress_type):
                    raise ValueError('Inconsistent Fusion ZIP local header.')
                # Modern F3D files can use Zstandard. We pass the entire inner
                # ZIP unchanged to the native reader, which supports method 93.
                if info.compress_type not in (ZIP_STORED, ZIP_DEFLATED) and not (
                        nested and info.compress_type == 93):
                    raise ValueError('Unsupported Fusion archive compression.')
                total += info.file_size
                if (info.file_size > _MAX_BYTES or total > _MAX_EXPANDED
                        or info.compress_size > len(data)):
                    raise ValueError('Fusion ZIP entries are too large.')
            yield archive, total
    except (BadZipFile, EOFError, OSError, RuntimeError, UnicodeError, struct.error, zlib.error) as exc:
        raise ValueError('Corrupt or unreadable Fusion archive.') from exc


def container_format(data, reported):
    """The APS fileType may describe the inner design of a distributed archive."""
    if not data.startswith(b'PK\x03\x04'):
        return reported
    with _archive(data, nested=True) as (archive, _):
        names = set(archive.namelist())
        if _MANIFEST in names and _DESCRIPTION in names:
            return 'f3z'
        if 'Manifest.dat' in names:
            return 'f3d'
    return reported


def _read(archive, entry):
    with archive.open(entry) as source:
        raw = source.read(entry.file_size + 1)
    if len(raw) != entry.file_size:
        raise ValueError('Incomplete Fusion ZIP entry.')
    return raw


def _documents(data):
    metadata, files = {}, {}
    expanded = 0
    with _archive(data) as (archive, _):
        for entry in archive.infolist():
            name = entry.filename
            if name in (_MANIFEST, _DESCRIPTION):
                if entry.file_size > _MAX_JSON:
                    raise ValueError('F3Z metadata is too large.')
                metadata[name] = _read(archive, entry)
            elif name.casefold().endswith('.f3d'):
                if len(files) >= _MAX_DOCUMENTS:
                    raise ValueError('Too many F3D documents in the F3Z archive.')
                raw = _read(archive, entry)
                with _archive(raw, nested=True) as (inner, size):
                    if 'Manifest.dat' not in inner.namelist():
                        raise ValueError(f'Missing F3D manifest in {name}.')
                    expanded += size
                    if expanded > _MAX_EXPANDED:
                        raise ValueError('Nested F3D documents are too large.')
                files[name] = raw
    if not files:
        raise ValueError('The F3Z archive contains no F3D documents.')
    return files, metadata


def parts(data: bytes) -> list[tuple[str, bytes]]:
    """Return unmodified F3D candidates by full archive path, even without a usable root."""
    files, _ = _documents(data)
    return list(files.items())


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate F3Z metadata key.')
        result[key] = value
    return result


def _object(metadata, name):
    if name not in metadata:
        raise ValueError(f'Missing {name}. Cannot establish the F3Z assembly root and references.')
    try:
        value = json.loads(metadata[name].decode('utf-8-sig'), object_pairs_hook=_unique)
    except (ValueError, RecursionError) as exc:
        raise ValueError(f'Invalid or duplicate data in {name}.') from exc
    if not isinstance(value, dict):
        raise ValueError(f'Invalid F3Z {name}.')
    return value


def _references(files, metadata):
    root = _object(metadata, _MANIFEST).get('root')
    if not isinstance(root, str) or root not in files:
        raise ValueError('Manifest.json does not identify an available F3D root document.')
    description = _object(metadata, _DESCRIPTION)
    graphs = description['designDescription']['designGraphs']
    if not isinstance(graphs, list) or len(graphs) != 1:
        raise ValueError('Expected one unambiguous F3Z design graph.')
    graph = graphs[0]
    objects = {}
    for item in graph['designObjects']:
        key, path = item['id'], item['relativePath']
        if (type(key) is not int or key < 0 or key in objects or path not in files
                or item['contentType'] != 'f3d' or item.get('downloadAs', path) != path):
            raise ValueError('Missing, duplicate or inconsistent F3Z design object.')
        if isinstance(item.get('rootFile'), bool) and item['rootFile'] != (path == root):
            raise ValueError('Conflicting F3Z root file flags.')
        objects[key] = item
    roots = graph['rootIds']
    if (not isinstance(roots, list) or len(roots) != 1 or type(roots[0]) is not int
            or roots[0] not in objects or objects[roots[0]]['relativePath'] != root):
        raise ValueError('Conflicting or ambiguous F3Z assembly root.')
    if len(objects) != len(files) or {v['relativePath'] for v in objects.values()} != files.keys():
        raise ValueError('F3Z document list and design graph disagree.')
    # Only direct external placements are represented by this importer.
    # A DERIVED dependency is a source of features, never an occurrence.
    paths, roles = {}, {}
    for key, item in objects.items():
        refs = item['references']
        if not isinstance(refs, list) or (key != roots[0] and refs):
            raise ValueError('Nested or cyclic F3Z assemblies cannot yet be represented.')
        for group in refs:
            if group['type'] != 'XREF':
                raise ValueError('Only direct F3Z XREF placements are supported.')
            ids = group['ids']
            if not isinstance(ids, list) or not ids:
                raise ValueError('Empty F3Z reference group.')
            for target in ids:
                if type(target) is not int or target not in objects or target == key:
                    raise ValueError('Unresolved or cyclic F3Z reference.')
                target_item = objects[target]
                path = target_item['relativePath']
                name = target_item.get('displayName') or path.rsplit('/', 1)[-1][:-4]
                if not isinstance(name, str) or not name.strip() or not name.isprintable():
                    raise ValueError('Invalid F3Z component name.')
                paths[path] = name
            targets = set(ids)
            for relation in group.get('relationships', []):
                target = relation['id']
                role = relation['metadata']['neutronRole']
                if (type(target) is not int or target not in targets or not isinstance(role, str)
                        or not role or role in roles):
                    raise ValueError('Inconsistent or duplicate F3Z occurrence role.')
                roles[role] = objects[target]['relativePath']
    if paths.keys() != files.keys() - {root}:
        raise ValueError('F3Z contains unreferenced documents.')
    return root, paths, roles


def read_graph(data: bytes, read_part: Callable[[bytes], FeatureGraph]) -> FeatureGraph:
    """Import a confirmed single design or a flat assembly with verified native placements."""
    files, metadata = _documents(data)
    try:
        root, paths, roles = _references(files, metadata)
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError('Invalid design objects or references in DesignDescription.json.') from exc
    if not paths:
        return read_part(files[root])
    from UI.model.f3z_import_assembly import assemble

    try:
        return assemble(data, files, root, paths, roles, read_part)
    except (ValueError, RuntimeError, OSError) as exc:
        raise ValueError(f'Cannot restore the F3Z assembly. {exc} Open the F3D documents separately.') from exc
