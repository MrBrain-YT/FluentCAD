"""Plan the selected mechanism and rebuild a released pose off the GUI thread."""
from PySide6 import QtCore


class ComponentCapture(QtCore.QObject):
    finished = QtCore.Signal(object, object, object)

    def __init__(self, viewport):
        super().__init__(viewport)
        self.pending = None
        self.preparing = None
        self.finished.connect(self._finish, QtCore.Qt.QueuedConnection)

    def prepare(self, request, compute, index):
        if self.pending is not None or self.preparing is not None:
            return None
        self.preparing = request
        self._submit(request.token, compute, index)
        return request

    def start(self, drag, compute, values):
        if self.pending is not None or drag.manager.interaction_locked:
            drag.cancel()
            return False
        token = object()
        self.pending = token, drag, drag.plan.graph.results
        drag.manager.interaction_locked = True
        self._submit(token, compute, values)
        return True

    def _submit(self, token, compute, values):
        # compute is bound to model data only. No widget, VTK actor,
        # document or Undo stack is accessed by the worker.
        def rebuild():
            candidate, error = None, None
            try:
                candidate = compute(values)
            except Exception as exc:
                error = str(exc) or type(exc).__name__
            try:
                self.finished.emit(token, candidate, error)
            except RuntimeError:
                pass  # The viewport was destroyed during shutdown.

        try:
            QtCore.QThreadPool.globalInstance().start(rebuild)
        except RuntimeError:
            if self.preparing is not None:
                self.preparing.cancel()
            else:
                self.cancel()
            raise

    def cancel(self):
        if self.preparing is not None and self.preparing.released:
            self.preparing.cancel()
            return True
        if self.pending is None:
            return False
        _, drag, _ = self.pending
        self.pending = None
        drag.manager.interaction_locked = False
        drag.cancel()
        return True

    @QtCore.Slot(object, object, object)
    def _finish(self, token, candidate, error):
        if self.preparing is not None and self.preparing.token is token:
            self.preparing.receive(candidate, error)
            return
        if self.pending is None or token is not self.pending[0]:
            return
        _, drag, revision = self.pending
        self.pending = None
        drag.manager.interaction_locked = False
        if drag.plan.graph.results is not revision or not drag.current(check_camera=False):
            drag.cancel()
            return
        if error is not None:
            drag.cancel()
            drag.owner.report_status(error)
            return
        drag.install(candidate)
