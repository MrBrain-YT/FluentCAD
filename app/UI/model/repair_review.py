"""Pass a checked native repair through one synchronous graph insertion."""
from contextlib import contextmanager
from contextvars import ContextVar

from UI.model.heal_worker import encode


_checked = ContextVar('checked_face_repairs', default=None)


@contextmanager
def repair_review():
    token = _checked.set({})
    try:
        yield
    finally:
        _checked.reset(token)


def _boundary(solid):
    # Inserting the solid into a Part changes its OCCT "Free" flag. Its
    # complete oriented shells, including their internal trims, must not change.
    return solid.wrapped.Orientation(), tuple(encode(s.wrapped) for s in solid.shells())


def remember_repair(before, selected, after):
    """Record only after the local builder has verified the geometry.

    The full oriented B-rep is immutable here, even if a later kernel call
    changes the underlying handles. Never retain it across edits or Undo.
    """
    checked = _checked.get()
    if checked is not None:
        checked[before, frozenset(selected)] = _boundary(after)
    return after


def matches_repair(before, selected, after):
    checked = _checked.get()
    if checked is None:
        return False
    expected = checked.pop((before, frozenset(selected)), None)
    if expected is None:
        return False
    if expected != _boundary(after):
        raise ValueError('The verified native repair changed during graph insertion.')
    return True
