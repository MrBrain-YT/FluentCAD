"""Find installed slicers without launching programs or searching whole drives."""
import os
from pathlib import Path
import re
import sys

from UI.model.slicer_catalog import SLICERS


LINUX_NAMES = {
    'orca': ('orca-slicer', 'orcaslicer', 'OrcaSlicer'),
    'bambu': ('bambu-studio', 'bambustudio', 'BambuStudio'),
    'anycubic': ('anycubic-slicer-next', 'AnycubicSlicerNext', 'anycubic-slicer'),
}
FOLDERS = {
    'orca': ('OrcaSlicer', 'Orca Slicer', 'orca-slicer'),
    'bambu': ('Bambu Studio', 'BambuStudio', 'Bambu-studio', 'bambu-studio'),
    'anycubic': ('Anycubic Slicer Next', 'AnycubicSlicerNext', 'Anycubic Slicer',
                'AnycubicSlicer', 'anycubic-slicer-next', 'anycubic-slicer'),
}
MAX_ENTRIES = 512


def _normalized(text):
    return re.sub(r'[^a-z0-9]', '', text.casefold())


def usable_executable(path, windows=None):
    """Absolute file suitable to run on this OS; never resolves a bare command."""
    if not path:
        return None
    windows = sys.platform == 'win32' if windows is None else windows
    try:
        path = Path(path)
        if not path.is_absolute() or not path.is_file():
            return None
        if windows and path.suffix.casefold() != '.exe':
            return None
        if not windows and (path.suffix.casefold() in ('.exe', '.desktop') or not os.access(path, os.X_OK)):
            return None
        return path.resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        return None


def _known_files(root, names):
    return (root / name for name in names)


def _windows_registry(key):
    try:
        import winreg
    except ImportError:
        return
    names = SLICERS[key].executable_names
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            access = winreg.KEY_READ | view
            for name in names:
                try:
                    with winreg.OpenKey(hive, rf'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{name}',
                                        0, access) as entry:
                        value = winreg.QueryValueEx(entry, '')[0]
                    if isinstance(value, str):
                        yield Path(os.path.expandvars(value.strip('"')))
                except OSError:
                    pass
            try:
                with winreg.OpenKey(hive, r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall',
                                    0, access) as entries:
                    for idx in range(4096):
                        try:
                            entry_name = winreg.EnumKey(entries, idx)
                        except OSError:
                            break
                        try:
                            with winreg.OpenKey(entries, entry_name) as entry:
                                label = winreg.QueryValueEx(entry, 'DisplayName')[0]
                                if not isinstance(label, str) or not any(
                                        _normalized(label).startswith(_normalized(folder)) for folder in FOLDERS[key]):
                                    continue
                                for prop in ('InstallLocation', 'DisplayIcon'):
                                    try:
                                        value = winreg.QueryValueEx(entry, prop)[0]
                                    except OSError:
                                        continue
                                    if not isinstance(value, str) or not value:
                                        continue
                                    value = os.path.expandvars(value.strip())
                                    if prop == 'DisplayIcon':
                                        executable = Path(re.sub(r',\s*-?\d+$', '', value).strip('"'))
                                        if executable.name.casefold() in names:
                                            yield executable
                                    else:
                                        yield from _known_files(Path(value.strip('"')), names)
                        except OSError:
                            continue
            except OSError:
                continue


def _dir_entries(path):
    try:
        from itertools import islice
        with os.scandir(path) as entries:
            yield from (Path(entry.path) for entry in islice(entries, MAX_ENTRIES))
    except OSError:
        pass


def find_system_slicers(key, *, platform_name=None, env=None, home=None):
    """Ordered, deduplicated paths in PATH, OS registration, and common folders."""
    platform_name = sys.platform if platform_name is None else platform_name
    env = os.environ if env is None else env
    home = Path.home() if home is None else Path(home)
    windows = platform_name == 'win32'
    if not windows and not platform_name.startswith('linux'):
        return ()
    names = SLICERS[key].executable_names if windows else LINUX_NAMES[key]
    roots = [Path(p.strip('"')) for p in env.get('PATH', '').split(';' if windows else ':') if p.strip('"')]

    def candidates():
        for root in roots:
            if root.is_absolute():
                yield from _known_files(root, names)
        if windows:
            if sys.platform == 'win32':
                yield from _windows_registry(key)
            install_roots = [Path(env[name]) for name in ('ProgramFiles', 'ProgramFiles(x86)', 'ProgramW6432')
                             if env.get(name)]
            if local := env.get('LOCALAPPDATA'):
                install_roots.extend((Path(local), Path(local) / 'Programs'))
            for root in dict.fromkeys(install_roots):
                for folder in FOLDERS[key]:
                    yield from _known_files(root / folder, names)
                    yield from _known_files(root / folder / 'bin', names)
                if key == 'anycubic':
                    for folder in FOLDERS[key]:
                        yield from _known_files(root / 'Anycubic' / folder, names)
        else:
            for root in (home / '.local' / 'bin', Path('/usr/local/bin'), Path('/usr/bin'), Path('/opt')):
                yield from _known_files(root, names)
                if root == Path('/opt'):
                    for folder in FOLDERS[key]:
                        yield from _known_files(root / folder, names)
                        yield from _known_files(root / folder / 'bin', names)
            prefixes = tuple(_normalized(name) for name in names)
            for root in (home / 'Applications', home / 'Downloads', home / '.local' / 'bin', Path('/opt')):
                for candidate in _dir_entries(root):
                    if (candidate.suffix.casefold() == '.appimage'
                            and _normalized(candidate.stem).startswith(prefixes)):
                        yield candidate

    found = {}
    for candidate in candidates():
        path = usable_executable(candidate, windows)
        if path is not None:
            identity = str(path).casefold() if windows else str(path)
            found.setdefault(identity, path)
    return tuple(found.values())
