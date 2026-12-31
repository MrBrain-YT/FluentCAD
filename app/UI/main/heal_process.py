"""Cancellable, bounded native face removal. Only the affected solid leaves Qt."""
import atexit
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

from PySide6 import QtCore, QtNetwork
from shiboken6 import isValid
from UI.model import heal_worker
from UI.model.delete_face_heal import HealStopped


TIMEOUT_MS = 15_000


class _HealInput(QtCore.QObject):
    """Keep paint and timers active during OCCT work without a modal window."""

    def __init__(self, loop):
        super().__init__()
        self.loop = loop
        self.cancelled = False

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QtCore.QEvent.ShortcutOverride:
            event.accept()
            return True
        if kind == QtCore.QEvent.KeyPress:
            if event.key() == QtCore.Qt.Key_Escape:
                self.cancelled = True
                self.loop.quit()
            return True
        return kind in (QtCore.QEvent.Shortcut, QtCore.QEvent.KeyRelease, QtCore.QEvent.MouseButtonPress,
                        QtCore.QEvent.MouseButtonRelease, QtCore.QEvent.MouseButtonDblClick, QtCore.QEvent.Wheel,
                        QtCore.QEvent.ContextMenu, QtCore.QEvent.TouchBegin, QtCore.QEvent.Drop)


def _windows_job(pid):
    """Even a wedged native call must die if the GUI is forcibly terminated."""
    import _winapi
    import ctypes as ct
    from ctypes.wintypes import DWORD, HANDLE

    class ExtendedLimits(ct.Structure):
        # JOBOBJECT_EXTENDED_LIMIT_INFORMATION, including its basic limits.
        _fields_ = [('cpu_times', ct.c_int64 * 2), ('flags', DWORD),
                    ('working_sets', ct.c_size_t * 2), ('process_count', DWORD),
                    ('affinity', ct.c_size_t), ('priority', DWORD), ('scheduling', DWORD),
                    ('io_counters', ct.c_uint64 * 6), ('memory_limits', ct.c_size_t * 4)]

    kernel = ct.WinDLL('kernel32')
    kernel.CreateJobObjectW.restype = HANDLE
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        return None
    limits = ExtendedLimits(flags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    try:
        if kernel.SetInformationJobObject(HANDLE(job), 9, ct.byref(limits), ct.sizeof(limits)):
            child = _winapi.OpenProcess(0x101, False, pid)  # SET_QUOTA | TERMINATE
            try:
                if kernel.AssignProcessToJobObject(HANDLE(job), HANDLE(child)):
                    return job
            finally:
                _winapi.CloseHandle(child)
    except OSError:
        pass  # The child may already have exited.
    # A host job can forbid nesting. Qt shutdown and pipe EOF still apply.
    _winapi.CloseHandle(job)
    return None


def _start(process, folder):
    if getattr(sys, 'frozen', False):
        process.start(sys.executable, ['--heal-body', folder])
        return
    # On Windows the venv redirector starts another interpreter. Launch that
    # interpreter directly so killing the job cannot leave an OCCT orphan.
    python = sys.executable
    if sys.platform == 'win32' and sys.prefix != sys.base_prefix:
        python = sys._base_executable
        env = QtCore.QProcessEnvironment.systemEnvironment()
        env.insert('PYTHONPATH', str(Path(sys.prefix) / 'Lib' / 'site-packages'))
        process.setProcessEnvironment(env)
    # Do not let UI/model/types.py shadow the Python standard library.
    process.start(python, ['-P', '-B', str(Path(heal_worker.__file__).resolve()), folder])


class _Worker(QtCore.QObject):
    """One local connection per process, with at most one outstanding request."""

    def __init__(self, window):
        super().__init__(QtCore.QCoreApplication.instance())
        self.window = window
        self.launch = _start
        self.process = QtCore.QProcess()
        self.job = None
        if sys.platform == 'win32':
            self.process.started.connect(self._started)
        self.process.setStandardOutputFile(QtCore.QProcess.nullDevice())
        self.process.setStandardErrorFile(QtCore.QProcess.nullDevice())
        self.server = QtNetwork.QLocalServer(self)
        self.server.setSocketOptions(QtNetwork.QLocalServer.UserAccessOption)
        self.channel = None
        self.folder = TemporaryDirectory(prefix='fluentcad-heal-')
        self.startup = QtCore.QTimer(self)
        self.startup.setSingleShot(True)
        self.startup.timeout.connect(self.close)
        self.server.newConnection.connect(self._connected)
        self.oneshot = False
        self.process.finished.connect(self._finished)
        self.process.errorOccurred.connect(self._error)
        QtCore.QCoreApplication.instance().aboutToQuit.connect(self.close)
        if window is not None:
            window.destroyed.connect(self.close)
        self.number = 0
        self.loop = None
        self.closed = False

    def start(self):
        name = 'fluentcad-heal-' + uuid4().hex
        if not self.server.listen(name):
            # Restricted desktops may disable named pipes. Retain the
            # original bounded, isolated, one-shot path on these systems.
            self.oneshot = True
            return
        (Path(self.folder.name) / heal_worker.PIPE_MARKER).write_text(name, encoding='ascii')
        self.startup.start(TIMEOUT_MS)
        self._launch()

    def _launch(self):
        self.launch(self.process, self.folder.name)
        if self.process.state() == QtCore.QProcess.NotRunning:
            self.close()
            raise ValueError('Native healing failed to start.')

    def _finished(self, code, status):
        if (self.oneshot and not self.closed and self.loop is not None
                and code == 0 and status == QtCore.QProcess.NormalExit):
            try:
                self.result = (Path(self.folder.name) / 'result.brep').read_bytes()
                self.loop.quit()
                return
            except OSError:
                pass
        self.close()

    def _error(self, error):
        if error == QtCore.QProcess.FailedToStart:
            self.close()

    def _started(self):
        self.job = _windows_job(self.process.processId())

    def close(self):
        global _worker
        if self.closed:
            return
        self.closed = True
        if _worker is self:
            _worker = None
        self.startup.stop()
        if self.loop is not None:
            self.loop.quit()
        self.server.close()
        if self.channel is not None:
            self.channel.abort()
        if self.job is not None:
            import _winapi
            _winapi.CloseHandle(self.job)
            self.job = None
        if self.process.state() != QtCore.QProcess.NotRunning:
            self.process.kill()
            self.process.waitForFinished(1000)
        self.folder.cleanup()
        self.window = None
        self.deleteLater()

    def _connected(self):
        self.channel = self.server.nextPendingConnection()
        self.server.close()
        self.startup.stop()
        self.channel.disconnected.connect(self.close)
        self.channel.readyRead.connect(self._read)
        if self.loop is not None:
            self._send()

    def _send(self):
        if self.channel.write(self.packet) != len(self.packet):
            self.close()
        self.packet = None

    def _read(self):
        if self.loop is None or self.result is not None:
            self.close()
            return
        self.buffer.extend(bytes(self.channel.readAll()))
        header = heal_worker.HEADER
        if len(self.buffer) < header.size:
            return
        number, size = header.unpack_from(self.buffer)
        received = len(self.buffer) - header.size
        if number != self.number or received > size:
            self.close()
        elif received == size:
            self.result = bytes(memoryview(self.buffer)[header.size:])
            self.loop.quit()

    def remove(self, owner, data):
        self.startup.stop()
        self.number += 1
        self.packet = heal_worker.HEADER.pack(self.number, len(data)) + data
        self.buffer = bytearray()
        self.result = None
        self.loop = QtCore.QEventLoop()
        try:
            if self.oneshot:
                (Path(self.folder.name) / 'input.brep').write_bytes(data)
                self._launch()
            elif self.channel is not None:
                self._send()
            if not self.closed and self.result is None:
                self._wait(owner)
            if self.closed or self.result is None:
                raise ValueError('Native healing failed.')
            if not self.result:
                raise heal_worker.CannotHeal('The selected faces could not all be removed and healed.')
            return heal_worker.decode(self.result, self.folder.name)
        except heal_worker.CannotHeal:
            raise
        except Exception:
            self.close()
            raise
        finally:
            self.loop = self.packet = self.buffer = self.result = None
            if self.oneshot:
                self.close()

    def _wait(self, owner):
        deadline = QtCore.QTimer()
        deadline.setSingleShot(True)
        deadline.setTimerType(QtCore.Qt.PreciseTimer)
        deadline.timeout.connect(self.loop.quit)
        deadline.start(TIMEOUT_MS)
        app = QtCore.QCoreApplication.instance()
        guard = _HealInput(self.loop)
        status = getattr(self.window, 'statusBar', lambda: None)()
        tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
        message = tr('Healing selected faces… Esc to cancel.')
        delay = QtCore.QTimer()
        delay.setSingleShot(True)
        if status is not None:
            delay.timeout.connect(lambda: isValid(status) and status.showMessage(message))
        delay.start(150)
        app.installEventFilter(guard)
        try:
            self.loop.exec()
        finally:
            app.removeEventFilter(guard)
            delay.stop()
            if status is not None and isValid(status) and status.currentMessage() == message:
                status.clearMessage()
        if not deadline.isActive():
            raise HealStopped('Face healing timed out. The model was left unchanged.')
        if guard.cancelled or (not self.closed and self.result is None):
            raise HealStopped('Face deletion cancelled.')


_worker = None


@atexit.register
def _shutdown():
    if _worker is not None:
        _worker.close()


def _acquire(owner):
    global _worker
    window = getattr(owner, 'window', None)
    if _worker is not None:
        if _worker.loop is not None:
            raise ValueError('Native healing is busy.')
        if _worker.window is window and _worker.launch is _start:
            return _worker
        _worker.close()
    worker = _Worker(window)
    _worker = worker
    try:
        worker.start()
    except Exception:
        worker.close()
        raise
    return worker


def prewarm(owner):
    """Start loading OCCT asynchronously. Failure is retried on actual use."""
    if QtCore.QCoreApplication.instance() is None:
        return
    try:
        _acquire(owner)
    except (OSError, RuntimeError, ValueError):
        pass


def remove_in_worker(owner, stock, faces):
    data = heal_worker.request(stock, faces)
    return _acquire(owner).remove(owner, data)
