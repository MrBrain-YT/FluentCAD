"""Official slicer catalog and non-executing portable installer."""

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import stat
import sys
import tempfile
from urllib.error import HTTPError
from urllib.parse import unquote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import ZipFile


@dataclass(frozen=True)
class Slicer:
    label: str
    official_url: str
    executable_names: tuple[str, ...]
    github: str | None = None
    managed_portable: bool = False


SLICERS = {
    'orca': Slicer('OrcaSlicer', 'https://github.com/OrcaSlicer/OrcaSlicer/releases',
                   ('orca-slicer.exe', 'orcaslicer.exe'), 'OrcaSlicer/OrcaSlicer', True),
    'bambu': Slicer('Bambu Studio', 'https://github.com/bambulab/BambuStudio/releases',
                    ('bambu-studio.exe', 'bambustudio.exe'), 'bambulab/BambuStudio', True),
    'anycubic': Slicer('Anycubic Slicer Next', 'https://www.anycubic.com/slicerNextDownload',
                       ('anycubicslicernext.exe', 'anycubic-slicer-next.exe', 'anycubic-slicer.exe', 'anycubicslicer.exe')),
}

MAX_CATALOG = 8 * 1024 ** 2
MAX_ARCHIVE = 768 * 1024 ** 2
MAX_EXTRACTED = 4 * 1024 ** 3
MAX_MEMBERS = 60_000
CHUNK = 1024 ** 2
HOSTS = frozenset({'api.github.com', 'github.com', 'release-assets.githubusercontent.com',
                   'objects.githubusercontent.com'})
VERSION = re.compile(r'v?\d+(?:\.\d+){1,4}', re.IGNORECASE)
SHA256 = re.compile(r'[0-9a-f]{64}')
WINDOWS_COMPONENT = re.compile(r'[^<>:"/\\|?*\x00-\x1f]+')
WINDOWS_DEVICE = re.compile(r'(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\..*)?', re.IGNORECASE)


@dataclass(frozen=True)
class Release:
    version: str
    download_url: str
    is_portable: bool
    filename: str
    sha256: str | None = None
    size: int | None = None


def _official_https(url, hosts):
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or parsed.hostname not in hosts or parsed.username is not None
            or parsed.password is not None or parsed.port not in (443, None)):
        raise ValueError('The slicer download did not use an approved official HTTPS host.')
    return parsed


class _OfficialRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _official_https(newurl, HOSTS)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_official(url):
    _official_https(url, HOSTS)
    request = Request(url, headers={'User-Agent': 'FluentCAD-slicer-catalog/1',
                                    'Accept-Encoding': 'identity'})
    return build_opener(_OfficialRedirects()).open(request, timeout=30)


def _architecture():
    machine = platform.machine().lower()
    if machine in ('amd64', 'x86_64'):
        return 'x64'
    if machine in ('arm64', 'aarch64'):
        return 'arm64'
    return ''


def _release_url(slicer, version, filename, url):
    if not slicer.github or not VERSION.fullmatch(version) or not re.fullmatch(r'[A-Za-z0-9_.-]+', filename):
        return False
    try:
        parsed = _official_https(url, {'github.com'})
    except ValueError:
        return False
    return (not parsed.query and not parsed.fragment
            and unquote(parsed.path) == f'/{slicer.github}/releases/download/{version}/{filename}')


def _asset_type(key, filename, architecture, platform_name='win32'):
    # Accept only known vendor package names, not profile/debug downloads.
    name = filename.lower()
    if platform_name.startswith('linux') and architecture == 'x64':
        if key == 'orca' and re.fullmatch(r'orcaslicer_linux_appimage_ubuntu[0-9.]+_v[0-9.]+\.appimage', name):
            return 'appimage'
        if key == 'bambu' and re.fullmatch(r'bambustudio_ubuntu[0-9.]+-v[0-9.]+(?:-\d+)?\.appimage', name):
            return 'appimage'
    if platform_name != 'win32':
        return None
    if key == 'orca' and architecture:
        if re.fullmatch(rf'orcaslicer_windows_v[0-9.]+_{architecture}_portable\.zip', name):
            return 'portable'
        if re.fullmatch(rf'orcaslicer_windows_installer_v[0-9.]+_{architecture}\.exe', name):
            return 'installer'
    if key == 'bambu':
        if architecture == 'x64':
            if re.fullmatch(r'bambu_studio_(?:win-)?v[0-9.]+(?:-\d+)?\.zip', name):
                return 'portable'
            if re.fullmatch(r'bambu_studio_(?:win-)?v[0-9.]+(?:-\d+)?\.exe', name):
                return 'installer'
            if re.fullmatch(r'bambustudio_windows_v?[0-9.]+_portable\.zip', name):
                return 'portable'
        if architecture == 'arm64' and re.fullmatch(r'bambustudio_windows_v?[0-9.]+_arm64_portable\.zip', name):
            return 'portable'
    return None


def _linux_package_rank(filename):
    match = re.search(r'ubuntu(\d{2})\.?(\d{2})', filename.casefold())
    if not match:
        return (1, 0)
    build = int(''.join(match.groups()))
    try:
        info = platform.freedesktop_os_release()
        native = int(info['VERSION_ID'].replace('.', '')) if info.get('ID') == 'ubuntu' else None
    except (OSError, KeyError, ValueError):
        native = None
    return (0 if native == build else 1, build)


def _parse_releases(key, data, architecture, platform_name='win32'):
    slicer = SLICERS[key]
    if not isinstance(data, list):
        raise ValueError('The official slicer catalog was not available.')
    result = []
    seen = set()
    for item in data:
        if not isinstance(item, dict) or item.get('draft') or item.get('prerelease'):
            continue
        version = item.get('tag_name')
        if not isinstance(version, str) or not VERSION.fullmatch(version) or version in seen:
            continue
        available = []
        assets = item.get('assets')
        for asset in assets if isinstance(assets, list) else ():
            if not isinstance(asset, dict) or asset.get('state') != 'uploaded':
                continue
            filename, url, size = asset.get('name'), asset.get('browser_download_url'), asset.get('size')
            if not isinstance(filename,str) or not isinstance(url,str) or not _release_url(slicer, version, filename, url):
                continue
            kind = _asset_type(key, filename, architecture, platform_name)
            if not kind or type(size) is not int or not 0 < size <= MAX_ARCHIVE:
                continue
            digest = asset.get('digest')
            sha = digest[7:] if isinstance(digest, str) and digest.startswith('sha256:') else ''
            sha = sha if SHA256.fullmatch(sha) else None
            portable = (kind == 'appimage' or (kind == 'portable' and slicer.managed_portable)) and sha is not None
            available.append(Release(version, url, portable, filename, sha, size))
        if available:
            seen.add(version)
            # Prefer a verified portable archive; otherwise use the vendor's
            # installer ahead of a ZIP that lacks published integrity data.
            available.sort(key=lambda release: (
                not release.is_portable,
                _linux_package_rank(release.filename) if platform_name.startswith('linux')
                else not release.filename.lower().endswith('.exe'),
            ))
            result.append(available[0])
    return tuple(result)


def discover_releases(slicer_key):
    """List stable official releases, newest first as returned by the vendor."""
    slicer = SLICERS[slicer_key]
    if not slicer.github:
        return ()
    url = f'https://api.github.com/repos/{slicer.github}/releases?per_page=30'
    with _open_official(url) as response:
        payload = response.read(MAX_CATALOG + 1)
    if len(payload) > MAX_CATALOG:
        raise ValueError('The official slicer catalog is too large.')
    return _parse_releases(slicer_key, json.loads(payload), _architecture(), sys.platform)


def installation_root():
    """Prefer a writable folder beside FluentCAD; never request elevation."""
    beside_app = (Path(sys.executable).absolute().parent if getattr(sys, 'frozen', False)
                  else Path(__file__).resolve().parents[2])
    local = os.environ.get('LOCALAPPDATA') or os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share'
    candidates = (beside_app / 'slicers', Path(local) / 'FluentCAD' / 'slicers')
    for candidate in candidates:
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryFile(dir=candidate):
                pass
            return candidate.resolve()
        except OSError:
            continue
    raise OSError('No writable slicer folder. Choose a writable location or install from the official website.')


def _component_ok(name):
    return (name not in ('.', '..') and not name.endswith((' ', '.'))
            and WINDOWS_COMPONENT.fullmatch(name) and not WINDOWS_DEVICE.fullmatch(name))


def _zip_parts(info):
    # Use orig_filename to reject names truncated by ZipInfo on NUL.
    name = info.orig_filename.removesuffix('/')
    parts = name.split('/')
    mode = stat.S_IFMT(info.external_attr >> 16)
    if (not all(_component_ok(part) for part in parts) or len(parts) > 40
            or mode not in (0, stat.S_IFREG, stat.S_IFDIR)
            or (mode == stat.S_IFDIR and not info.is_dir())
            or (mode == stat.S_IFREG and info.is_dir()) or info.flag_bits & 1):
        raise ValueError('The portable archive contains an unsafe entry.')
    return parts


class OfficialReleaseUnavailable(RuntimeError):
    """The chosen verified asset returned a missing or gone response."""
    def __init__(self, slicer_key, release):
        self.slicer_key = slicer_key
        self.release = release
        super().__init__('The official slicer download is no longer available.')


def _open_release_asset(slicer_key, release):
    try:
        return _open_official(release.download_url)
    except HTTPError as error:
        if error.code not in (404, 410):
            raise
        error.close()
        raise OfficialReleaseUnavailable(slicer_key, release) from error


class InstallCancelled(RuntimeError):
    pass


def _check_cancelled(cancelled):
    if cancelled and cancelled():
        raise InstallCancelled('Slicer installation cancelled.')


def _extract_portable(source, target, cancelled=None):
    with ZipFile(source) as bundle:
        entries = bundle.infolist()
        if len(entries) > MAX_MEMBERS or sum(info.file_size for info in entries) > MAX_EXTRACTED:
            raise ValueError('The portable archive is too large to unpack.')
        seen = {}
        extraction = []
        for info in entries:
            _check_cancelled(cancelled)
            parts = _zip_parts(info)
            key = tuple(part.casefold() for part in parts)
            # Validate case-insensitive Windows conflicts, including parents
            # implicitly created by file entries.
            for depth in range(1, len(parts)):
                prefix = key[:depth]
                previous = seen.setdefault(prefix, (tuple(parts[:depth]), True, False))
                if previous[:2] != (tuple(parts[:depth]), True):
                    raise ValueError('The portable archive contains conflicting entries.')
            previous = seen.get(key)
            if previous is not None and (previous != (tuple(parts), True, False) or not info.is_dir()):
                raise ValueError('The portable archive contains conflicting entries.')
            seen[key] = (tuple(parts), info.is_dir(), True)
            extraction.append((info, parts))
        for info, parts in extraction:
            _check_cancelled(cancelled)
            path = target.joinpath(*parts)
            if info.is_dir():
                path.mkdir(parents=True, exist_ok=True)
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(info) as inp, path.open('xb') as out:
                while data := inp.read(CHUNK):
                    _check_cancelled(cancelled)
                    out.write(data)


def _executable(slicer, directory, platform_name):
    matches = []
    if not directory.is_dir() or directory.is_symlink():
        return None
    if platform_name.startswith('linux'):
        path = directory / 'slicer.AppImage'
        return path if path.is_file() and not path.is_symlink() and os.access(path, os.X_OK) else None
    if platform_name != 'win32':
        return None
    for path in directory.rglob('*'):
        if (path.name.casefold() in slicer.executable_names and path.is_file() and not path.is_symlink()
                and path.resolve() == directory.resolve() / path.relative_to(directory)):
            matches.append(path)
    return matches[0] if len(matches) == 1 else None


def installed_slicers(root, slicer_key, *, platform_name='win32'):
    """Return pairs of (managed version, executable path)."""
    slicer = SLICERS[slicer_key]
    directory = Path(root) / slicer_key
    if not directory.is_dir() or directory.is_symlink():
        return ()
    result = []
    for version in directory.iterdir():
        if VERSION.fullmatch(version.name) and (executable := _executable(slicer, version, platform_name)) is not None:
            result.append((version.name, executable))
    return tuple(sorted(result, key=lambda pair: tuple(map(int, pair[0].lower().lstrip('v').split('.'))),
                        reverse=True))


def install_portable(slicer_key, release, root, *, platform_name='win32', progress=None, cancelled=None):
    """Download, verify and unpack an official release without executing it."""
    report = progress or (lambda *args: None)
    _check_cancelled(cancelled)
    slicer = SLICERS[slicer_key]
    kind = _asset_type(slicer_key, release.filename, _architecture(), platform_name)
    if (not (kind == 'appimage' or (kind == 'portable' and slicer.managed_portable))
            or not release.is_portable or not release.sha256
            or not SHA256.fullmatch(release.sha256)
            or not _release_url(slicer, release.version, release.filename, release.download_url)
            or type(release.size) is not int or not 0 < release.size <= MAX_ARCHIVE):
        raise ValueError('No verified portable archive is available. Use the official installer instead.')
    family = Path(root).resolve() / slicer_key
    family.mkdir(parents=True, exist_ok=True)
    if family.is_symlink():
        raise ValueError('The managed slicer folder must not be a symbolic link.')
    destination = family / release.version
    if executable := _executable(slicer, destination, platform_name):
        return executable
    if destination.exists() or destination.is_symlink():
        raise FileExistsError('This slicer version folder already exists without a usable executable.')

    with tempfile.TemporaryDirectory(prefix='.install-', dir=family) as work:
        staging = Path(work)
        archive = staging / 'official-download'
        checksum, received = hashlib.sha256(), 0
        report('download', 0, release.size)
        with _open_release_asset(slicer_key, release) as response, archive.open('xb') as output:
            while data := response.read(CHUNK):
                _check_cancelled(cancelled)
                received += len(data)
                if received > release.size:
                    raise ValueError('The slicer download exceeded its declared size.')
                checksum.update(data)
                output.write(data)
                report('download', received, release.size)
        _check_cancelled(cancelled)
        report('verify')
        if received != release.size or checksum.hexdigest() != release.sha256:
            raise ValueError('The slicer download failed its SHA-256 integrity check.')
        report('install')
        extracted = staging / 'files'
        extracted.mkdir()
        if kind == 'appimage':
            with archive.open('rb') as binary:
                header = binary.read(11)
            if not header.startswith(b'\x7fELF') or header[8:11] != b'AI\x02':
                raise ValueError('The verified download is not a type 2 Linux AppImage.')
            image = extracted / 'slicer.AppImage'
            archive.replace(image)
            image.chmod(0o755)
        else:
            _extract_portable(archive, extracted, cancelled)
        _check_cancelled(cancelled)
        executable = _executable(slicer, extracted, platform_name)
        if executable is None:
            raise ValueError('The portable archive does not contain one recognized slicer executable.')
        from UI.model.slicer_removal import write_installation_record
        write_installation_record(extracted, slicer_key, release.version, executable, platform_name, cancelled)
        relative = executable.relative_to(extracted)
        extracted.rename(destination)
    return destination / relative
