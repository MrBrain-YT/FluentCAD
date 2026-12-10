"""Optional Windows hosting for a slicer we launched, with a reversible fallback."""
from dataclasses import dataclass
from pathlib import Path
import sys
import time

from PySide6 import QtCore, QtWidgets


@dataclass(frozen=True)
class _NativeWindow:
    handle: int
    pid: int
    style: int
    rect: tuple[int, int, int, int]


def _local_step_args(executable, paths):
    """Match the upstream single-instance parser; only existing local STEP files."""
    try:
        exe = Path(executable).resolve(strict=True)
        models = tuple(Path(path).resolve(strict=True) for path in paths)
    except (OSError, RuntimeError, TypeError, ValueError):
        return None
    if (not models or not exe.is_file() or exe.suffix.casefold() != '.exe'
            or any(not item.is_file() or item.suffix.casefold() not in ('.step', '.stp') for item in models)):
        return None

    def quoted(value):
        # Both slicers decode v2.x single-instance messages as a semicolon
        # separated, C-style quoted argument list (first token ignored).
        text = str(value).replace(chr(92), chr(92) * 2).replace('"', chr(92) + '"')
        text = text.replace(chr(13), chr(92) + 'r').replace(chr(10), chr(92) + 'n')
        return '"' + text + '"'

    result = ';'.join(quoted(value) for value in (exe, *models))
    return result if len(result) <= 32768 else None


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
        self.client_to_screen = bind('ClientToScreen', w.BOOL, w.HWND, c.POINTER(w.POINT))
        self.show_window = bind('ShowWindowAsync', w.BOOL, w.HWND, c.c_int)
        self.window_class = bind('GetClassNameW', c.c_int, w.HWND, w.LPWSTR, c.c_int)
        self.get_property = bind('GetPropW', w.HANDLE, w.HWND, w.LPCWSTR)
        self.event_callback = c.WINFUNCTYPE(None, w.HANDLE, w.DWORD, w.HWND, w.LONG, w.LONG,
                                             w.DWORD, w.DWORD)
        self.hook_events = bind('SetWinEventHook', w.HANDLE, w.DWORD, w.DWORD, w.HMODULE,
                               self.event_callback, w.DWORD, w.DWORD, w.DWORD)
        self.unhook_events = bind('UnhookWinEvent', w.BOOL, w.HANDLE)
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

    def hosted_by(self, parent, window):
        return self.belongs_to(window.handle, window.pid) and self.parent(window.handle) == parent

    def resize(self, parent, window, *, frame=False):
        if not self.hosted_by(parent, window):
            return False
        rect = self.types.RECT()
        if not self.client_rect(parent, self.ctypes.byref(rect)):
            return False
        width, height = max(1, rect.right), max(1, rect.bottom)
        if not frame:
            origin = self.types.POINT(0, 0)
            area = self.types.RECT()
            if (self.client_to_screen(parent, self.ctypes.byref(origin))
                    and self.rect(window.handle, self.ctypes.byref(area))
                    and (area.left, area.top, area.right, area.bottom)
                    == (origin.x, origin.y, origin.x + width, origin.y + height)):
                return True
        return bool(self.position(window.handle, None, 0, 0, width, height,
                                  self._FRAME_ONLY if frame else self._NO_ACTIVATE))

    def watch_position(self, window, changed):
        # WINEVENT_OUTOFCONTEXT receives a notification in FluentCAD's Qt
        # event thread. No code or window procedure is installed in the slicer.
        @self.event_callback
        def observed(_hook, _event, hwnd, object_id, child_id, _thread_id, _when):
            if hwnd == window.handle and object_id == 0 and child_id == 0:
                changed()

        # EVENT_OBJECT_LOCATIONCHANGE; limit the hook to our launched process.
        handle = self.hook_events(0x800B, 0x800B, None, observed, window.pid, 0, 0)
        return (handle, observed) if handle else None  # Keep the ctypes callback alive.

    def stop_watching_position(self, registration):
        if registration is not None:
            self.unhook_events(registration[0])

    def set_drop_capture(self, parent, window, active):
        if not self.hosted_by(parent, window):
            return False
        return bool(self.show_window(window.handle, 0 if active else 4))  # SW_HIDE / SW_SHOWNOACTIVATE

    def send_models(self, parent, window, vendor, executable, paths):
        if vendor not in ('orca', 'bambu') or not self.hosted_by(parent, window):
            return False
        c, w = self.ctypes, self.types
        name = c.create_unicode_buffer(256)
        if (not self.window_class(window.handle, name, len(name)) or name.value != 'wxWindowNR'
                or not self.get_property(window.handle, 'Instance_Hash_Minor')
                or not self.get_property(window.handle, 'Instance_Hash_Major')):
            return False
        command = _local_step_args(executable, paths)
        if not command:
            return False

        class CopyData(c.Structure):
            _fields_ = [('kind', c.c_size_t), ('length', w.DWORD), ('data', c.c_void_p)]

        value = c.create_unicode_buffer(command)
        message = CopyData(1, c.sizeof(value), c.cast(value, c.c_void_p))
        result = c.c_size_t()
        sent = self.ping(window.handle, 0x004A, parent, c.addressof(message), 0x0003, 500, c.byref(result))
        # wxWidgets handles the registered callback but normally returns
        # its default zero LRESULT. Only the API return confirms delivery;
        # the slicer may still show its own import dialog afterwards.
        return bool(sent)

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
        self.position_registration = None
        self.drop_capture = False
        self.drop_hint = QtWidgets.QLabel('Drop .fcad here', self)
        self.drop_hint.setAlignment(QtCore.Qt.AlignCenter)
        self.drop_hint.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.drop_hint.hide()
        QtWidgets.QVBoxLayout(self).addWidget(self.drop_hint)
        self.pin_timer = QtCore.QTimer(self)
        self.pin_timer.setSingleShot(True)
        self.pin_timer.timeout.connect(self.pin_window)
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
            else:
                self.pin_window()  # Also works when the hook is unavailable.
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
                self.position_registration = self.backend.watch_position(session, self.schedule_pin)
                self.state_changed.emit('embedded')
                return
            self.release()
            self.state_changed.emit('fallback')
        elif time.monotonic() >= self.deadline:
            self.release()
            self.state_changed.emit('fallback')

    def schedule_pin(self):
        if self.session is not None and not self.pin_timer.isActive():
            self.pin_timer.start(0)

    def pin_window(self):
        if self.session is not None and self.isVisible() and not self.drop_capture:
            self.backend.resize(self.host_handle, self.session)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.pin_window()

    def set_drop_capture(self, enabled):
        enabled = bool(enabled)
        if self.session is None or self.drop_capture == enabled:
            return False
        if not self.backend.set_drop_capture(self.host_handle, self.session, enabled):
            return False
        self.drop_capture = enabled
        self.drop_hint.setVisible(enabled)
        if not enabled:
            self.pin_window()
        return True

    def send_models(self, vendor, executable, paths):
        return bool(self.session and self.backend.send_models(self.host_handle, self.session, vendor, executable, paths))

    def release(self):
        if self.drop_capture:
            self.set_drop_capture(False)
        if self.session is not None and not self.backend.detach(self.host_handle, self.session):
            self.state_changed.emit('detach_failed')
            return False
        if self.backend is not None:
            self.backend.stop_watching_position(self.position_registration)
        self.position_registration = None
        self.drop_capture = False
        self.drop_hint.hide()
        self.pin_timer.stop()
        self.timer.stop()
        self.session = None
        self.process_id = 0
        self.hide()
        return True
