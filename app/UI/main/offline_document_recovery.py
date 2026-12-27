"""Route desktop recovery to the current document's resident offline store."""
from dataclasses import dataclass
from pathlib import Path

from UI.main.project_access_mode import ProjectAccessMode, project_access
from UI.model.offline_linked_recovery import LinkedOfflineRecoveryEntry, LinkedOfflineRecoveryStore
from UI.model.offline_recovery import OfflineRecoveryEntry, OfflineRecoveryStore, check_offline_recovery_origin


@dataclass(frozen=True)
class OfflineRecoveryState:
    scope: tuple
    fingerprint: object
    entry: OfflineRecoveryEntry | LinkedOfflineRecoveryEntry | None = None


@dataclass(frozen=True)
class OfflineRecoveryRoute:
    owner: object
    access: ProjectAccessMode
    document: object
    path: str | None
    shared_copy: bool

    def current(self):
        return (project_access(self.owner) == self.access and self.owner.documents.current is self.document
                and self.document.path == self.path and bool(self.document.shared_source) == self.shared_copy)

    def workspace(self):
        if not self.current():
            raise ValueError('The offline recovery folder or snapshot changed. Open the recovery list again.')
        return self.access.workspace(self.owner)

    def store(self, *, create=False):
        return OfflineRecoveryStore.open(self.workspace(), create=create)

    def capture(self, fingerprint, write, *, force=False):
        previous = self.document.offline_recovery
        if not force and previous is not None and (previous.scope, previous.fingerprint) == (
                self.access.offline, fingerprint):
            return None
        workspace = self.workspace()
        linked_source = self.document.linked_recovery_source
        source = Path(self.path) if self.path is not None else None
        # Consult project metadata only for a lexical child of the reviewed
        # workspace. An online/shared tab must not be touched in offline mode.
        is_package = (not self.shared_copy and source is not None and
                      source.parent.parent == workspace.path)
        if linked_source is None and not is_package:
            check_offline_recovery_origin(workspace, self.path, shared_copy=self.shared_copy)
        elif is_package:
            workspace.project_path(source)
        store = OfflineRecoveryStore.open(workspace, create=True)
        if linked_source is not None:
            entry = LinkedOfflineRecoveryStore(store).capture_again(linked_source, write, current=self.current)
        elif is_package:
            entry = LinkedOfflineRecoveryStore(store).capture(
                source, self.document.file_revision, write, current=self.current)
        else:
            entry = store.save(write, current=self.current)
        self.document.offline_recovery = OfflineRecoveryState(self.access.offline, fingerprint, entry)
        self._retire(store, previous)
        return entry.path

    def mark_saved(self, fingerprint):
        previous = self.document.offline_recovery
        self.document.offline_recovery = OfflineRecoveryState(self.access.offline, fingerprint)
        if previous is not None and previous.entry is not None:
            try:
                self._retire(self.store(), previous)
            except (OSError, ValueError, RuntimeError):
                # Successful project save is independent of recovery retention.
                pass

    def entries(self, store):
        flat = tuple((entry.stamp[3], entry) for entry in store.entries())
        linked = tuple((entry.review.revision.stamp[3], entry)
                       for entry in LinkedOfflineRecoveryStore(store).entries(current=self.current))
        return tuple(entry for _, entry in sorted((*flat, *linked),
                     key=lambda item: (-item[0], str(item[1].path)))[:50])

    def select(self, store, path):
        path = Path(path)
        if path.parent == store.folder.path:
            return store.entry(path)
        return LinkedOfflineRecoveryStore(store).entry(path, current=self.current)

    def _retire(self, store, previous):
        if previous is None or previous.entry is None or store is None:
            return
        entry = previous.entry
        try:
            if isinstance(entry, LinkedOfflineRecoveryEntry):
                if entry != self.document.linked_recovery_source:
                    LinkedOfflineRecoveryStore(store).discard(entry, current=self.current)
            elif entry.path.parent == store.folder.path and entry.parent_stamp == store.folder.stamp:
                store.discard(entry, current=self.current)
        except (OSError, ValueError, RuntimeError):
            # Leave a changed/old draft available instead of deleting blindly.
            pass


def desktop_offline_recovery(owner, access=None):
    if access is None:
        access = project_access(owner)
    if access.offline is None:
        return None
    document = owner.documents.current
    return OfflineRecoveryRoute(owner, access, document, document.path, bool(document.shared_source))
