"""Complete a generated Fusion document for the desktop serializer."""

from pathlib import Path, PurePosixPath
import re
from shutil import copyfileobj
from struct import pack, pack_into, unpack_from
import sys
from uuid import uuid4
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

from UI.model.f3d_asm import desktop_solid


_ASSET = 'FusionAssetName[Active]/'
_DESIGN = _ASSET + 'FusionDesignSegmentType1/'
_ACT = _ASSET + 'FusionACTSegmentType1/'
_BROWSER = _ASSET + 'FusionBrowserSegmentType1/'
_GUID = rb'(?:[0-9a-fA-F-]\0){36}'
_PROTEIN = re.compile('ProteinAsset.'.encode('utf-16le').replace(b'.', rb'\.') + _GUID
                      + rb'\.\0p\0r\0o\0t\0e\0i\0n\0')
_MATERIAL_IDS = ('7A10CB04-9A29-4C26-866B-1A4140DB6D0C', '06F07DCE-9306-4267-86BA-B4105F37997B')
# The exporter is pinned to cadmpeg 0.7.19. Its generated documents reuse
# five placeholders, including the asset id shared by the two manifests and
# the per-design id referenced in the ACT stream.
_IDS = tuple(f'00000000-0000-4000-8000-{i:012d}'.encode('utf-16le') for i in range(1, 6))
_FIELDS = {
    'Manifest.dat': (0, 1, 2),
    _ASSET + 'Manifest.dat': (2, 3, 4),
    _ACT + 'BulkStream.dat': (3,),
}


def _entry(name, *, directory=False):
    entry = ZipInfo(name)
    entry.create_system = 3
    entry.create_version = 46
    entry.extract_version = 10 if directory else 20
    entry.external_attr = 0x41FD0010 if directory else 0x81B40000
    if not directory:
        entry.compress_type = ZIP_DEFLATED
    return entry


def _material(data, *, sketch_only=False, generated_history=False):
    """Resolve the generated ProteinAssetManager to the bundled CC0 default material."""
    root = Path(sys._MEIPASS) if hasattr(sys, '_MEIPASS') else Path(__file__).resolve().parents[3]
    package = root / 'integrations/fusion_archive/base.protein'
    link = _PROTEIN.search(data)
    if not link or b'ProteinAssetManager' not in data[:link.start()]:
        raise ValueError('Missing Fusion material manager.')
    old_ids = re.findall(_GUID, data[data.index(b'ProteinAssetManager'):link.start()])
    expected = _MATERIAL_IDS[:1] if sketch_only else _MATERIAL_IDS
    if len(old_ids) != len(expected) or len(set(old_ids)) != len(old_ids):
        raise ValueError('Unexpected Fusion material bindings.')
    # In a synthesized history, only the manager and paired GUID fields
    # on the bodies are material references. An arbitrary sketch name or
    # a parameter comment may contain the same GUID or material name.
    split = link.start() if generated_history else 0
    manager, records = data[:split], data[split:]
    suffix = pack('<I', 36) if generated_history else b''
    for old, new in zip(old_ids, expected, strict=True):
        manager = manager.replace(old, new.encode('utf-16le'))
        records = records.replace(old + suffix, new.encode('utf-16le') + suffix)
    old = 'PrismMaterial-022'.encode('utf-16le')
    new = 'PrismMaterial-018'.encode('utf-16le')
    if generated_history:
        prefix = _GUID + re.escape(pack('<II', 0, 17))
        records = re.sub(b'(?<=' + prefix + b')' + re.escape(old), new, records)
    else:
        records = records.replace(old, new)
    data = manager + records
    name = _ASSET + 'ProteinAssets.BlobParts/' + link.group().decode('utf-16le')
    return data, name, package


_PARAMETERS = b'B0556F58-EE09-46A7-B18F-E296F48E5B13'


def _desktop_parameters(meta, bulk):
    """Convert the generated empty parameter collection v4 to v3.

    v4 has an extra 32-bit field before the collection size. Both primary
    and secondary indices contain absolute byte offsets into BulkStream.
    """
    header = meta.index(pack('<II', 1234, 8))
    data = bytearray(meta)
    cursor = header + 16

    def count():
        nonlocal cursor
        size, = unpack_from('<I', meta, cursor)
        cursor += 4
        return size

    def string():
        nonlocal cursor
        size = count()
        cursor += size
        return meta[cursor-size:cursor]

    if string() != b'FusionDesignSegmentType' or string() != b'Fusion':
        raise ValueError('Unexpected Fusion design segment.')
    cursor += 8
    row_id = None
    for index in range(count()):
        guid = string()
        string()  # parent type
        version_pos = cursor
        version = count()
        module = string()
        size = count()
        if guid.upper() == _PARAMETERS:
            if row_id is not None or (version, module, size) != (4, b'CommonData', 1):
                raise ValueError('Unexpected Fusion parameter schema.')
            pack_into('<I', data, version_pos, 3)
            row_id, = unpack_from('<Q', meta, cursor)
            type_id = str(256 + index).encode('ascii')
        cursor += 8 * size
    named = count()
    cursor += 8 * named
    cut = None
    offsets = []
    for primary in (True, False):
        for _ in range(count()):
            row, offset = unpack_from('<QQ', meta, cursor)
            if primary and row == row_id:
                record = bulk[offset:offset+61]
                if (cut is not None or len(record) != 61
                        or not record.startswith(pack('<I', 3) + type_id + pack('<Q', row))
                        or record[26:34] != bytes(8) or record[46:50] != bytes(4)
                        or record[34] != 1 or record[50] != 1):
                    raise ValueError('Unexpected Fusion parameter data.')
                cut = offset + 26
            if (offset + 15 > len(bulk) or bulk[offset:offset+4] != pack('<I', 3)
                    or bulk[offset+7:offset+15] != pack('<Q', row)):
                raise ValueError('Invalid Fusion bulk index.')
            offsets.append((cursor + 8, offset))
            cursor += 16
    if cut is None:
        raise ValueError('Missing Fusion parameter collection.')
    for pos, offset in offsets:
        if offset > cut:
            pack_into('<Q', data, pos, offset - 4)
    return bytes(data), bulk[:cut] + bulk[cut+4:]


def _desktop_segments(raw, updated, *, history_converter=None, asset_id=None):
    """Emit the two-segment document layout used by Fusion 2703.1.20.

    The document and stream schemas are 20 and 8 in both profiles. The
    browser cache added in later archives must not be listed on its own.
    """
    for name in ('Manifest.dat', _DESIGN + 'MetaStream.dat', _ACT + 'MetaStream.dat'):
        data = updated[name] if name in updated else raw.read(name)
        schema = 20 if name == 'Manifest.dat' else 8
        source = pack('<4I', 1234, schema, 36, (2704 << 18) | (1 << 6))
        if data.count(source) != 1:
            raise ValueError('Unexpected Fusion serializer generation.')
        updated[name] = data.replace(source, pack('<4I', 1234, schema, 20, (2703 << 18) | (1 << 6)))
        if schema == 8:
            addon = pack('<I', 9) + b'DataModel'
            if data.count(addon) != 3:
                raise ValueError('Unexpected Fusion base types.')
            updated[name] = updated[name].replace(addon, pack('<I', 10) + b'CommonData')
    meta, bulk = _DESIGN + 'MetaStream.dat', _DESIGN + 'BulkStream.dat'
    profiles = None
    if history_converter is None:
        updated[meta], updated[bulk] = _desktop_parameters(updated[meta], updated[bulk])
    else:
        updated[meta], updated[bulk], profiles = history_converter(updated[meta], updated[bulk], asset_id)
    # The desktop reader uses these two module versions to migrate each segment.
    for folder, app, server in ((_DESIGN, 5, 7), (_ACT, 1, 1)):
        meta = folder + 'MetaStream.dat'
        if not updated[meta].endswith(bytes(8)):
            raise ValueError('Unexpected Fusion migration data.')
        updated[meta] = updated[meta][:-4] + pack('<II11sII6sI', 2, 11, b'Application', app, 6, b'Server', server)
    name = _ASSET + 'Manifest.dat'
    stream = updated[name]
    registry = bytearray()
    for i, folder in enumerate((_DESIGN, _ACT, _BROWSER)):
        kind = folder.removeprefix(_ASSET).removesuffix('1/').encode('ascii')
        registry.extend(pack('<I', i) + (pack('<I', len(kind)) + kind) * 2)
        if i == 1:
            desktop = bytes(registry)
    suffix = pack('<III', 0, 7, 3) + registry
    if not stream.endswith(suffix):
        raise ValueError('Unexpected Fusion segment table.')
    updated[name] = stream[:-len(suffix)] + pack('<III', 0, 5, 2) + desktop
    return profiles


def package_design(source, target, *, history_converter=None, shifts=()):
    """Emit the folder table before the streams, preserving model payloads."""
    with ZipFile(source) as raw:
        members = {entry.filename: entry for entry in raw.infolist()}
        if len(members) != len(raw.infolist()):
            raise ValueError('Duplicate Fusion archive entry.')
        required = set(_FIELDS)
        for folder in (_DESIGN, _ACT, _BROWSER):
            required.update(folder + name for name in ('BulkStream.dat', 'MetaStream.dat'))
        if not required.issubset(members):
            raise ValueError('Incomplete Fusion design streams.')
        ids = [str(uuid4()).encode('utf-16le') for _ in _IDS]
        updated = {}
        for name, fields in _FIELDS.items():
            data = raw.read(name)
            for index in fields:
                if data.count(_IDS[index]) != 1:
                    raise ValueError('Unexpected Fusion document identifier.')
                data = data.replace(_IDS[index], ids[index])
            updated[name] = data
        bulk = _DESIGN + 'BulkStream.dat'
        updated[bulk], material_name, material = _material(
            raw.read(bulk), generated_history=history_converter is not None)
        profiles = _desktop_segments(raw, updated, history_converter=history_converter, asset_id=ids[2])
        offsets = None
        if profiles is not None:
            for suffix in ('.smb', '.smbh'):
                streams = [name for name in members if name.endswith(suffix)]
                if (len(streams) != 1 or not streams[0].startswith(_ASSET + 'Breps.BlobParts/')
                        or updated[bulk].count(PurePosixPath(streams[0]).name.encode('utf-16le')) != 1):
                    raise ValueError(f'Missing or inconsistent Fusion {suffix} stream.')
            if material_name in members:
                raise ValueError('Unexpected embedded Fusion material.')
            if shifts:
                from UI.model.f3d_coordinates import entity_offsets
                history, = [name for name in members if name.endswith('.smbh')]
                offsets = entity_offsets(raw.read(history), shifts)
        members = {name: info for name, info in members.items() if not name.startswith(_BROWSER)}
        # Desktop Fusion enumerates the asset and segment directories.
        # A collection of implicit ZIP parent paths is insufficient.
        folders = dict.fromkeys((_ASSET, _ASSET + 'Breps.BlobParts/', _ASSET + 'Images.BlobParts/',
                                 _ASSET + 'ProteinAssets.BlobParts/', _ASSET + 'DesignConfigurationTable.BlobParts/',
                                 _ASSET + 'OGS.BlobFolder/', _DESIGN, _ACT, _ASSET + 'Previews/'))
        for name in members:
            for parent in reversed(PurePosixPath(name).parents):
                if parent.parts:
                    folders[str(parent) + '/'] = None
        with ZipFile(target, 'x') as out:
            for name in folders:
                out.writestr(_entry(name, directory=True), b'')
            out.writestr(_entry(material_name), material.read_bytes())
            for name, entry in members.items():
                if entry.is_dir():
                    continue
                if name.endswith(('.smb', '.smbh')):
                    data = desktop_solid(raw.read(name), history=name.endswith('.smbh'),
                                         profiles=profiles, offsets=offsets)
                    out.writestr(_entry(name), data)
                elif name in updated:
                    out.writestr(_entry(name), updated[name])
                else:
                    with raw.open(entry) as src, out.open(_entry(name), 'w') as dst:
                        copyfileobj(src, dst)
