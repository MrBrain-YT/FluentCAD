"""Optional Windows hosting for a verified slicer, with a reversible fallback."""
from dataclasses import dataclass
from pathlib import Path
import re
import logging
import sys
import time

from PySide6 import QtCore, QtWidgets


_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class _NativeWindow:
    handle: int
    pid: int
    style: int
    rect: tuple[int, int, int, int]


def _local_model_args(executable, paths):
    """Match the upstream single-instance parser; only existing local STEP or 3MF files."""
    try:
        exe = Path(executable).resolve(strict=True)
        models = tuple(Path(path).resolve(strict=True) for path in paths)
    except (OSError, RuntimeError, TypeError, ValueError):
        return None
    if (not models or not exe.is_file() or exe.suffix.casefold() != '.exe'
            or any(not item.is_file() or item.suffix.casefold() not in ('.step', '.stp', '.3mf') for item in models)):
        return None

    def quoted(value):
        # Both slicers decode v2.x single-instance messages as a semicolon
        # separated, C-style quoted argument list (first token ignored).
        text = str(value).replace(chr(92), chr(92) * 2).replace('"', chr(92) + '"')
        text = text.replace(chr(13), chr(92) + 'r').replace(chr(10), chr(92) + 'n')
        return '"' + text + '"'

    result = ';'.join(quoted(value) for value in (exe, *models))
    return result if len(result) <= 32768 else None


class _DropSurface(QtWidgets.QWidget):
    """Owns Qt drag/drop while the foreign slicer remains visible underneath."""
    paths_dropped = QtCore.Signal(object)

    def __init__(self, parent):
        super().__init__(parent, QtCore.Qt.Tool | QtCore.Qt.FramelessWindowHint
                         | QtCore.Qt.WindowDoesNotAcceptFocus)
        self.setAutoFillBackground(True)
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating)
        self.setObjectName('embeddedSlicerDropSurface')
        self.hide()

    @staticmethod
    def paths(event):
        return tuple(url.toLocalFile() for url in event.mimeData().urls()
                     if url.isLocalFile() and url.path().casefold().endswith('.fcad'))

    def dragEnterEvent(self, event):
        if self.paths(event):
            event.setDropAction(QtCore.Qt.CopyAction)
            event.accept()

    def dragMoveEvent(self, event):
        if self.paths(event):
            event.setDropAction(QtCore.Qt.CopyAction)
            event.accept()

    def dropEvent(self, event):
        if paths := self.paths(event):
            event.setDropAction(QtCore.Qt.CopyAction)
            event.accept()
            self.paths_dropped.emit(paths)


class _StartupWindows:
    """Suppress only our launched slicer's startup frames, not its dialogs."""

    def __init__(self, backend, pid, vendor):
        self.backend, self.pid, self.vendor = backend, pid, vendor
        self.splashes = set()
        self.registration = backend.watch_startup_windows(pid, self.observe)
        self.refresh()

    def observe(self, handle):
        kind = self.backend.startup_kind(handle, self.pid, vendor=self.vendor)
        if kind == 'splash' and self.backend.visible(handle):
            self.splashes.add(handle)
        if kind and self.backend.visible(handle):
            # Also catch the vendor's explicit second ShowWindow call; the
            # process's STARTUPINFO only affects the initial one.
            self.backend.show_window(handle, 0)  # SW_HIDE

    def refresh(self):
        for handle in self.backend.process_windows(self.pid):
            self.observe(handle)

    def splash_active(self):
        self.splashes = {handle for handle in self.splashes
                         if self.backend.startup_kind(handle, self.pid, vendor=self.vendor) == 'splash'}
        # Hiding the splash ourselves does not mean that initialization is
        # complete. wxSplashScreen is destroyed by the vendor when ready.
        return bool(self.splashes)

    def finish(self):
        self.backend.stop_watching_position(self.registration)
        self.registration = None
        self.splashes.clear()


class Win32WindowApi:
    # Preserve the external process' menus and document lifetime. Only the
    # top-level chrome and parent are temporarily changed.
    attach_pending = False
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
        self.ancestor = bind('GetAncestor', w.HWND, w.HWND, w.UINT)
        self.window_link = bind('GetWindow', w.HWND, w.HWND, w.UINT)
        self.rect = bind('GetWindowRect', w.BOOL, w.HWND, c.POINTER(w.RECT))
        self.client_rect = bind('GetClientRect', w.BOOL, w.HWND, c.POINTER(w.RECT))
        self.client_to_screen = bind('ClientToScreen', w.BOOL, w.HWND, c.POINTER(w.POINT))
        self.layer_alpha = bind('SetLayeredWindowAttributes', w.BOOL, w.HWND, w.COLORREF, w.BYTE, w.DWORD)
        self.show_window = bind('ShowWindowAsync', w.BOOL, w.HWND, c.c_int)
        self.window_class = bind('GetClassNameW', c.c_int, w.HWND, w.LPWSTR, c.c_int)
        self.get_property = bind('GetPropW', w.HANDLE, w.HWND, w.LPCWSTR)
        self.window_text = bind('GetWindowTextW', c.c_int, w.HWND, w.LPWSTR, c.c_int)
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
        self.post = bind('PostMessageW', w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        self.ping = bind('SendMessageTimeoutW', c.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM,
                         w.UINT, w.UINT, c.POINTER(c.c_size_t))

    def belongs_to(self, handle, pid):
        process = self.types.DWORD()
        return bool(self.process(handle, self.ctypes.byref(process)) and process.value == pid)

    def _main_frame_style(self, style):
        return bool((style & self._CAPTION) == self._CAPTION and style & self._SYSTEM_MENU
                    or style & self._THICKFRAME and style & self._SYSTEM_BUTTONS)

    def _instance_main_frame(self, hwnd):
        # Orca and Bambu tag their actual main frame at the end of post_init.
        # The printer/filament floating frames can otherwise look identical.
        return bool(self.get_property(hwnd, 'Instance_Hash_Minor')
                    and self.get_property(hwnd, 'Instance_Hash_Major'))

    def _anycubic_main_title(self, hwnd):
        value = self.ctypes.create_unicode_buffer(512)
        if not self.window_text(hwnd, value, len(value)):
            return False
        # Older Anycubic builds do not expose the instance properties.
        # Require the app name as the entire caption or a delimited suffix,
        # not just a word that could occur in a preference or tool window.
        title = value.value.strip().casefold()
        parts = re.split(r'\s+[-–—|]\s+', title)
        app = re.sub(r'[\s_-]+', '', parts[-1])
        return bool(re.fullmatch(r'anycubicslicer(?:next)?(?:v?\d+(?:\.\d+){1,4})?', app))

    def _bambu_main_title(self, hwnd):
        # The upstream MainFrame uses "project - BambuStudio", including
        # when its optional single-instance marker is not yet available.
        name = self.ctypes.create_unicode_buffer(256)
        title = self.ctypes.create_unicode_buffer(512)
        style = self.style(hwnd, -16)
        if (style & 0x08000000  # WS_DISABLED: a modal startup prompt still owns the frame.
                or not self.window_class(hwnd, name, len(name)) or name.value != 'wxWindowNR'
                or not self.window_text(hwnd, title, len(title)) or not self._main_frame_style(style)):
            return False
        suffix = re.split(r'\s+[-–—|]\s+', title.value.strip().casefold())[-1]
        return suffix in ('bambustudio', 'bambu studio')

    def _vendor_main_frame(self, hwnd, vendor):
        if self._instance_main_frame(hwnd):
            return True
        return (vendor == 'anycubic'
                and self.style(hwnd, -16) & self._SYSTEM_BUTTONS == self._SYSTEM_BUTTONS
                and self._anycubic_main_title(hwnd))

    def startup_kind(self, hwnd, pid, *, vendor=''):
        if not hwnd or not self.belongs_to(hwnd, pid):
            return None
        style, exstyle = self.style(hwnd, -16), self.style(hwnd, -20)
        name = self.ctypes.create_unicode_buffer(256)
        if not self.window_class(hwnd, name, len(name)):
            return None
        # Do not suppress native or wx dialogs. Orca and Bambu use the
        # wxSplashScreen no-caption, no-taskbar frame instead of a dialog.
        if (style & self._CHILD or exstyle & 0x00000001
                or name.value == '#32770'):  # WS_EX_DLGMODALFRAME / dialog
            return None
        if not self.parent(hwnd) and not exstyle & 0x80 and (
                self._vendor_main_frame(hwnd, vendor) if vendor else self._main_frame_style(style)):
            return 'main'
        if (not name.value.startswith('wxWindow') or style & self._CAPTION == self._CAPTION
                or style & (self._SYSTEM_MENU | self._SYSTEM_BUTTONS) or not exstyle & 0x80):
            return None
        if exstyle & 0x08:  # Older wx splash windows are also topmost.
            return 'splash'
        # OrcaSlicer 2.5.3 sets wxSTAY_ON_TOP only on macOS. On Windows,
        # wxSplashScreen is an untitled tool frame with a wxTLWHiddenParent
        # owner. Recognize that signature without hiding named settings tools.
        if vendor not in ('orca', 'bambu', 'anycubic'):
            return None
        owner = self.window_link(hwnd, 4)  # GW_OWNER
        if not owner or not self.belongs_to(owner, pid) or self.visible(owner):
            return None
        owner_name = self.ctypes.create_unicode_buffer(256)
        if not self.window_class(owner, owner_name, len(owner_name)) or owner_name.value != 'wxTLWHiddenParent':
            return None
        title = self.ctypes.create_unicode_buffer(512)
        self.window_text(hwnd, title, len(title))
        return 'splash' if not title.value.strip() else None

    def process_windows(self, pid):
        matches = []

        @self.enum_callback
        def visit(hwnd, _):
            if self.belongs_to(hwnd, pid):
                matches.append(int(hwnd))
            return True

        self.enumerate(visit, 0)
        return matches

    def watch_startup_windows(self, pid, changed):
        @self.event_callback
        def observed(_hook, _event, hwnd, object_id, child_id, _thread_id, _when):
            if hwnd and object_id == 0 and child_id == 0:
                changed(int(hwnd))

        # CREATE through SHOW, OUTOFCONTEXT and filtered to the new process.
        # Nothing runs inside the slicer's process.
        handle = self.hook_events(0x8000, 0x8002, None, observed, pid, 0, 0)
        return (handle, observed) if handle else None

    def find_window(self, pid, *, closing=False, vendor=''):
        candidates = []

        @self.enum_callback
        def visit(hwnd, _):
            if (not self.belongs_to(hwnd, pid) or self.parent(hwnd)
                    or self.style(hwnd, -20) & 0x00000081):  # tool window/modal dialog
                return True
            visible, minimized = self.visible(hwnd), self.iconic(hwnd)
            rect = self.types.RECT()
            if self.rect(hwnd, self.ctypes.byref(rect)):
                width, height = rect.right - rect.left, rect.bottom - rect.top
                style = self.style(hwnd, -16)
                # New startup uses SW_HIDE, and the slicer may restore a
                # minimized frame. Accept either only for a real main frame.
                # A large unframed splash is not a slicer window.
                main_frame = (self._vendor_main_frame(hwnd, vendor) if vendor else self._main_frame_style(style))
                # Prefer the registered vendor frame even over a larger
                # window with Bambu's title signature.
                title_match = (not main_frame and vendor == 'bambu' and visible and not minimized
                               and self._bambu_main_title(hwnd))
                if (main_frame or title_match) and (visible and closing or minimized or width >= 240 and height >= 180):
                    candidates.append((int(main_frame), int(visible and not minimized), width * height, int(hwnd)))
            return True

        self.enumerate(visit, 0)
        return max(candidates, default=(0, 0, 0, 0))[3]

    def close_detached(self, pid):
        hwnd = self.find_window(pid, closing=True)
        # Recheck at delivery, and never reach other application instances.
        if not hwnd or not self.belongs_to(hwnd, pid) or self.parent(hwnd):
            return False
        if not self.visible(hwnd) or self.iconic(hwnd):
            self.show_window(hwnd, 4)
        return bool(self.post(hwnd, 0x0010, 0, 0))  # WM_CLOSE, not termination

    def maximize_separate(self, hwnd, pid):
        # If docking cannot apply, restore a useful starting size only for
        # the real top-level window of the launched process.
        if not hwnd or not self.belongs_to(hwnd, pid) or self.parent(hwnd):
            return False
        return bool(self.show_window(hwnd, 3))  # SW_MAXIMIZE

    def _set_style(self, hwnd, value):
        self.ctypes.set_last_error(0)
        previous = self.set_style(hwnd, -16, value)
        return bool(previous or not self.ctypes.get_last_error())

    def embed(self, parent, hwnd, pid):
        self.attach_pending = False
        if not self.belongs_to(hwnd, pid) or self.parent(hwnd):
            return None
        # Avoid reparenting a process that is already hung or still busy
        # initializing. SWP_ASYNCWINDOWPOS also avoids waiting on its UI queue.
        reply = self.ctypes.c_size_t()
        if not self.ping(hwnd, 0, 0, 0, 0x0003, 80, self.ctypes.byref(reply)):  # WM_NULL
            # A ready-looking window can still be building its UI or profiles.
            # No native state has changed, so the owner can safely try again.
            self.attach_pending = True
            return None
        parent_dpi, child_dpi = self.awareness(parent), self.awareness(hwnd)
        if not parent_dpi or not child_dpi or not self.same_awareness(parent_dpi, child_dpi):
            _LOG.info('Slicer docking skipped: incompatible window DPI contexts (pid=%s)', pid)
            return None
        rect = self.types.RECT()
        if not self.rect(hwnd, self.ctypes.byref(rect)):
            return None
        needs_show = not self.visible(hwnd) or self.iconic(hwnd)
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
        if needs_show:
            # Show only after SetParent and initial positioning. No activation
            # or top-level flash for a startup window that honored SW_HIDE.
            self.show_window(hwnd, 4)  # SW_SHOWNOACTIVATE
        return original

    def hosted_by(self, parent, window):
        return self.belongs_to(window.handle, window.pid) and self.parent(window.handle) == parent

    def reveal_embedded(self, parent, window):
        # A vendor may restore its saved hidden state after the first show.
        # Only reveal our own docked child and only in a visible FluentCAD pane.
        if self.hosted_by(parent, window) and self.visible(parent) and (
            not self.visible(window.handle) or self.iconic(window.handle)
        ):
            self.show_window(window.handle, 4)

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

    def _owns_drop_surface(self, parent, window, surface):
        # The overlay is an owned top-level tool, not a layered WS_CHILD.
        # Windows 8+ only supports layered children for manifested apps;
        # Python and packaged launches need not advertise the same versions.
        owner = self.ancestor(parent, 2)  # GA_ROOT, not the foreign slicer
        return bool(owner and self.hosted_by(parent, window)
                    and self.window_link(surface, 4) == owner  # GW_OWNER
                    and not self.style(surface, -16) & self._CHILD)

    def configure_drop_surface(self, parent, window, surface):
        if not self._owns_drop_surface(parent, window, surface):
            _LOG.warning('Unable to verify ownership of the slicer drop overlay')
            return False
        original = self.style(surface, -20)
        self.ctypes.set_last_error(0)
        # WS_EX_LAYERED | WS_EX_NOACTIVATE, not WS_EX_TRANSPARENT.
        changed = self.set_style(surface, -20, (original | 0x08080000) & ~0x00000020)
        if not changed and self.ctypes.get_last_error():
            _LOG.warning('Unable to configure the slicer drop overlay (Win32 %s)', self.ctypes.get_last_error())
            return False
        # A zero-alpha window passes hit tests to the slicer. Keep one alpha
        # level to receive OLE drops without taking its controls away visually.
        if self.layer_alpha(surface, 0, 1, 0x2):
            return True
        _LOG.warning('Unable to make the slicer drop overlay transparent (Win32 %s)', self.ctypes.get_last_error())
        self.set_style(surface, -20, original)
        return False

    def position_drop_surface(self, parent, window, surface):
        if not self._owns_drop_surface(parent, window, surface):
            return False
        bounds, origin, current = self.types.RECT(), self.types.POINT(0, 0), self.types.RECT()
        if not (self.client_rect(parent, self.ctypes.byref(bounds))
                and self.client_to_screen(parent, self.ctypes.byref(origin))):
            return False
        width, height = bounds.right - bounds.left, bounds.bottom - bounds.top
        if width <= 0 or height <= 0:
            return False
        if (self.rect(surface, self.ctypes.byref(current))
                and (current.left, current.top, current.right, current.bottom)
                == (origin.x, origin.y, origin.x + width, origin.y + height)):
            return True
        # The tool stays above its owner but is never topmost and never pulls
        # FluentCAD to the foreground. Exact native coordinates handle DPI.
        return bool(self.position(surface, None, origin.x, origin.y, width, height, 0x0004 | 0x0010 | 0x0200))

    def caption_profile(self, parent, window, vendor):
        """Known wx custom title bars draw controls inside the client area."""
        # Orca and Bambu use BBLTopbar (30 DIPs high). Keep the vendor
        # title/menu on the left; only the rightmost three toolbar tools
        # need a host-owned surface. Ordinary native captions are stripped.
        if vendor not in ('orca', 'bambu', 'anycubic') or not self.hosted_by(parent, window):
            return None
        name = self.ctypes.create_unicode_buffer(256)
        if not self.window_class(window.handle, name, len(name)) or name.value != 'wxWindowNR':
            return None
        return (106, 30)

    def raise_host_child(self, parent, window, cover):
        if not self.hosted_by(parent, window) or self.parent(cover) != parent:
            return False
        # Avoid generating WINDOWPOSCHANGING/CHANGED (and recomposing the
        # attached GPU surface) if the caption is already topmost in its host.
        if self.window_link(parent, 5) == cover:  # GW_CHILD: first by Z order
            return True
        # HWND_TOP within this host only; never activate or raise a desktop
        # window. The cover belongs to FluentCAD, not to the slicer process.
        return bool(self.position(cover, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0200))

    def send_models(self, parent, window, vendor, executable, paths):
        if vendor not in ('orca', 'bambu') or not self.hosted_by(parent, window):
            return False
        c, w = self.ctypes, self.types
        name = c.create_unicode_buffer(256)
        if (not self.window_class(window.handle, name, len(name)) or name.value != 'wxWindowNR'
                or not self.get_property(window.handle, 'Instance_Hash_Minor')
                or not self.get_property(window.handle, 'Instance_Hash_Major')):
            return False
        command = _local_model_args(executable, paths)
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
        self._set_style(hwnd, window.style & ~self._MINIMIZE)
        self.position(hwnd, None, *window.rect, self._FRAME_ONLY)
        if not self.visible(hwnd) or self.iconic(hwnd):
            # A startup-hidden window must be visible after undocking so its
            # save dialog, or the fallback top-level window, remains usable.
            self.show_window(hwnd, 4)
        return True


class NativeSlicerHost(QtWidgets.QFrame):
    state_changed = QtCore.Signal(str)
    paths_dropped = QtCore.Signal(object)
    _WAIT_SECONDS = 20
    _BAMBU_WAIT_SECONDS = 45
    _ATTACH_RETRY_SECONDS = .75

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
        self.attach_retry_at = 0.
        self.maximize_on_fallback = True
        self.position_registration = None
        self.process_alive = None
        self.startup_windows = None
        self.drop_capture = False
        self.vendor = ''
        self.caption_size = None
        self.caption_cover = None
        self.drop_surface = _DropSurface(self)
        self.drop_surface.paths_dropped.connect(self.forward_drop)
        self.pin_timer = QtCore.QTimer(self)
        self.pin_timer.setSingleShot(True)
        self.pin_timer.timeout.connect(self.pin_window)
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(200)
        self.timer.timeout.connect(self.poll)
        self.hide()
        QtWidgets.QApplication.instance().aboutToQuit.connect(self.release)

    def forward_drop(self, paths):
        self.paths_dropped.emit(paths)

    @property
    def supported(self):
        return self.backend is not None

    @property
    def active(self):
        return self.session is not None or self.process_id != 0

    def watch(self, pid, *, vendor='', process_alive=None, shield_startup=False, maximize_on_fallback=True):
        if not self.supported or pid <= 0 or not self.release():
            return False
        self.vendor = vendor
        self.process_alive = process_alive
        self.maximize_on_fallback = maximize_on_fallback
        self.process_id = pid
        self.candidate = self.stable_polls = 0
        wait = self._BAMBU_WAIT_SECONDS if vendor == 'bambu' else self._WAIT_SECONDS
        self.deadline = time.monotonic() + wait
        self.attach_retry_at = 0.
        if shield_startup:
            self.startup_windows = _StartupWindows(self.backend, pid, vendor)
        self.timer.start()
        self.state_changed.emit('waiting')
        return True

    def poll(self):
        if self.process_id and self.process_alive is not None and not self.process_alive():
            # Never manipulate stale HWNDs after a verified process exits.
            self.session = None
            self.release()
            self.state_changed.emit('closed')
            return
        if self.session is not None:
            if not self.backend.belongs_to(self.session.handle, self.session.pid):
                self.session = None
                self.release()
                self.state_changed.emit('closed')
            elif not self.backend.hosted_by(self.host_handle, self.session):
                # If the foreign application recreated or detached its frame,
                # don't keep presenting an empty embedded viewport as active.
                self.fallback(self.session.handle)
            else:
                self.pin_window()  # Also works when the hook is unavailable.
            return
        if not self.process_id:
            return
        if self.startup_windows is not None:
            self.startup_windows.refresh()
        handle = (self.backend.find_window(self.process_id, vendor=self.vendor) if self.vendor
                  else self.backend.find_window(self.process_id))
        if handle and handle == self.candidate:
            self.stable_polls += 1
        else:
            self.candidate, self.stable_polls = handle, 0
        if self.stable_polls >= 2 and not (self.startup_windows and self.startup_windows.splash_active()):
            if self.attach_retry_at and time.monotonic() < self.attach_retry_at:
                return
            # Finalize the Qt native hierarchy before a foreign HWND is
            # attached. Showing the host or promoting a late caption widget
            # to native can otherwise rearrange that hierarchy after SetParent.
            self.show()
            self.host_handle = int(self.winId())
            if self.vendor:
                self.prepare_caption_cover()
                self.host_handle = int(self.winId())
            session = self.backend.embed(self.host_handle, handle, self.process_id)
            if session is not None:
                self.session = session
                self.backend.resize(self.host_handle, session)
                self.position_registration = self.backend.watch_position(session, self.schedule_pin)
                self.caption_size = (self.backend.caption_profile(self.host_handle, session, self.vendor)
                                     if self.vendor else None)
                self.pin_caption_cover()
                if self.backend.hosted_by(self.host_handle, session):
                    self.finish_startup()
                    self.state_changed.emit('embedded')
                    return
            elif getattr(self.backend, 'attach_pending', False) is True:
                now = time.monotonic()
                if now < self.deadline:
                    self.attach_retry_at = min(now + self._ATTACH_RETRY_SECONDS, self.deadline)
                    self.hide()
                    return
            self.fallback(handle)
        elif time.monotonic() >= self.deadline:
            self.fallback(handle)

    def finish_startup(self):
        if self.startup_windows is not None:
            guard, self.startup_windows = self.startup_windows, None
            guard.finish()

    def fallback(self, handle):
        pid, maximize = self.process_id, self.maximize_on_fallback
        if self.release():
            if handle and maximize:
                self.backend.maximize_separate(handle, pid)
            self.state_changed.emit('fallback')

    def schedule_pin(self):
        if self.session is not None and not self.drop_capture and not self.pin_timer.isActive():
            self.pin_timer.start(0)

    def pin_window(self):
        # The OLE drag is running a nested UI loop. Leave the live slicer
        # and transparent tool frozen in place rather than resizing/raising
        # native surfaces and competing with pointer updates.
        if self.session is not None and self.isVisible() and not self.drop_capture:
            self.backend.resize(self.host_handle, self.session)
            self.backend.reveal_embedded(self.host_handle, self.session)
            self.pin_caption_cover()

    def pin_caption_cover(self):
        if not self.caption_size or not self.isVisible():
            if self.caption_cover is not None:
                self.caption_cover.hide()
            return
        width, height = self.caption_size
        width, height = min(width, self.width()), min(height, self.height())
        rect = QtCore.QRect(self.width() - width, 0, width, height)
        if self.caption_cover.geometry() != rect:
            self.caption_cover.setGeometry(rect)
        if self.caption_cover.isHidden():
            self.caption_cover.show()
        self.backend.raise_host_child(self.host_handle, self.session, self.caption_handle())

    def prepare_caption_cover(self):
        if self.caption_cover is None:
            cover = QtWidgets.QLabel(self)
            cover.setObjectName('embeddedSlicerCaptionCover')
            cover.setAccessibleName('Embedded slicer window controls hidden')
            cover.setAttribute(QtCore.Qt.WA_DontCreateNativeAncestors)
            cover.setFocusPolicy(QtCore.Qt.NoFocus)
            cover.setStyleSheet('background-color: #262e30; border: 0;')
            cover.hide()
            self.caption_cover = cover
            self.caption_handle()

    def caption_handle(self):
        # QWidget.winId() promotes this specific overlay to a native child.
        return int(self.caption_cover.winId())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.drop_capture:
            # A real geometry change is different from the idle pin timer.
            # Keep the drop target on-screen without moving the slicer mid-drag.
            if not self.backend.position_drop_surface(self.host_handle, self.session, self.drop_surface_handle()):
                self.clear_drop_capture()
        else:
            self.pin_window()

    def drop_surface_handle(self):
        return int(self.drop_surface.winId())

    def hideEvent(self, event):
        self.clear_drop_capture()
        super().hideEvent(event)

    def clear_drop_capture(self):
        self.drop_capture = False
        self.drop_surface.setAcceptDrops(False)
        self.drop_surface.hide()

    def set_drop_capture(self, enabled):
        enabled = bool(enabled)
        if self.session is None or self.drop_capture == enabled:
            return False
        if not enabled:
            self.clear_drop_capture()
            self.pin_window()
            return True
        if not self.isVisible():
            return False
        handle = self.drop_surface_handle()
        tool = self.drop_surface.windowHandle()
        owner = self.window().windowHandle()
        if tool is not None and owner is not None and tool.transientParent() != owner:
            tool.setTransientParent(owner)
            handle = self.drop_surface_handle()
        if not (self.backend.configure_drop_surface(self.host_handle, self.session, handle)
                and self.backend.position_drop_surface(self.host_handle, self.session, handle)):
            return False
        self.drop_surface.show()
        # Qt can recompute native geometry on show. Place the visible tool
        # precisely before registering the HWND as Qt's OLE drop target.
        if not self.backend.position_drop_surface(self.host_handle, self.session, handle):
            self.clear_drop_capture()
            return False
        self.drop_surface.setAcceptDrops(True)
        self.drop_capture = True
        self.pin_timer.stop()
        return True

    def send_models(self, vendor, executable, paths):
        return bool(self.session and self.backend.send_models(self.host_handle, self.session, vendor, executable, paths))

    def release(self):
        self.finish_startup()
        if self.drop_capture:
            self.set_drop_capture(False)
        if self.session is not None and not self.backend.detach(self.host_handle, self.session):
            self.state_changed.emit('detach_failed')
            return False
        if self.backend is not None:
            self.backend.stop_watching_position(self.position_registration)
        self.position_registration = None
        self.drop_capture = False
        self.caption_size = None
        self.vendor = ''
        if self.caption_cover is not None:
            self.caption_cover.hide()
        self.drop_surface.hide()
        self.pin_timer.stop()
        self.timer.stop()
        self.session = None
        self.process_id = 0
        self.process_alive = None
        self.hide()
        return True
