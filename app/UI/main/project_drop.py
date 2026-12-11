"""Route local project drops without interfering with viewport mouse gestures."""

from pathlib import Path

from PySide6 import QtCore


def dropped_projects(mime):
    return tuple(dict.fromkeys(url.toLocalFile() for url in mime.urls()
                 if url.isLocalFile() and Path(url.toLocalFile()).suffix.casefold() == '.fcad'))


class ProjectDropTarget(QtCore.QObject):
    def __init__(self, widget, available, consume):
        super().__init__(widget)
        self.available = available
        self.consume = consume
        widget.setAcceptDrops(True)
        widget.installEventFilter(self)

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind not in (QtCore.QEvent.DragEnter, QtCore.QEvent.DragMove, QtCore.QEvent.Drop):
            return False
        paths = dropped_projects(event.mimeData())
        if not paths or not self.available():
            return False
        event.setDropAction(QtCore.Qt.CopyAction)
        event.accept()
        if kind == QtCore.QEvent.Drop:
            # Leave Qt's native drag loop before rendering or opening a dialog.
            QtCore.QTimer.singleShot(0, self, lambda: self.consume(paths))
        return True
