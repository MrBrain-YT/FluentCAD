"""A bounded reversible mesh journal, independent of B-rep feature history."""
from dataclasses import dataclass

from UI.model.document_mesh import MAX_MESH_BYTES, mesh_document


MAX_MESH_HISTORY_STEPS = 32
MAX_MESH_HISTORY_BYTES = 2 * MAX_MESH_BYTES


def same_meshes(left, right):
    """The mesh document is a sequence of immutable authored objects."""
    return len(left) == len(right) and all(a is b for a, b in zip(left, right))


@dataclass(frozen=True)
class MeshEdit:
    label: str
    before: tuple
    after: tuple

    def expected(self, *, redo):
        return self.before if redo else self.after

    def target(self, *, redo):
        return self.after if redo else self.before


def retained_mesh_bytes(edits):
    """Count shared copy-on-write geometry once, not once per timeline entry."""
    geometry, groups = {}, {}
    for edit in edits:
        for state in (edit.before, edit.after):
            for mesh in state:
                geometry.setdefault(id(mesh.geometry), mesh.geometry.byte_size)
                if mesh.face_groups:
                    groups.setdefault(id(mesh.face_groups), len(mesh.face_groups))
    return sum(geometry.values()) + sum(groups.values())


@dataclass(frozen=True)
class MeshHistorySnapshot:
    edits: tuple[MeshEdit, ...]
    cursor: int


class MeshEditHistory:
    """A cursor moves only after both Browser and native actor publication succeed."""
    def __init__(self, *, limit=MAX_MESH_HISTORY_STEPS, byte_budget=MAX_MESH_HISTORY_BYTES):
        if type(limit) is not int or type(byte_budget) is not int or min(limit, byte_budget) < 1:
            raise ValueError('Invalid mesh history budget.')
        self.limit, self.byte_budget = limit, byte_budget
        self._edits = ()
        self._cursor = 0
        self._applying = False

    @property
    def applying(self):
        return self._applying

    def snapshot(self):
        return MeshHistorySnapshot(self._edits, self._cursor)

    def restore(self, snapshot, current):
        if self._applying:
            raise RuntimeError('Cannot replace mesh history while an edit is being restored.')
        if snapshot is None:
            self._edits, self._cursor = (), 0
            return
        if not isinstance(snapshot, MeshHistorySnapshot) or not 0 <= snapshot.cursor <= len(snapshot.edits) <= self.limit:
            raise ValueError('Invalid saved mesh editing session.')
        if (any(not isinstance(edit, MeshEdit) for edit in snapshot.edits)
                or any(not same_meshes(a.after, b.before) for a, b in zip(snapshot.edits, snapshot.edits[1:]))
                or retained_mesh_bytes(snapshot.edits) > self.byte_budget):
            raise ValueError('Invalid saved mesh editing session.')
        if snapshot.edits:
            recorded = snapshot.edits[snapshot.cursor - 1].after if snapshot.cursor else snapshot.edits[0].before
            if not same_meshes(recorded, current):
                raise ValueError('The mesh collection no longer matches the saved editing session.')
        self._edits = snapshot.edits
        self._cursor = snapshot.cursor

    def record(self, before, after, label):
        if self._applying:
            raise RuntimeError('Cannot record a new mesh edit while restoring another.')
        if same_meshes(before, after):
            return False
        head = self._edits[:self._cursor]
        if head and not same_meshes(head[-1].after, before):
            head = ()  # a separately loaded mesh collection is a fresh start
        candidate = (*head, MeshEdit(str(label), mesh_document(before), mesh_document(after)))[-self.limit:]
        while candidate and retained_mesh_bytes(candidate) > self.byte_budget:
            candidate = candidate[1:]
        self._edits = candidate
        self._cursor = len(candidate)
        return bool(candidate)

    def available(self, current, *, redo=False):
        if self._applying:
            return False
        index = self._cursor if redo else self._cursor - 1
        return 0 <= index < len(self._edits) and same_meshes(self._edits[index].expected(redo=redo), current)

    def apply(self, current, publish, *, redo=False):
        if not self.available(current, redo=redo):
            return None
        index = self._cursor if redo else self._cursor - 1
        edit = self._edits[index]
        self._applying = True
        try:
            if publish(edit.target(redo=redo)) is False:
                return None
            self._cursor += 1 if redo else -1
            return edit.label
        finally:
            self._applying = False
