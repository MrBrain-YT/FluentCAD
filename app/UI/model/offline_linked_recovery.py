"""Independent, reviewed local recovery bundles for saved linked offline projects."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from UI.model.offline_project_copy import OfflineExport, OfflineWorkspace, _directory_stamp, _recovery_references
from UI.model.offline_recovery import OfflineRecoveryStore, _ENTRY, _new_name
from UI.model.portable_project import (
    MAX_PACKAGE_BYTES, MAX_PIN_BYTES, MAX_PROJECT_BYTES, _publish_reviewed_bundle, _read_local, _safe_basename,
    _references,
)
from UI.model.shared_project_folder import _load


_LINKED_ORIGIN = 'Open a saved resident linked package before making a linked recovery snapshot.'
_MISSING_PIN = 'The draft needs an exact source revision not present in the saved offline package.'
_STALE = 'The linked recovery project, its pinned files or the offline folder changed. Review it again.'
_BAD_ENTRY = 'Choose a linked recovery snapshot listed in this offline folder.'


@dataclass(frozen=True)
class LinkedOfflineRecoveryEntry:
    review: OfflineExport

    @property
    def path(self):
        return self.review.revision.project

    @property
    def title(self):
        return self.path.stem


def _read_sources(review, required, size, current):
    available = {pin: (path, stamp) for pin, path, stamp in review.sources}
    if not required or not set(required) <= available.keys():
        raise ValueError(_MISSING_PIN)
    remaining = MAX_PACKAGE_BYTES-size
    sources = []
    for pin in required:
        current()
        path, stamp = available[pin]
        if remaining <= 0 or stamp[2] > remaining:
            raise ValueError('The linked recovery files exceed the offline package limit.')
        data, _ = _read_local(path, min(MAX_PIN_BYTES, remaining), stamp)
        if sha256(data).hexdigest() != pin.digest:
            raise ValueError(_STALE)
        remaining -= len(data)
        sources.append((pin, data))
    current()
    return tuple(sources)


def _serialize(workspace, write_snapshot, unchanged):
    unchanged()
    # The writer never receives the original project pathname.
    with TemporaryDirectory(prefix='.linked-recovery-', dir=workspace.path) as work:
        pending = Path(work)/'draft.fcad'
        write_snapshot(pending)
        unchanged()
        payload, _ = _read_local(pending, MAX_PROJECT_BYTES, workspace._resident_project(pending))
    return payload


def _check_destination(workspace, name):
    _safe_basename(name)
    if name.startswith('.') or not workspace.folder.unchanged():
        raise ValueError('Choose a visible project filename for the offline copy.')
    target = workspace.save_target(workspace.path / name)
    if target.exists():
        raise ValueError('Choose a new filename in the offline folder for the linked package.')
    return target


def _publish_copy(workspace, name, review, payload, pins, unchanged):
    sources = _read_sources(review, pins, len(payload), unchanged) if pins else ()
    _load(payload)
    stamp = workspace.path.lstat()
    if _directory_stamp(workspace.path)[:2] != workspace.folder.stamp:
        raise ValueError(_STALE)

    def publish_current():
        unchanged()
        _check_destination(workspace, name)
        return True

    return _publish_reviewed_bundle(workspace.path, name, payload, sources,
                                    publish_current, directory_state=stamp)


def save_resident_linked_copy(review, name, write_snapshot, current):
    """Save As from the exact opened bundle, with no lookup of source revisions elsewhere."""
    workspace = review.workspace
    if review.revision.project.parent.parent != workspace.path:
        raise ValueError(_LINKED_ORIGIN)

    def unchanged():
        if not current() or not workspace.folder.unchanged() or not workspace._unchanged_export(review):
            raise ValueError(_STALE)
        return True

    unchanged()
    _check_destination(workspace, name)
    payload = _serialize(workspace, write_snapshot, unchanged)
    return _publish_copy(workspace, name, review, payload, _references(payload), unchanged)


@dataclass(frozen=True)
class LinkedOfflineRecoveryStore:
    local: OfflineRecoveryStore

    def _workspace(self, current):
        self.local.require_current(current)
        return OfflineWorkspace.from_path(self.local.folder.path, self.local.workspace.shared or '')

    def capture(self, project, revision, write_snapshot, *, current=lambda: True):
        """Copy only exact pinned versions already present in the opened resident package."""
        if project is None or revision is None:
            raise ValueError(_LINKED_ORIGIN)
        resident = self.local.workspace
        vault = self._workspace(current)
        source = resident.project_path(project)
        if source.parent == resident.path:
            raise ValueError(_LINKED_ORIGIN)
        review = resident.review_package_export(source)
        if review.revision.stamp != revision or not review.revision.pins:
            raise ValueError(_STALE) if review.revision.stamp != revision else ValueError(_LINKED_ORIGIN)

        def unchanged():
            self.local.require_current(current)
            if not resident._unchanged_export(review):
                raise ValueError(_STALE)
            return True

        return self._capture_review(vault, review, write_snapshot, unchanged, current)

    def capture_again(self, entry, write_snapshot, *, current=lambda: True):
        vault = self._unchanged_entry(entry, current)

        def unchanged():
            self._unchanged_entry(entry, current)
            return True

        return self._capture_review(vault, entry.review, write_snapshot, unchanged, current)

    def _capture_review(self, vault, review, write_snapshot, unchanged, current):
        payload = _serialize(vault, write_snapshot, unchanged)
        sources = _read_sources(review, _recovery_references(payload), len(payload), unchanged)
        _load(payload)
        unchanged()
        output = _publish_reviewed_bundle(vault.path, _new_name(), payload, sources, unchanged)
        return self.entry(output, current=current)

    def _read_entry(self, vault, path, current):
        path = Path(path)
        if path.parent.parent != vault.path or _ENTRY.fullmatch(path.name) is None:
            raise ValueError(_BAD_ENTRY)
        payload, review = vault._checked_project(path, recovery_draft=True)
        if not review.revision.pins:
            raise ValueError(_BAD_ENTRY)
        if not vault._unchanged_export(review):
            raise ValueError(_STALE)
        self.local.require_current(current)
        return payload, LinkedOfflineRecoveryEntry(review)

    def entry(self, path, *, current=lambda: True):
        vault = self._workspace(current)
        _, entry = self._read_entry(vault, path, current)
        return entry

    def candidates(self, *, current=lambda: True):
        """Lightweight discovery for Home; full pin validation is for opening or saving."""
        vault = self._workspace(current)
        result = tuple(path for path in vault.projects()
                       if path.parent != vault.path and _ENTRY.fullmatch(path.name))
        self.local.require_current(current)
        return result

    def entries(self, *, current=lambda: True):
        found = []
        for candidate in self.candidates(current=current):
            try:
                found.append(self.entry(candidate, current=current))
            except (OSError, ValueError, RuntimeError):
                continue
        self.local.require_current(current)
        return tuple(sorted(found, key=lambda item: (-item.review.revision.stamp[3], item.title, str(item.path))))

    def _unchanged_entry(self, entry, current):
        vault = self._workspace(current)
        if (not isinstance(entry, LinkedOfflineRecoveryEntry) or entry.review.workspace != vault
                or entry.path.parent.parent != vault.path or _ENTRY.fullmatch(entry.path.name) is None
                or not entry.review.revision.pins or not vault._unchanged_export(entry.review)):
            raise ValueError(_STALE)
        self.local.require_current(current)
        return vault

    def load(self, entry, *, current=lambda: True):
        vault = self._unchanged_entry(entry, current)
        payload, observed = self._read_entry(vault, entry.path, current)
        if observed != entry:
            raise ValueError(_STALE)
        snapshot = _load(payload)
        self._unchanged_entry(entry, current)
        return snapshot

    def read_pinned_source(self, entry, pin, *, maximum, current=lambda: True):
        # The working tab is unsaved. Its exact pin inventory belongs to this
        # reviewed immutable recovery snapshot, not to an arbitrary other copy.
        vault = self._unchanged_entry(entry, current)
        payload = vault._read_reviewed_pin(entry.review, pin, maximum=maximum)
        if not self.pinned_source_current(entry, payload, current=current):
            raise ValueError(_STALE)
        return payload

    def pinned_source_current(self, entry, payload, *, current=lambda: True):
        try:
            vault = self._unchanged_entry(entry, current)
            return vault.pinned_source_current(payload) and payload.review == entry.review
        except (OSError, ValueError, RuntimeError):
            return False

    def discard(self, entry, *, current=lambda: True):
        vault = self._unchanged_entry(entry, current)
        # Re-review the entire bundle before retiring it. Only files and folders
        # belonging to this exact captured revision may be removed.
        _, observed = self._read_entry(vault, entry.path, current)
        if observed != entry:
            raise ValueError(_STALE)
        self._unchanged_entry(entry, current)
        entry.path.unlink()
        for _, path, stamp in observed.review.sources:
            if vault._resident_project(path) != stamp:
                raise ValueError(_STALE)
            path.unlink()
        for folder, stamp in sorted(observed.review.directories, key=lambda item: len(item[0].parts), reverse=True):
            if _directory_stamp(folder)[:2] != stamp[:2]:
                raise ValueError(_STALE)
            folder.rmdir()

    def publish_copy(self, entry, name, *, write_snapshot=None, current=lambda: True):
        """Save this snapshot or its edited model as a separate resident bundle."""
        _check_destination(self.local.workspace, name)

        def unchanged():
            self._unchanged_entry(entry, current)
            return True

        vault = self._unchanged_entry(entry, current)
        source = entry.review.revision
        if write_snapshot is None:
            payload, _ = _read_local(source.project, MAX_PROJECT_BYTES, source.stamp)
            pins = _references(payload)
            if pins != source.pins:
                raise ValueError(_STALE)
        else:
            payload = _serialize(vault, write_snapshot, unchanged)
            pins = _references(payload)
        return _publish_copy(self.local.workspace, name, entry.review, payload, pins, unchanged)
