"""Read-only structural checks for local Fusion solid design exports."""

from contextlib import contextmanager
from io import BytesIO
from lzma import LZMAError
from pathlib import Path
import re
import struct
from zipfile import BadZipFile, ZipFile
import zlib


def _field(text, encoding='ascii'):
    return len(text).to_bytes(4, 'little') + text.encode(encoding)


_DOCUMENT = _field('FusionDocType') + _field('.f3d', 'utf-16le')
_STREAM = re.compile(r'([^/]+)/((Design|FusionDesignSegmentType)\d*)/(?:Meta|Bulk)Stream\.dat')
_GEOMETRY = _field('Geometry')
_COMPONENTS = _field('ComponentsRoot')
_GUID = rb'(?:[0-9a-fA-F-]\0){36}'
_ASSET_ID = re.compile(rb'\x24\0\0\0' + _GUID)
# A counted UTF-16 file name distinguishes the solid from its optional .smbh history.
_BREP = re.compile(rb'\x2d\0\0\0(B\0R\0E\0P\0\.\0' + _GUID + rb'\.\0s\0m\0b\0)')
_ASM_HEADER = b'ASM BinaryFile'
_ASM_END = b'\x0e\x03End\x0e\x02of\x0e\x03ASM\r\x04data'


def _reference(stem, extension):
    def literal(text):
        return re.escape(text.encode('utf-16le'))
    return re.compile(literal(stem + '.') + _GUID + literal('.' + extension))


_RESOURCES = (
    ('Breps.BlobParts', _reference('BREP', 'smbh')),
    ('ProteinAssets.BlobParts', _reference('ProteinAsset', 'protein')),
    ('DesignConfigurationTable.BlobParts', _reference('DesignConfigurationTable', 'dsgcfg')),
    ('DesignConfigurationTable.BlobParts', _reference('DesignConfigurationRule', 'dsgcfgrule')),
)


def _blocks(stream):
    """Keep enough overlap for a split BREP reference."""
    tail = b''
    while block := stream.read(1024 * 1024):
        yield tail + block
        tail = block[-160:]


def _manifest(member, name):
    with member(name) as stream:
        data = stream.read(8 * 1024 * 1024)
        if stream.read(1):
            raise ValueError('F3D manifest is too large.')
        return data


def _check_asset(document, manifest, asset, kinds):
    # The asset manifest starts with the asset name and ID. Both are recorded
    # in the document manifest, independently of the Fusion version string.
    name = _field(asset.partition('[')[0], 'utf-16le')
    identity = _ASSET_ID.match(manifest, len(name))
    if (not manifest.startswith(name) or name not in document or not identity
            or identity[0] not in document or _field('FusionAssetType') not in manifest
            or any(_field(kind) not in manifest for kind in kinds)):
        raise ValueError('Missing or unrelated F3D design asset.')


def _check_design(member, design, kind, *, exported):
    header = _field(kind)
    with member(design + '/MetaStream.dat') as stream:
        if stream.read(len(header)) != header or not any(_GEOMETRY in block for block in _blocks(stream)):
            raise ValueError('Invalid F3D design metadata.')
    names = set()
    resources = set()
    components = False
    with member(design + '/BulkStream.dat') as stream:
        # The first record starts with a counted decimal string.
        size = int.from_bytes(stream.read(4), 'little')
        if not 0 < size <= 32 or not stream.read(size).isdigit():
            raise ValueError('Invalid F3D model stream header.')
        for block in _blocks(stream):
            components |= _COMPONENTS in block
            names.update(match.decode('utf-16le') for match in _BREP.findall(block))
            if exported:
                for directory, pattern in _RESOURCES:
                    resources.update(directory + '/' + match.decode('utf-16le') for match in pattern.findall(block))
    if not components or not names:
        raise ValueError('Missing F3D solid model data.')
    if exported:
        asset = design.partition('/')[0]
        if not any(path.endswith('.protein') for path in resources):
            raise ValueError('Missing F3D appearance reference.')
        if not any(path.endswith('.smbh') for path in resources):
            raise ValueError('Missing F3D design history.')
        for path in resources:
            if path.endswith('.smbh'):
                _check_solid(member, asset + '/' + path, exported=True, history=True)
                continue
            with member(asset + '/' + path) as stream:
                if path.endswith('.protein'):
                    data = stream.read(8 * 1024 * 1024)
                    with ZipFile(BytesIO(data)) as package:
                        if package.testzip() or not any(n.endswith('/AssetData/AssetTableOfContents.bin')
                                                       for n in package.namelist()):
                            raise ValueError('Invalid F3D material library.')
                elif not stream.read(1):
                    raise ValueError('Missing F3D resource data.')
    return names


def _check_solid(member, name, *, exported, history=False):
    with member(name) as stream:
        if stream.read(len(_ASM_HEADER)) != _ASM_HEADER:
            raise ValueError('Invalid F3D solid header.')
        if exported:
            header = stream.read(17)
            if (len(header) != 17 or header[:1] != b'4'
                    or struct.unpack_from('<I', header, 13)[0] != (3 if history else 2)):
                raise ValueError('Unexpected desktop ASM layout.')
        body = lump = False
        last = b''
        for last in _blocks(stream):
            body |= b'\r\x04body' in last
            lump |= b'\r\x04lump' in last
        if not body or (exported and not lump) or not last.endswith(_ASM_END):
            raise ValueError('Missing or incomplete F3D solid.')


def _validate(archive, *, exported):
    remaining = set()
    designs = {}
    for info in archive.infolist():
        name = info.filename
        if (name in remaining or '\0' in info.orig_filename or ':' in name
                or any(part in ('', '.', '..') for part in name.removesuffix('/').split('/'))):
            raise ValueError('Ambiguous F3D archive entry.')
        remaining.add(name)
        if exported:
            parent = name.rstrip('/').rpartition('/')[0]
            if parent and (parent + '/' not in remaining or not archive.getinfo(parent + '/').is_dir()):
                raise ValueError('Missing explicit F3D parent directory.')
            if info.is_dir() and not info.external_attr & 0x10:
                raise ValueError('Missing F3D directory attribute.')
        match = _STREAM.fullmatch(name)
        if match:
            designs.setdefault(match[1], {})[match[2]] = match[3]

    @contextmanager
    def member(name):
        # Drain even partially inspected streams to check CRC without inflating
        # the entire archive a second time.
        remaining.discard(name)
        info = archive.getinfo(name)
        with archive.open(info) as stream:
            yield stream
            while stream.read(1024 * 1024):
                pass
            if stream.tell() != info.file_size:
                raise ValueError('Incomplete F3D archive entry.')

    document = _manifest(member, 'Manifest.dat')
    version_size = int.from_bytes(document[:4], 'little')
    if not version_size or not document.startswith(_DOCUMENT, 4 + version_size):
        raise ValueError('Missing F3D document type.')
    if not designs:
        raise ValueError('Missing F3D design stream.')
    for asset, directories in designs.items():
        _check_asset(document, _manifest(member, asset + '/Manifest.dat'), asset, directories.values())
        solids = set()
        for directory, kind in directories.items():
            solids.update(_check_design(member, asset + '/' + directory, kind, exported=exported))
        for name in solids:
            _check_solid(member, asset + '/Breps.BlobParts/' + name, exported=exported)
    for name in tuple(remaining):
        with member(name):
            pass


def validate_f3d(path: str | Path, *, exported=False) -> None:
    """Raise ValueError for unreadable or inconsistent F3D solid archives.

    These checks do not establish geometry validity or compatibility with Fusion.
    """
    try:
        with Path(path).open('rb') as source:
            # ZipFile also accepts archives appended to an unrelated file.
            if source.read(4) != b'PK\x03\x04':
                raise ValueError('Expected an F3D ZIP archive.')
            with ZipFile(source) as archive:
                _validate(archive, exported=exported)
    except (OSError, EOFError, BadZipFile, RuntimeError, KeyError, struct.error, zlib.error, LZMAError) as exc:
        raise ValueError('Cannot read the F3D archive or its model data.') from exc
