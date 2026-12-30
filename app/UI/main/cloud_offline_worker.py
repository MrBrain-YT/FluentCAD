"""One-way UI notification from an authorized, already scoped checkout request."""
from PySide6 import QtCore

from UI.model.offline_sync_queue import SyncConflict


class _Result(QtCore.QObject):
    finished = QtCore.Signal(str)


class OfflineCloudWorker(QtCore.QRunnable):
    def __init__(self, model, selected, transport):
        super().__init__()
        self.model = model
        self.selected = selected
        self.transport = transport
        self.result = _Result()

    def run(self):
        try:
            self.model.send_reviewed(self.selected, self.transport)
        except SyncConflict:
            result = 'The cloud version changed. The queued local revision is preserved.'
        except PermissionError:
            result = 'The service did not authorize this cloud document.'
        except Exception:
            # Never include transport exception details, which may contain a credential.
            result = 'The service result could not be verified. Your local revision is preserved.'
        else:
            result = 'The exact queued version was acknowledged.'
        self.result.finished.emit(result)


class _ReconnectResult(QtCore.QObject):
    finished = QtCore.Signal()


class OfflineCloudReconnectWorker(QtCore.QRunnable):
    """Run one already authorized attempt outside the Qt GUI thread."""
    def __init__(self, delivery):
        super().__init__()
        self.delivery = delivery
        self.result = _ReconnectResult()

    def run(self):
        try:
            # There is no separate connectivity probe or extra HTTP request.
            # The exact authenticated request is the attempt being retried.
            self.delivery.poll(connected=True)
        finally:
            self.result.finished.emit()
