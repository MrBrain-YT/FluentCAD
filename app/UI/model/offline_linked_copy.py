"""Reviewed offline copy of a shared project with explicitly selected resident revisions."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import os

from UI.model.offline_project_copy import (
    OfflineWorkspace, _directory_stamp, _require_distinct_folders,
)
from UI.model.portable_project import (
    MAX_PACKAGE_BYTES, MAX_PIN_BYTES, MAX_PROJECT_BYTES, Pin,
    _publish_reviewed_bundle, _read_local, _references, _safe_basename,
)
from UI.model.shared_project_folder import SharedProjectFolder, _load

_STALE = 'The project, offline folder or selected revision changed. Review the linked copy again.'
_PIN_LOCATION = 'Choose a resident saved revision from a regular local folder.'
_LIMIT = 'The project and its linked sources exceed the package limit.'


class ResidentPinMismatch(ValueError):
    """The selected file has the expected name but different saved bytes."""


@dataclass(frozen=True)
class LinkedOfflineReview:
    origin: SharedProjectFolder
    workspace: OfflineWorkspace
    source: Path
    stamp: tuple
    digest: str
    pins: tuple[Pin, ...]


@dataclass(frozen=True)
class ResidentOfflinePin:
    pin: Pin
    path: Path
    stamp: tuple
    folders: tuple


def _resident_candidate(path):
    if (not path.is_absolute() or '..' in path.parts or path.name.startswith('.')
            or os.fspath(path).startswith(('//', chr(92) * 2)) or path.drive.startswith(('//', chr(92) * 2))):
        raise ValueError(_PIN_LOCATION)
    # Limit checks to the directly chosen file and its ancestors. Do not
    # search the share, open another pathname, or recall cloud placeholders.
    folders = tuple((parent, _directory_stamp(parent)[:2]) for parent in reversed(path.parents))
    return OfflineWorkspace._resident_project(path), folders


def _workspace_current(origin, workspace):
    _require_distinct_folders(origin, workspace.folder)
    if not origin.unchanged() or not workspace.folder.unchanged():
        return False
    for root in (origin.path, workspace.path):
        for parent in (*reversed(root.parents), root):
            _directory_stamp(parent)
    return True


def review_linked_offline_copy(origin, workspace, source):
    if not isinstance(origin, SharedProjectFolder) or not isinstance(workspace, OfflineWorkspace):
        raise ValueError('Choose both a shared project folder and a separate local folder.')
    path = Path(source)
    _safe_basename(path.name)
    if path.parent != origin.path or path.name.startswith('.'):
        raise ValueError('Choose a visible project directly in the shared folder.')
    if not _workspace_current(origin, workspace):
        raise ValueError(_STALE)
    stamp, _ = _resident_candidate(path)
    data, _ = _read_local(path, MAX_PROJECT_BYTES, stamp)
    pins = _references(data)
    if not pins:
        raise ValueError('This project has no linked source revisions.')
    _load(data)
    if not _workspace_current(origin, workspace) or _resident_candidate(path)[0] != stamp:
        raise ValueError(_STALE)
    return LinkedOfflineReview(origin, workspace, path, stamp, sha256(data).hexdigest(), pins)


def _read_pin(pin, path, stamp, maximum):
    data, _ = _read_local(path, maximum, stamp)
    if sha256(data).hexdigest() != pin.digest:
        raise ResidentPinMismatch(f'{pin.name} does not match the pinned revision.')
    if _references(data):
        raise ValueError('Nested linked source histories cannot be included in this package.')
    _load(data)
    return data


def review_resident_offline_pin(review, pin, source):
    if not isinstance(review, LinkedOfflineReview) or pin not in review.pins:
        raise ValueError('Choose a saved revision listed in this linked copy review.')
    if not _workspace_current(review.origin, review.workspace) or _resident_candidate(review.source)[0] != review.stamp:
        raise ValueError(_STALE)
    path = Path(source)
    if path.name != pin.name:
        raise ValueError(f'Select the saved revision named {pin.name}.')
    stamp, folders = _resident_candidate(path)
    _read_pin(pin, path, stamp, MAX_PIN_BYTES)
    if _resident_candidate(path) != (stamp, folders):
        raise ValueError(_STALE)
    return ResidentOfflinePin(pin, path, stamp, folders)


def linked_offline_filename(name):
    _safe_basename(name)
    if name.startswith('.'):
        raise ValueError('Choose a visible project filename for the offline copy.')
    return name


def write_linked_offline_copy(review, selections, name, current=lambda: True):
    """Write a separate local package tree only after exact source evidence is current."""
    if not isinstance(review, LinkedOfflineReview):
        raise ValueError(_STALE)
    name = linked_offline_filename(name)
    if (set(selections) != set(review.pins) or any(
            not isinstance(item, ResidentOfflinePin) or item.pin != pin or item.path.name != pin.name
            for pin, item in selections.items())):
        raise ValueError('Every pinned source must be explicitly selected.')
    chosen = tuple(selections[pin] for pin in review.pins)

    def still_current():
        try:
            return (current() and _workspace_current(review.origin, review.workspace)
                    and _resident_candidate(review.source)[0] == review.stamp
                    and all(_resident_candidate(item.path) == (item.stamp, item.folders) for item in chosen))
        except (OSError, ValueError):
            return False

    if not still_current():
        raise ValueError(_STALE)
    project, _ = _read_local(review.source, MAX_PROJECT_BYTES, review.stamp)
    if sha256(project).hexdigest() != review.digest or _references(project) != review.pins:
        raise ValueError(_STALE)
    sources, budget = [], MAX_PACKAGE_BYTES-len(project)
    for selection in chosen:
        if budget <= 0 or selection.stamp[2] > budget:
            raise ValueError(_LIMIT)
        payload = _read_pin(selection.pin, selection.path, selection.stamp, min(MAX_PIN_BYTES, budget))
        budget -= len(payload)
        sources.append((selection.pin, payload))
    if not still_current():
        raise ValueError(_STALE)
    return _publish_reviewed_bundle(review.workspace.path, name, project, sources, still_current)
