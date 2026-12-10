"""Optional Windows hosting for a slicer we launched, with a reversible fallback."""
from dataclasses import dataclass
import sys
import time

from PySide6 import QtCore, QtWidgets


@dataclass(frozen=True)
class _NativeWindow:
    handle: int
    pid: int
    style: int
    rect: tuple[int, int, int, int]


class Win32WindowApi:
    # Preserve the external process' menus and document lifetime. Only the
    # top-level chrome and parent are temporarily changed.
    _CHILD = 0x40000000
    _POPUP = 0x80000000
    _CAPTION = 0x00C00000
    _THICKFRAME = 0x00040000
    _SYSTEM_MENU = 0x00080000
    _SYSTEM_BUTTONS = 0x00030000
    _MAXIMIZE = 0x01000000
    _MINIMIZE = 0x20000000
    _FRAME_ONLY = 0x0020 | 0x0004 | 0x0010 | 0x4000
    _NO_ACTIVATE = 0x0004 | 0x0010 | 0x4000  # SWP_ASYNCWINDOWPOS

    def __init__(self):
        import ctypes as c
        from ctypes import wintypes as w

        self.ctypes, self.types = c, w
        user = c.WinDLL('user32', use_last_error=True)
        self.enum_callback = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

        def bind(name, result, *args):
            method = getattr(user, name)
            method.restype, method.argtypes = result, args
            return method

        self.enumerate = bind('EnumWindows', w.BOOL, self.enum_callback, w.LPARAM)
        self.process = bind('GetWindowThreadProcessId', w.DWORD, w.HWND, c.POINTER(w.DWORD))
        self.visible = bind('IsWindowVisible', w.BOOL, w.HWND)
        self.iconic = bind('IsIconic', w.BOOL, w.HWND)
        self.parent = bind('GetParent', w.HWND, w.HWND)
        self.rect = bind('GetWindowRect', w.BOOL, w.HWND, c.POINTER(w.RECT))
        self.client_rect = bind('GetClientRect', w.BOOL, w.HWND, c.POINTER(w.RECT))
        suffix = 'LongPtrW' if c.sizeof(c.c_void_p) == 8 else 'LongW'
        self.style = bind(f'GetWindow{suffix}', c.c_ssize_t, w.HWND, c.c_int)
        self.set_style = bind(f'SetWindow{suffix}', c.c_ssize_t, w.HWND, c.c_int, c.c_ssize_t)
        self.set_parent = bind('SetParent', w.HWND, w.HWND, w.HWND)
        self.position = bind('SetWindowPos', w.BOOL, w.HWND, w.HWND,
                             c.c_int, c.c_int, c.c_int, c.c_int, w.UINT)
        self.awareness = bind('GetWindowDpiAwarenessContext', c.c_void_p, w.HWND)
        self.same_awareness = bind('AreDpiAwarenessContextsEqual', w.BOOL, c.c_void_p, c.c_void_p)
        self.ping = bind('SendMessageTimeoutW', c.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM,
                         w.UINT, w.UINT, c.POINTER(c.c_size_t))

    def belongs_to(self, handle, pid):
        process = self.types.DWORD()
        return bool(self.process(handle, self.ctypes.byref(process)) and process.value == pid)

    def find_window(self, pid):
        candidates = []

        @self.enum_callback
        def visit(hwnd, _):
            if (not self.belongs_to(hwnd, pid) or not self.visible(hwnd) or self.iconic(hwnd)
                    or self.parent(hwnd) or self.style(hwnd, -20) & 0x00000080):  # WS_EX_TOOLWINDOW
                return True
            rect = self.types.RECT()
            if self.rect(hwnd, self.ctypes.byref(rect)):
                width, height = rect.right - rect.left, rect.bottom - rect.top
                if width >= 480 and height >= 320:
                    candidates.append((width * height, int(hwnd)))
            return True

        self.enumerate(visit, 0)
        return max(candidates, default=(0, 0))[1]

    def _set_style(self, hwnd, value):
        self.ctypes.set_last_error(0)
        previous = self.set_style(hwnd, -16, value)
        return bool(previous or not self.ctypes.get_last_error())

    def embed(self, parent, hwnd, pid):
        if not self.belongs_to(hwnd, pid) or self.parent(hwnd):
            return None
        # Avoid reparenting a process that is already hung or still busy
        # initializing. SWP_ASYNCWINDOWPOS also avoids waiting on its UI queue.
        reply = self.ctypes.c_size_t()
        if not self.ping(hwnd, 0, 0, 0, 0x0003, 80, self.ctypes.byref(reply)):  # WM_NULL
            return None
        parent_dpi, child_dpi = self.awareness(parent), self.awareness(hwnd)
        if not parent_dpi or not child_dpi or not self.same_awareness(parent_dpi, child_dpi):
            return None
        rect = self.types.RECT()
        if not self.rect(hwnd, self.ctypes.byref(rect)):
            return None
        old_style = self.style(hwnd, -16) & 0xffffffff
        original = _NativeWindow(hwnd, pid, old_style,
                                 (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top))
        strip = (self._POPUP | self._CAPTION | self._THICKFRAME | self._SYSTEM_MENU
                 | self._SYSTEM_BUTTONS | self._MAXIMIZE | self._MINIMIZE)
        if not self._set_style(hwnd, (old_style & ~strip) | self._CHILD):
            return None
        self.set_parent(hwnd, parent)
        if self.parent(hwnd) != parent:
            self.detach(parent, original)
            return None
        # Keep the original state even on a resize error so release can
        # restore the window; never orphan a successfully reparented window.
        self.resize(parent, original, frame=True)
        return original

    def resize(self, parent, window, *, frame=False):
        if not self.belongs_to(window.handle, window.pid) or self.parent(window.handle) != parent:
            return False
        rect = self.types.RECT()
        if not self.client_rect(parent, self.ctypes.byref(rect)):
            return False
        return bool(self.position(window.handle, None, 0, 0, max(1, rect.right), max(1, rect.bottom),
                                  self._FRAME_ONLY if frame else self._NO_ACTIVATE))

    def detach(self, parent, window):
        hwnd = window.handle
        if not self.belongs_to(hwnd, window.pid):
            return True  # Never manipulate a recycled handle.
        current_parent = self.parent(hwnd)
        if current_parent and current_parent != parent:
            return True  # Another host now owns it; do not steal it.
        if current_parent:
            self.set_parent(hwnd, None)
            if self.parent(hwnd) == parent:
                return False
        self._set_style(hwnd, window.style)
        self.position(hwnd, None, *window.rect, self._FRAME_ONLY)
        return True


class NativeSlicerHost(QtWidgets.QFrame):
    state_changed = QtCore.Signal(str)
    _WAIT_SECONDS = 12

    def __init__(self, parent=None, *, backend=None):
        super().__init__(parent)
        self.setObjectName('nativeSlicerViewport')
        self.setAccessibleName('Slicer viewport')
        self.backend = backend
        if backend is None and sys.platform == 'win32':
            try:
                self.backend = Win32WindowApi()
            except (OSError, AttributeError):
                pass
        self.session = None
        self.process_id = 0
        self.host_handle = 0
        self.candidate = 0
        self.stable_polls = 0
        self.deadline = 0.
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(200)
        self.timer.timeout.connect(self.poll)
        self.hide()
        QtWidgets.QApplication.instance().aboutToQuit.connect(self.release)

    @property
    def supported(self):
        return self.backend is not None

    @property
    def active(self):
        return self.session is not None or self.process_id != 0

    def watch(self, pid):
        if not self.supported or pid <= 0 or not self.release():
            return False
        self.process_id = pid
        self.candidate = self.stable_polls = 0
        self.deadline = time.monotonic() + self._WAIT_SECONDS
        self.timer.start()
        self.state_changed.emit('waiting')
        return True

    def poll(self):
        if self.session is not None:
            if not self.backend.belongs_to(self.session.handle, self.session.pid):
                self.session = None
                self.release()
                self.state_changed.emit('closed')
            return
        if not self.process_id:
            return
        handle = self.backend.find_window(self.process_id)
        if handle and handle == self.candidate:
            self.stable_polls += 1
        else:
            self.candidate, self.stable_polls = handle, 0
        if self.stable_polls >= 2:
            self.host_handle = int(self.winId())
            session = self.backend.embed(self.host_handle, handle, self.process_id)
            if session is not None:
                self.session = session
                self.show()
                self.backend.resize(self.host_handle, session)
                self.state_changed.emit('embedded')
                return
            self.release()
            self.state_changed.emit('fallback')
        elif time.monotonic() >= self.deadline:
            self.release()
            self.state_changed.emit('fallback')

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.session is not None:
            self.backend.resize(self.host_handle, self.session)

    def release(self):
        if self.session is not None and not self.backend.detach(self.host_handle, self.session):
            self.state_changed.emit('detach_failed')
            return False
        self.timer.stop()
        self.session = None
        self.process_id = 0
        self.hide()
        return True
