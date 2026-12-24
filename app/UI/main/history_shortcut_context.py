"""Keep a focused editor's history separate from model and draft history."""

from PySide6 import QtGui, QtWidgets


def focused_history_editor():
    """Find the edit buffer that owns focus, including editable spin/combo fields."""
    focus = QtWidgets.QApplication.focusWidget()
    window = focus.window() if focus is not None else None
    while focus is not None:
        if isinstance(focus, (QtWidgets.QLineEdit, QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit)):
            return focus
        if isinstance(focus, QtWidgets.QAbstractSpinBox):
            return focus.findChild(QtWidgets.QLineEdit)
        if isinstance(focus, QtWidgets.QComboBox) and focus.isEditable():
            return focus.lineEdit()
        if focus is window:
            break
        focus = focus.parentWidget()
    return None


def route_focused_editor_history(*, redo):
    """Handle a shortcut Qt did not already consume, never fall back from an editor."""
    editor = focused_history_editor()
    if editor is None:
        return False
    if not editor.isReadOnly():
        if redo:
            editor.redo()
        else:
            editor.undo()
    return True


def draft_history_sequences(redo):
    """Qt standard keys plus FluentCAD's documented shortcut variants."""
    standard = QtGui.QKeySequence.StandardKey.Redo if redo else QtGui.QKeySequence.StandardKey.Undo
    portable = ('Ctrl+Y', 'Ctrl+Shift+Z') if redo else ('Ctrl+Z',)
    sequences = (*QtGui.QKeySequence.keyBindings(standard), *(QtGui.QKeySequence(key) for key in portable))
    keys = set()
    for sequence in sequences:
        key = sequence.toString(QtGui.QKeySequence.PortableText)
        if key and key not in keys:
            keys.add(key)
            yield sequence
