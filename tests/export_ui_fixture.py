"""Drive the real export fields. No native file picker should be opened."""
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtWidgets as W
from shiboken6 import isValid

from UI.main.export_dialog import ExportDialog


def set_target(dialog, path):
    path = Path(path)
    if dialog.format.currentData() == 'f3z':
        dialog.folder.setText(str(path))
    else:
        dialog.folder.setText(str(path.parent))
        dialog.name.setText(path.name)


@contextmanager
def export_to(path, review=None, *, before_accept=None, format_key=None):
    """Optionally inspect the format panel and change the source before submission."""
    shown = Mock()
    dialogs = []

    def drive(dialog):
        dialogs.append(dialog)
        if format_key:
            dialog.format.setCurrentIndex(dialog.format.findData(format_key))
        shown(dialog.destination)
        if review and review(dialog.owner, dialog.page.widget) == W.QDialog.Rejected:
            return W.QDialog.Rejected
        if not path:
            return W.QDialog.Rejected
        set_target(dialog, path)
        if before_accept:
            before_accept(dialog)
        dialog.accept()
        return dialog.result()

    with patch.object(ExportDialog, 'exec', drive), patch.object(
            W.QFileDialog, 'getSaveFileName', side_effect=AssertionError('second file picker')):
        try:
            yield shown
        finally:
            # A mocked exec skips the modal event loop. Finish deferred Qt
            # destruction before the fixture closes its owner or VTK scene.
            for dialog in dialogs:
                if isValid(dialog):
                    QtCore.QCoreApplication.sendPostedEvents(dialog, QtCore.QEvent.DeferredDelete)
