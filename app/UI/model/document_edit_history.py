"""Ordered committed edit history for one document session.

Each entry references a coherent committed CAD and mesh checkpoint, not a
timestamp or the tail of another subsystem's stack. The host owns atomic
validation and installation. This module owns only publication order, stale
edit leases and the bounded life of retained immutable checkpoints.
"""
from dataclasses import dataclass
from typing import Callable, Generic, TypeVar
from uuid import uuid4

State = TypeVar('State')
Identity = TypeVar('Identity')


@dataclass(frozen=True)
class EditLease:
    document: str
    epoch: int


@dataclass(frozen=True)
class Checkpoint(Generic[State, Identity]):
    identity: Identity
    state: State
    cost: int = 0


@dataclass(frozen=True)
class EditTransition(Generic[State, Identity]):
    label: str
    before: Checkpoint[State, Identity]
    after: Checkpoint[State, Identity]


class DocumentEditHistory(Generic[State, Identity]):
    """Single UI-thread history; an atomic adapter controls scene publication."""

    def __init__(self, initial: Checkpoint[State, Identity], *, limit=32, byte_budget=128 * 1024 * 1024):
        if type(limit) is not int or limit <= 0 or type(byte_budget) is not int or byte_budget <= 0:
            raise ValueError('History limits must be positive integers.')
        self._validate_checkpoint(initial)
        self._limit = limit
        self._byte_budget = byte_budget
        self._state = initial
        self._lease = EditLease(uuid4().hex, 0)
        self._cursor = 0
        self._steps: tuple[EditTransition[State, Identity], ...] = ()
        self._draft = False
        self._busy = False

    @staticmethod
    def _validate_checkpoint(checkpoint):
        if (not isinstance(checkpoint, Checkpoint) or type(checkpoint.cost) is not int
                or checkpoint.cost < 0):
            raise ValueError('Invalid committed edit checkpoint.')

    @property
    def lease(self):
        return self._lease

    @property
    def state(self):
        return self._state

    @property
    def undo_label(self):
        return self._steps[self._cursor - 1].label if self._cursor and not self._draft and not self._busy else None

    @property
    def redo_label(self):
        return (self._steps[self._cursor].label
                if self._cursor < len(self._steps) and not self._draft and not self._busy else None)

    def is_current(self, lease):
        return not self._busy and lease == self._lease

    def _advance(self, lease, checkpoint, install: Callable[[State, State], bool], *,
                 steps=None, cursor=None, draft=None):
        if not self.is_current(lease):
            return False
        self._busy = True
        try:
            if install(self._state.state, checkpoint.state) is not True:
                return False
            self._state = checkpoint
            self._lease = EditLease(lease.document, lease.epoch + 1)
            if steps is not None:
                self._steps = steps
            if cursor is not None:
                self._cursor = cursor
            if draft is not None:
                self._draft = draft
            return True
        finally:
            self._busy = False

    def invalidate_previews(self):
        """Switch the tab or another interaction mode without adding Undo."""
        if self._busy:
            return False
        self._lease = EditLease(self._lease.document, self._lease.epoch + 1)
        return True

    def begin_draft(self, lease):
        if self._draft or not self.is_current(lease):
            return False
        self._draft = True
        self.invalidate_previews()
        return True

    def cancel_draft(self, lease, cancel: Callable[[State], bool]):
        """Cancel local gesture state without creating a committed mutation."""
        if not self._draft:
            return False
        return self._advance(lease, self._state, lambda old, _new: cancel(old), draft=False)

    def commit(self, lease, label, checkpoint, install, *, finish_draft=False, observed_before=None):
        if not self.is_current(lease) or self._draft != bool(finish_draft):
            return False
        if not isinstance(label, str) or not label.strip():
            raise ValueError('History entries must have a label.')
        self._validate_checkpoint(checkpoint)
        if checkpoint.identity == self._state.identity:
            # A finished no-op still invalidates stale results, but cannot
            # consume a Redo entry or replace a retained checkpoint.
            return self._advance(lease, self._state, lambda old, _new: install(old, old), draft=False) if finish_draft else False
        predecessor = self._state if observed_before is None else observed_before
        self._validate_checkpoint(predecessor)
        if predecessor.identity != self._state.identity:
            return False
        entries = (*self._steps[:self._cursor], EditTransition(label, predecessor, checkpoint))[-self._limit:]
        cost = entries[0].before.cost + sum(step.after.cost for step in entries)
        while entries and cost > self._byte_budget:
            cost -= entries[0].before.cost
            entries = entries[1:]
        return self._advance(lease, checkpoint, install, steps=entries, cursor=len(entries), draft=False)

    def undo(self, lease, install):
        if self.undo_label is None:
            return False
        return self._advance(lease, self._steps[self._cursor - 1].before, install, cursor=self._cursor - 1)

    def redo(self, lease, install):
        if self.redo_label is None:
            return False
        return self._advance(lease, self._steps[self._cursor].after, install, cursor=self._cursor + 1)
