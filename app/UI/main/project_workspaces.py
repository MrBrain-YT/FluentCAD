"""The fixed Example workspace and safe filesystem operations on .fcad projects."""
import os
from pathlib import Path
import re
import sys
import tempfile

from PySide6 import QtCore

from UI.model.feature_graph import FeatureGraph
from UI.model.snapshot import save_snapshot


PROJECT_SUFFIX = '.fcad'
_SEEDED = '.fluentcad-examples-v1'
_RESERVED = re.compile(r'^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)', re.IGNORECASE)


def is_project(path):
    return path.suffix.casefold() == PROJECT_SUFFIX and not path.is_symlink() and path.is_file()


class ExampleWorkspace:
    """Copy the bundled assets once; projects on disk belong to the user."""

    def __init__(self, directory, bundled):
        self.directory = Path(directory)
        self.bundled = Path(bundled)

    @classmethod
    def from_application(cls):
        location = QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.StandardLocation.GenericDataLocation)
        if not location:
            raise OSError('A writable application data folder is unavailable.')
        resource_root = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[3]))
        return cls(Path(location) / 'FluentCAD' / 'example', resource_root / 'example')

    def ensure(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        marker = self.directory / _SEEDED
        if marker.is_file():
            return self.directory
        sources = [p for p in self.bundled.glob('*') if is_project(p)]
        if not sources:
            raise OSError('The bundled Example projects were not found.')
        for source in sources:
            target = self.directory / source.name
            if target.exists() or target.is_symlink():
                continue
            if not QtCore.QFile.copy(str(source), str(target)) and not target.exists():
                raise OSError(f'Could not copy the example project {source.name}.')
        marker.touch()
        return self.directory

    def projects(self):
        paths = (p for p in self.ensure().iterdir() if is_project(p))
        return sorted(paths, key=lambda p: (p.name.casefold(), p.name))


def project_filename(value):
    name = value.strip()
    if name.casefold().endswith(PROJECT_SUFFIX):
        name = name[:-len(PROJECT_SUFFIX)]
    if (not name or name in ('.', '..') or name.endswith(('.', ' ')) or _RESERVED.match(name)
            or any(c in '<>:"/\\|?*' or ord(c) < 32 for c in name) or len(name.encode('utf-8')) > 240):
        raise ValueError('Enter a valid project name without a folder or reserved characters.')
    return name + PROJECT_SUFFIX


def new_project_file(path, units='mm'):
    """Write an editable empty project without overwriting an existing file."""
    path = Path(path).expanduser()
    path = path.with_name(project_filename(path.name)).absolute()
    if path.exists() or path.is_symlink():
        raise FileExistsError('A project with that name already exists.')
    with tempfile.NamedTemporaryFile(prefix='.new-fluentcad-', dir=path.parent, delete=False) as handle:
        scratch = Path(handle.name)
    try:
        save_snapshot(scratch, None, [], [], feature_graph=FeatureGraph([]), units=units)
        if not QtCore.QFile.rename(str(scratch), str(path)):
            if path.exists() or path.is_symlink():
                raise FileExistsError('A project with that name already exists.')
            raise OSError('The project could not be saved in the selected folder.')
    finally:
        scratch.unlink(missing_ok=True)
    return path.resolve()


def rename_project_file(path, name):
    source = Path(path)
    if not is_project(source):
        raise FileNotFoundError('The project file is no longer available.')
    target = source.with_name(project_filename(name))
    if target.name == source.name:
        return source
    # Automatic history follows the file ID. Avoid Qt's copy-and-delete
    # fallback on Windows, where native rename also refuses to overwrite.
    try:
        if os.name == 'nt':
            os.rename(source, target)
        elif not QtCore.QFile.rename(str(source), str(target)):
            raise OSError
    except OSError as exc:
        if target.exists():
            raise FileExistsError('A project with that name already exists.') from exc
        raise OSError('The project could not be renamed.') from exc
    return target


def trash_project_file(path):
    path = Path(path)
    if not is_project(path):
        raise FileNotFoundError('The project file is no longer available.')
    file = QtCore.QFile(str(path))
    if not file.moveToTrash():
        raise OSError('The project could not be moved to the trash. The file was not deleted.')
