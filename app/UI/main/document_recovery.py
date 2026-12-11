"""Periodic, atomic recovery snapshots for model edits and sketch drafts."""
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from PySide6 import QtCore


class DocumentRecovery(QtCore.QObject):
    def __init__(self, window, fingerprint, save, report):
        super().__init__(window)
        self.fingerprint = fingerprint
        self.save = save
        self.report = report
        self.last = fingerprint()
        self.path = None
        self.limit = 0
        self.protected_paths = lambda: ()
        path = QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.AppLocalDataLocation)
        self.directory = Path(path) / 'FluentCAD' / 'recovery' if path else None
        self.timer = QtCore.QTimer(window)
        self.timer.setInterval(10000)
        self.timer.timeout.connect(self.capture)
        self.timer.start()
        window.installEventFilter(self)

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QtCore.QEvent.Close:
            self.capture()
        elif not event.spontaneous():
            # A real hide follows an accepted window close, after the snapshot
            # but before the viewport can be destroyed. A canceled close has
            # no hide event, and minimizing must not stop periodic recovery.
            if kind == QtCore.QEvent.Hide:
                self.timer.stop()
            elif kind == QtCore.QEvent.Show:
                self.timer.start()
        return super().eventFilter(watched, event)

    def capture(self, *, force=False):
        try:
            fingerprint = self.fingerprint()
            if self.directory is None or fingerprint is None:
                if force:
                    self.report('No recoverable model is available right now.')
                return None
            if not force and fingerprint == self.last:
                return None
            self.directory.mkdir(parents=True, exist_ok=True)
            if self.path is None:
                date = datetime.now().strftime('%Y-%m-%d_%H-%M-%S')
                self.path = self.directory / f'Recovery_{date}_{uuid4().hex[:8]}.fcad'
            self.save(self.path)
            self.prune()
        except (OSError, ValueError, RuntimeError) as exc:
            self.report(f'Could not write recovery snapshot. {exc}')
        else:
            self.last = fingerprint
            return self.path
        return None

    def save_now(self):
        path = self.capture(force=True)
        if path is not None:
            self.report('Recovery snapshot saved. Use File → Recover model to open it.')
        return path

    def prune(self):
        if self.limit <= 0 or self.directory is None:
            return
        files = sorted(self.directory.glob('Recovery_*.fcad'), key=lambda path: path.stat().st_mtime, reverse=True)
        protected = {self.path, *self.protected_paths()}
        for file in files[self.limit:]:
            if file not in protected and file.is_file():
                file.unlink(missing_ok=True)

    def new_document(self):
        self.path = None
        self.last = None

    def saved(self):
        if self.path is not None:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                pass
        self.path = None
        self.last = self.fingerprint()
