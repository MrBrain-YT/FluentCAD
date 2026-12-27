"""Periodic, atomic recovery snapshots for model edits and sketch drafts."""
from datetime import datetime
from math import ceil
from pathlib import Path
from time import monotonic
from uuid import uuid4

from PySide6 import QtCore


DEFAULT_RECOVERY_INTERVAL = 10
MIN_RECOVERY_INTERVAL = 5
MAX_RECOVERY_INTERVAL = 600


class DocumentRecovery(QtCore.QObject):
    def __init__(self, window, fingerprint, save, report, *, clock=monotonic, timer_factory=QtCore.QTimer):
        super().__init__(window)
        self.fingerprint = fingerprint
        self.save = save
        self.report = report
        self.last = fingerprint()
        self.path = None
        self.limit = 0
        self.protected_paths = lambda: ()
        self.offline_route = lambda: None
        self.translate = str
        path = QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.AppLocalDataLocation)
        self.directory = Path(path) / 'FluentCAD' / 'recovery' if path else None
        self._clock = clock
        self._period = DEFAULT_RECOVERY_INTERVAL
        self._periodic = True
        self._paused = False
        self._last_tick = clock()
        self.timer = timer_factory(window)
        self.timer.setSingleShot(True)
        self.timer.setTimerType(QtCore.Qt.PreciseTimer)
        self.timer.timeout.connect(self._periodic_tick)
        self._schedule()
        window.installEventFilter(self)

    def configure_periodic(self, seconds, enabled=True):
        """Change timer settings without touching any document's recovery state."""
        if type(seconds) is not int or not MIN_RECOVERY_INTERVAL <= seconds <= MAX_RECOVERY_INTERVAL:
            raise ValueError('Invalid recovery interval.')
        enabled = bool(enabled)
        if (seconds, enabled) == (self._period, self._periodic):
            return
        if enabled and not self._periodic:
            self._last_tick = self._clock()
        self._period, self._periodic = seconds, enabled
        self._schedule()

    def _schedule(self):
        if self._paused or not self._periodic:
            self.timer.stop()
            return
        delay = self._last_tick + self._period - self._clock()
        self.timer.start(max(0, ceil(delay * 1000)))

    def _periodic_tick(self):
        if self._paused or not self._periodic:
            return
        now = self._clock()
        if now < self._last_tick + self._period:
            self._schedule()
            return
        self._last_tick = now
        try:
            self.capture()
        finally:
            # Schedule after the callback and never burst through missed
            # intervals if a native snapshot takes longer than one period.
            finished = self._clock()
            if finished >= self._last_tick + self._period:
                self._last_tick = finished
            self._schedule()

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QtCore.QEvent.Close:
            self.capture()
        elif not event.spontaneous():
            # A real hide follows an accepted window close, after the snapshot
            # but before the viewport can be destroyed. A canceled close has
            # no hide event, and minimizing must not stop periodic recovery.
            if kind == QtCore.QEvent.Hide:
                self._paused = True
                self.timer.stop()
            elif kind == QtCore.QEvent.Show and self._paused:
                self._paused = False
                self._last_tick = self._clock()
                self._schedule()
        return super().eventFilter(watched, event)

    def capture(self, *, force=False):
        try:
            fingerprint = self.fingerprint()
            if (offline := self.offline_route()) is not None:
                if fingerprint is None:
                    if force:
                        self.report(self.translate('No recoverable model is available right now.'))
                    return None
                try:
                    return offline.capture(fingerprint, self.save, force=force)
                except (OSError, ValueError, RuntimeError) as exc:
                    if force:
                        self.report(self.translate('Could not write an offline recovery snapshot: {reason}').format(
                            reason=self.translate(str(exc))))
                    return None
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
            if self.offline_route() is not None:
                self.report(self.translate('Offline recovery snapshot saved. Use Recover to open it.'))
            else:
                self.report('Recovery snapshot saved. Use File → Recover model to open it.')
        return path

    def prune(self):
        if self.offline_route() is not None or self.limit <= 0 or self.directory is None:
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
        if (offline := self.offline_route()) is not None:
            offline.mark_saved(self.fingerprint())
            return
        if self.path is not None:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                pass
        self.path = None
        self.last = self.fingerprint()
