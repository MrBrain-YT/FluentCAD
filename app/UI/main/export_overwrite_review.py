"""Shared overwrite approval for staged exports, without running a codec."""
import os
from pathlib import Path
import stat

from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool


def _fingerprint(path):
    parent = path.parent.resolve(strict=True)
    directory = parent.stat()
    if not stat.S_ISDIR(directory.st_mode):
        raise ValueError('The export directory is unavailable.')
    try:
        entry = path.lstat()
    except FileNotFoundError:
        item = None
    else:
        if not stat.S_ISREG(entry.st_mode):
            raise ValueError('An export target is not a regular file.')
        item = (entry.st_dev, entry.st_ino, entry.st_size, entry.st_mtime_ns, entry.st_ctime_ns, entry.st_mode)
    return (parent, directory.st_dev, directory.st_ino), item


def review_export_targets(owner, paths, *, identity, title, prompt, parent=None, translate=lambda text: text):
    targets = tuple(Path(path).absolute() for path in paths)
    if not targets or len({os.path.normcase(str(p)) for p in targets}) != len(targets):
        raise ValueError('Choose distinct export targets.')
    original = tuple(_fingerprint(target) for target in targets)
    existing = [path for path, state in zip(targets, original, strict=True) if state[1] is not None]

    def unchanged():
        if tuple(_fingerprint(path) for path in targets) != original:
            raise ValueError('An export destination changed. Review it again before saving.')

    if existing:
        panel = QtWidgets.QDialog(parent or owner.window)
        panel.setObjectName(identity)
        panel.setWindowTitle(translate(title))
        layout = QtWidgets.QVBoxLayout(panel)
        label = QtWidgets.QLabel(translate(prompt))
        label.setWordWrap(True)
        layout.addWidget(label)
        listing = QtWidgets.QListWidget()
        listing.addItems([str(path) for path in existing])
        layout.addWidget(listing)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        replace = buttons.addButton(translate('Replace'), QtWidgets.QDialogButtonBox.AcceptRole)
        replace.setAutoDefault(False)
        cancel = buttons.button(QtWidgets.QDialogButtonBox.Cancel)
        cancel.setDefault(True)
        buttons.accepted.connect(panel.accept)
        buttons.rejected.connect(panel.reject)
        layout.addWidget(buttons)
        try:
            if run_viewport_tool(owner, panel) != QtWidgets.QDialog.Accepted:
                return None
        finally:
            panel.deleteLater()
    unchanged()
    return unchanged
