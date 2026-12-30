"""Check proposed bindings against the focus and workspace rules used by Qt shortcuts."""
from collections import defaultdict

from PySide6 import QtCore, QtGui, QtWidgets


def _focus_overlaps(first, second):
    a, b = first.parent(), second.parent()
    left, right = first.context(), second.context()
    if (QtCore.Qt.ApplicationShortcut in (left, right)
            or not isinstance(a, QtWidgets.QWidget) or not isinstance(b, QtWidgets.QWidget)):
        return True
    if QtCore.Qt.WindowShortcut in (left, right):
        return a.window() is b.window()
    return (a is b
            or left == QtCore.Qt.WidgetWithChildrenShortcut and a.isAncestorOf(b)
            or right == QtCore.Qt.WidgetWithChildrenShortcut and b.isAncestorOf(a))


def shortcut_conflict(owner, keys):
    """Return the first ambiguous (key, command, previous command), if any."""
    assigned = defaultdict(list)
    # These local shortcuts are active alongside editable commands but have no table row.
    browser = getattr(owner, 'browser_panel', None)
    panel = getattr(owner, 'data_panel', None)
    for label, shortcut in (('Find in Browser…', getattr(browser, 'find_shortcut', None)),
                            ('Rename Project…', getattr(panel, 'rename_shortcut', None)),
                            ('Delete Project…', getattr(panel, 'trash_shortcut', None))):
        if isinstance(shortcut, QtGui.QShortcut):
            for sequence in shortcut.keys():
                assigned[sequence.toString(QtGui.QKeySequence.PortableText)].append((label, shortcut, None))

    ribbon = getattr(owner, 'ribbon_shortcuts', None)
    sketch = getattr(owner, 'sketch_shortcuts', ())
    for name, key in keys.items():
        if not key:
            continue
        shortcut, _ = owner.shortcut_registry[name]
        # A disabled command can still collide after switching tabs or entering a sketch.
        binding = ribbon.bindings.get(name) if ribbon is not None else None
        workspace = binding.workspace if binding else ('sketch' if shortcut in sketch else None)
        targets = [shortcut]
        if name == 'Toggle Visibility' and getattr(owner, 'browser_visibility_shortcut', None) is not None:
            targets.append(owner.browser_visibility_shortcut)
        for previous, other, scope in assigned[key]:
            if workspace and scope and workspace != scope:
                continue
            if any(_focus_overlaps(target, other) for target in targets):
                return key, name, previous
        assigned[key].extend((name, target, workspace) for target in targets)
    return None
