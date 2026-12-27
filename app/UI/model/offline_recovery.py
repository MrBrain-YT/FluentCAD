"""Standalone recovery snapshots inside the chosen resident offline workspace."""
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path
import re
from uuid import uuid4

from UI.model.offline_project_copy import OfflineWorkspace, _directory_stamp
from UI.model.portable_project import MAX_PROJECT_BYTES, _read_local, _references_in_manifest
from UI.model.shared_project_folder import MAX_LIST, SharedProjectFolder, _load, save_shared_snapshot
from UI.model.snapshot import _snapshot_archive


OFFLINE_RECOVERY_DIRECTORY = '.fluentcad-recovery'
_ENTRY = re.compile(r'Recovery_[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{2}-[0-9]{2}-[0-9]{2}_[a-f0-9]{16}\.fcad', re.ASCII)
_CHANGED = 'The offline recovery folder or snapshot changed. Open the recovery list again.'
_RESIDENT = 'Offline recovery needs a new design or a standalone project from the offline folder.'
_LINKED = 'This recovery snapshot contains linked source revisions. Save the original offline project instead.'
_BAD_ENTRY = 'Choose a recovery snapshot listed in this offline folder.'


def _check_workspace(workspace):
    if (not isinstance(workspace, OfflineWorkspace)
            or OfflineWorkspace.from_path(workspace.path, workspace.shared or '') != workspace):
        raise ValueError(_CHANGED)


def check_offline_recovery_origin(workspace, path=None, *, shared_copy=False):
    """Do not probe any file outside the active resident workspace."""
    _check_workspace(workspace)
    if shared_copy:
        raise ValueError(_RESIDENT)
    if path is None:
        return None
    local = Path(path)
    if local.parent != workspace.path:
        raise ValueError(_RESIDENT)
    return workspace.project_path(local)


def _assert_standalone(data):
    # Package eligibility rejects sketch drafts; recovery explicitly saves
    # those. Inspect every graph (including Undo, Redo and draft) instead.
    with _snapshot_archive(BytesIO(data)) as (manifest, _, _):
        if _references_in_manifest(manifest):
            raise ValueError(_LINKED)


def _new_name():
    return f"Recovery_{datetime.now():%Y-%m-%d_%H-%M-%S}_{uuid4().hex[:16]}.fcad"


@dataclass(frozen=True)
class OfflineRecoveryEntry:
    path: Path
    stamp: tuple
    parent_stamp: tuple

    @property
    def title(self):
        return self.path.stem


@dataclass(frozen=True)
class OfflineRecoveryStore:
    workspace: OfflineWorkspace
    folder: SharedProjectFolder

    @classmethod
    def open(cls, workspace, *, create=False):
        _check_workspace(workspace)
        path = workspace.path / OFFLINE_RECOVERY_DIRECTORY
        if create:
            path.mkdir(mode=0o700, exist_ok=True)
        try:
            stamp = _directory_stamp(path)[:2]
        except FileNotFoundError:
            if create:
                raise ValueError(_CHANGED) from None
            return None
        folder = SharedProjectFolder.from_path(path)
        if folder.stamp != stamp:
            raise ValueError(_CHANGED)
        store = cls(workspace, folder)
        store.require_current()
        return store

    def require_current(self, current=lambda: True):
        if not current():
            raise ValueError(_CHANGED)
        _check_workspace(self.workspace)
        if (self.folder.path != self.workspace.path / OFFLINE_RECOVERY_DIRECTORY
                or _directory_stamp(self.folder.path)[:2] != self.folder.stamp):
            raise ValueError(_CHANGED)
        if not current():
            raise ValueError(_CHANGED)

    def entry(self, path):
        path = Path(path)
        if path.parent != self.folder.path or _ENTRY.fullmatch(path.name) is None:
            raise ValueError(_BAD_ENTRY)
        self.require_current()
        item = self._resident_entry(path)
        self.require_current()
        return item

    def _resident_entry(self, path):
        stamp = self.workspace._resident_project(path)
        if not 0 < stamp[2] <= MAX_PROJECT_BYTES:
            raise ValueError(_BAD_ENTRY)
        return OfflineRecoveryEntry(path, stamp, self.folder.stamp)

    def entries(self, *, limit=50):
        if type(limit) is not int or not 1 <= limit <= MAX_LIST:
            raise ValueError('Choose a valid offline recovery list limit.')
        self.require_current()
        selected = []
        for i, path in enumerate(self.folder.path.iterdir()):
            if i >= MAX_LIST:
                raise ValueError('The offline recovery folder exceeds the project list limit.')
            if _ENTRY.fullmatch(path.name) is None:
                continue
            try:
                selected.append(self._resident_entry(path))
            except (ValueError, FileNotFoundError):
                continue
        self.require_current()
        return tuple(sorted(selected, key=lambda item: (-item.stamp[3], item.title))[:limit])

    def _reviewed(self, entry, current):
        if not isinstance(entry, OfflineRecoveryEntry):
            raise ValueError(_BAD_ENTRY)
        self.require_current(current)
        if self.entry(entry.path) != entry:
            raise ValueError(_CHANGED)

    def load(self, entry, *, current=lambda: True):
        self._reviewed(entry, current)
        data, _ = _read_local(entry.path, MAX_PROJECT_BYTES, entry.stamp)
        _assert_standalone(data)
        self._reviewed(entry, current)
        result = _load(data)
        self._reviewed(entry, current)
        return result

    def save(self, write_snapshot, *, current=lambda: True):
        self.require_current(current)

        def unchanged():
            self.require_current(current)
            return True

        def write(staged):
            unchanged()
            write_snapshot(staged)
            unchanged()
            stamp = self.workspace._resident_project(staged)
            data, _ = _read_local(staged, MAX_PROJECT_BYTES, stamp)
            _assert_standalone(data)
            unchanged()

        path = save_shared_snapshot(self.folder, _new_name(), write, current=unchanged)
        self.require_current(current)
        return self.entry(path)

    def discard(self, entry, *, current=lambda: True):
        """Remove only a specifically reviewed draft, never any project file."""
        self._reviewed(entry, current)
        entry.path.unlink()
