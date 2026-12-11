"""Graceful shutdown of verified Windows slicer processes launched by FluentCAD."""
from pathlib import Path
import logging
import sys
import time

from PySide6 import QtCore, QtWidgets

_LOG = logging.getLogger(__name__)


class WindowsSlicerProcesses:
    def __init__(self):
        import ctypes as c
        from ctypes import wintypes as w

        self.c, self.w = c, w
        api = c.WinDLL('kernel32', use_last_error=True)
        self.open = api.OpenProcess
        self.open.argtypes = (w.DWORD, w.BOOL, w.DWORD)
        self.open.restype = w.HANDLE
        self.image = api.QueryFullProcessImageNameW
        self.image.argtypes = (w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD))
        self.image.restype = w.BOOL
        self.wait = api.WaitForSingleObject
        self.wait.argtypes = (w.HANDLE, w.DWORD)
        self.wait.restype = w.DWORD
        self.close_handle = api.CloseHandle
        self.close_handle.argtypes = (w.HANDLE,)
        self.close_handle.restype = w.BOOL
        self.owned = {}

    def record(self, exe, pid):
        if pid <= 0 or pid in self.owned:
            return False
        handle = self.open(0x00101000, False, pid)  # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            path = self.c.create_unicode_buffer(32768)
            size = self.w.DWORD(len(path))
            if self.image(handle, 0, path, self.c.byref(size)) and Path(path.value).resolve() == Path(exe).resolve():
                self.owned[pid] = handle
                return True
        except (OSError, RuntimeError, ValueError):
            pass
        finally:
            if pid not in self.owned:
                self.close_handle(handle)
        return False

    def live_pids(self):
        for pid, handle in tuple(self.owned.items()):
            if self.wait(handle, 0) == 0:  # WAIT_OBJECT_0
                self.close_handle(self.owned.pop(pid))
        # Keep a process-object handle open while checking HWNDs: a bare PID
        # would not distinguish a later unrelated process reusing the number.
        return frozenset(self.owned)

    def dispose(self):
        for handle in self.owned.values():
            self.close_handle(handle)
        self.owned.clear()


class SlicerShutdown(QtCore.QObject):
    """Continue the original close only after each owned process exits."""

    def __init__(self, window, text, release, find_and_close, *, processes=None):
        super().__init__(window)
        self.window, self.text = window, text
        self.release, self.find_and_close = release, find_and_close
        self.processes = processes
        if self.processes is None and sys.platform == 'win32':
            try:
                self.processes = WindowsSlicerProcesses()
            except (OSError, AttributeError):
                _LOG.warning('Unable to track Windows slicer shutdown', exc_info=True)
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(200)
        self.timer.timeout.connect(self.poll)
        self.prompt = None
        self.sent = set()
        self.deadline = 0.
        QtWidgets.QApplication.instance().aboutToQuit.connect(self.dispose)

    @property
    def waiting(self):
        return self.prompt is not None

    def record(self, exe, pid):
        if self.processes is not None:
            self.processes.live_pids()
            self.processes.record(exe, pid)

    def may_close(self):
        if self.waiting:
            return False
        if not self.release():
            return False
        if self.processes is not None and self.processes.live_pids():
            self.sent.clear()
            self.deadline = time.monotonic() + 12.
            dialog = QtWidgets.QProgressDialog(
                self.text('Waiting for slicers to close. Answer any save prompts in the slicer.'),
                self.text('Keep FluentCAD open'), 0, 0, self.window,
            )
            dialog.setWindowTitle('FluentCAD')
            dialog.setMinimumDuration(0)
            dialog.setAttribute(QtCore.Qt.WA_ShowWithoutActivating)
            dialog.setAutoClose(False)
            dialog.canceled.connect(self.cancel)
            self.prompt = dialog
            dialog.show()
            # Let the Win32/Qt message loop finish restoring the detached
            # windows before we send WM_CLOSE. Never block it waiting for a slicer.
            self.timer.start()
            return False
        return True

    def cancel(self):
        self.timer.stop()
        self.sent.clear()
        if self.prompt is not None:
            dialog, self.prompt = self.prompt, None
            dialog.hide()
            dialog.deleteLater()

    def poll(self):
        if not self.waiting:
            return
        live = self.processes.live_pids()
        if not live:
            self.cancel()
            self.schedule_close()
            return
        for pid in live - self.sent:
            if self.find_and_close(pid):
                self.sent.add(pid)  # Honor the slicer user's Cancel; no repeated WM_CLOSE.
        if time.monotonic() > self.deadline:
            self.prompt.setLabelText(self.text(
                'A slicer is still open. Close it in its own window, or keep FluentCAD open.'
            ))

    def schedule_close(self):
        # Do not reenter QMainWindow.close from its own event filter.
        QtCore.QTimer.singleShot(0, self.window.close)

    def dispose(self):
        self.cancel()
        if self.processes is not None:
            self.processes.dispose()
