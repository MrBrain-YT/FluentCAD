"""Smoke-test hosting and releasing a second process's window on a Windows desktop."""
import ctypes
from ctypes import wintypes as win
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time


def visible_desktop():
    if sys.platform != 'win32':
        return False

    class UserObjectFlags(ctypes.Structure):
        _fields_ = [('inherit', win.BOOL), ('reserved', win.BOOL), ('flags', win.DWORD)]

    user = ctypes.WinDLL('user32', use_last_error=True)
    station = user.GetProcessWindowStation
    station.restype, station.argtypes = win.HANDLE, []
    info = user.GetUserObjectInformationW
    info.restype = win.BOOL
    info.argtypes = (win.HANDLE, ctypes.c_int, ctypes.c_void_p, win.DWORD, ctypes.POINTER(win.DWORD))
    flags = UserObjectFlags()
    handle = station()
    return bool(handle and info(handle, 1, ctypes.byref(flags), ctypes.sizeof(flags), None)
                and flags.flags & 1)  # UOI_FLAGS and WSF_VISIBLE


def main():
    if not visible_desktop():
        print('SKIP: no visible Windows window station available.')
        return

    os.environ['QT_QPA_PLATFORM'] = 'windows'
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets
    from UI.main.project_drag_preview import ProjectDragCard
    from UI.main.slicer_host import NativeSlicerHost
    from UI.main.slicer_shutdown import SlicerShutdown, WindowsSlicerProcesses
    from UI.main.slicer_transfer_format import TransferDropPanel
    from UI.model.slicer_processes import launch_hidden_windows, windows_slicer_matches

    app = QtWidgets.QApplication([])
    parent = QtWidgets.QWidget()
    parent.resize(900, 600)
    host = NativeSlicerHost(parent)
    assert host.supported, 'Windows host not available'
    QtWidgets.QVBoxLayout(parent).addWidget(host)
    parent.show()
    app.processEvents()
    exchange = TemporaryDirectory(prefix='fluentcad-slicer-smoke-')
    prompt_ready = Path(exchange.name) / 'prompt-ready'
    acknowledge = Path(exchange.name) / 'acknowledge'
    frame_ready = Path(exchange.name) / 'frame-ready'
    show_splash = Path(exchange.name) / 'show-splash'
    splash_shown = Path(exchange.name) / 'splash-shown'
    finish_splash = Path(exchange.name) / 'finish-splash'
    child = launch_hidden_windows(sys.executable, ['-c', '''
import ctypes
from ctypes import wintypes
from pathlib import Path
import sys
from PySide6 import QtCore, QtWidgets

ready, acknowledge, frame_ready, show_splash, splash_shown, finish_splash = map(Path, sys.argv[1:])
app = QtWidgets.QApplication([])
app.setQuitOnLastWindowClosed(False)
buttons = QtWidgets.QMessageBox.StandardButton

class SlicerFixture(QtWidgets.QWidget):
    discard_confirmed = False

    def closeEvent(self, event):
        if self.discard_confirmed:
            event.accept()
            return
        event.ignore()
        if hasattr(self, 'save_prompt'):
            return
        self.save_prompt = QtWidgets.QMessageBox(
            QtWidgets.QMessageBox.Icon.Question, "Unsaved model",
            "Discard the test changes?", buttons.Discard | buttons.Cancel, self
        )
        self.save_prompt.finished.connect(self.answer)
        self.save_prompt.open()
        ready.touch()

    def answer(self, result):
        if result == buttons.Discard.value:
            self.discard_confirmed = True
            QtCore.QTimer.singleShot(0, app.quit)
        else:
            self.save_prompt.deleteLater()
            del self.save_prompt

window = SlicerFixture()
window.setWindowTitle("Detached slicer test fixture")
window.resize(365, 250)
window.show()
# A vendor may restore an explicitly hidden window from its own settings.
# Reproduce that condition even if Qt made additional ShowWindow calls.
user = ctypes.WinDLL('user32')
show = user.ShowWindow
show.argtypes, show.restype = (wintypes.HWND, ctypes.c_int), wintypes.BOOL
show(int(window.winId()), 0)
# Reproduce the actual Orca 2.5.3 Win32 signature: no TOPMOST,
# WS_EX_TOOLWINDOW, empty title and an invisible wx taskbar owner.
wndproc_t = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                               wintypes.WPARAM, wintypes.LPARAM)
default_proc = user.DefWindowProcW
default_proc.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
default_proc.restype = ctypes.c_ssize_t

@wndproc_t
def wndproc(hwnd, msg, wparam, lparam):
    return default_proc(hwnd, msg, wparam, lparam)

class WindowClass(ctypes.Structure):
    _fields_ = [('style', wintypes.UINT), ('proc', wndproc_t),
                ('class_extra', ctypes.c_int), ('window_extra', ctypes.c_int),
                ('instance', wintypes.HANDLE), ('icon', wintypes.HANDLE),
                ('cursor', wintypes.HANDLE), ('background', wintypes.HANDLE),
                ('menu_name', wintypes.LPCWSTR), ('class_name', wintypes.LPCWSTR)]

module = ctypes.WinDLL('kernel32').GetModuleHandleW
module.argtypes, module.restype = (wintypes.LPCWSTR,), wintypes.HANDLE
instance = module(None)
register = user.RegisterClassW
register.argtypes, register.restype = (ctypes.POINTER(WindowClass),), wintypes.WORD
create = user.CreateWindowExW
create.argtypes = (wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                   wintypes.HWND, wintypes.HANDLE, wintypes.HANDLE, ctypes.c_void_p)
create.restype = wintypes.HWND
destroy = user.DestroyWindow
destroy.argtypes, destroy.restype = (wintypes.HWND,), wintypes.BOOL
for name in ('wxTLWHiddenParent', 'wxWindowNR'):
    native_class = WindowClass(0, wndproc, 0, 0, instance, None, None, 6, None, name)
    assert register(ctypes.byref(native_class))
splash_owner = create(0, 'wxTLWHiddenParent', '', 0x80000000,
                      0, 0, 1, 1, None, None, instance, None)
splash_hwnd = create(0x00000080, 'wxWindowNR', '', 0x80000000,
                     160, 160, 480, 480, splash_owner, None, instance, None)
assert splash_owner and splash_hwnd
auxiliary = QtWidgets.QWidget()
auxiliary.setWindowTitle("Detached printer/material settings")
auxiliary.resize(720, 520)
tag = user.SetPropW
tag.argtypes, tag.restype = (wintypes.HWND, wintypes.LPCWSTR, wintypes.HANDLE), wintypes.BOOL
splash_started = splash_finished = False
frame_ready.write_text(f'{int(window.winId())} {int(splash_hwnd)} {int(auxiliary.winId())}', encoding='ascii')

def respond():
    global splash_started, splash_finished
    if not splash_started and show_splash.exists():
        splash_started = True
        show(splash_hwnd, 5)
        splash_shown.touch()
    if splash_started and not splash_finished and finish_splash.exists():
        splash_finished = True
        assert destroy(splash_hwnd)
        assert destroy(splash_owner)
        for name in ('Instance_Hash_Minor', 'Instance_Hash_Major'):
            assert tag(int(window.winId()), name, 1)
    if acknowledge.exists() and hasattr(window, 'save_prompt'):
        window.save_prompt.button(buttons.Discard).click()

answer_timer = QtCore.QTimer()
answer_timer.timeout.connect(respond)
answer_timer.start(25)
sys.exit(app.exec())
''', str(prompt_ready), str(acknowledge), str(frame_ready),
                                       str(show_splash), str(splash_shown), str(finish_splash)])
    registry = WindowsSlicerProcesses()
    shutdown = SlicerShutdown(parent, str, host.release, host.backend.close_detached, processes=registry)

    def wait_until(condition, seconds=10):
        deadline = time.monotonic() + seconds
        while not condition() and time.monotonic() < deadline:
            QtTest.QTest.qWait(25)  # Keep the host's native message queue moving.
        return condition()
    try:
        assert registry.record(sys.executable, child.pid), 'The launched process was not verified'
        assert registry.live_pids() == {child.pid}
        # This Qt fixture is not a vendor slicer. Reuse the known custom
        # caption geometry to verify the real Win32 input hit target.
        host.backend.caption_profile = lambda *_: (106, 30)
        assert wait_until(lambda: frame_ready.is_file() and frame_ready.stat().st_size), 'No startup frame'
        hidden_hwnd, splash_hwnd, auxiliary_hwnd = map(int, frame_ready.read_text(encoding='ascii').split())
        assert host.backend.belongs_to(hidden_hwnd, child.pid)
        assert not host.backend.visible(hidden_hwnd), 'Startup fixture was visible before docking'
        assert host.backend.startup_kind(splash_hwnd, child.pid, vendor='orca') == 'splash'
        assert host.watch(child.pid, vendor='orca', process_alive=lambda: child.poll() is None,
                          shield_startup=True), 'Windows host not available'
        show_splash.touch()
        assert wait_until(lambda: splash_shown.is_file() and not host.backend.visible(splash_hwnd)
                          and host.startup_windows is not None and host.startup_windows.splash_active()), (
            'The later startup splash was not suppressed'
        )
        QtTest.QTest.qWait(650)
        assert host.session is None, 'The viewport appeared before the splash finished'
        assert host.backend.find_window(child.pid, vendor='orca') == 0, 'Unmarked auxiliary frame selected'
        finish_splash.touch()
        deadline = time.monotonic() + 10.
        while host.session is None and child.poll() is None and time.monotonic() < deadline:
            QtTest.QTest.qWait(50)
        session = host.session
        assert session is not None and session.handle == hidden_hwnd, 'The hidden fixture was not embedded'
        assert not host.backend.parent(auxiliary_hwnd), 'The auxiliary frame was reparented'
        assert wait_until(lambda: host.backend.visible(session.handle)), 'The docked fixture was not shown'
        native_parent = host.backend.parent(session.handle)
        assert native_parent == host.host_handle == int(host.winId()), (
            f'Wrong native parent: child={session.handle}, actual={native_parent}, '
            f'original host={host.host_handle}, current host={int(host.winId())}'
        )
        user = ctypes.WinDLL('user32', use_last_error=True)
        hit_child = user.ChildWindowFromPointEx
        hit_child.restype, hit_child.argtypes = win.HWND, (win.HWND, win.POINT, win.UINT)
        dpi = user.GetDpiForWindow
        dpi.restype, dpi.argtypes = win.UINT, (win.HWND,)
        scale = dpi(host.host_handle) / 96
        width = host.backend.types.RECT()
        assert host.backend.client_rect(host.host_handle, ctypes.byref(width))
        caption_hit = hit_child(host.host_handle, win.POINT(width.right - 10, round(12 * scale)), 0x7)
        viewport_hit = hit_child(host.host_handle, win.POINT(20, round(52 * scale)), 0x7)
        assert caption_hit == host.caption_handle(), 'The vendor caption controls can still receive clicks'
        assert viewport_hit == session.handle, 'The viewport is not interactive under the title'
        # Exercise the same native move that a custom title bar can request.
        # The host must keep its existing child and restore the viewport rect.
        origin = host.backend.types.POINT(0, 0)
        assert host.backend.client_to_screen(host.host_handle, ctypes.byref(origin))
        assert host.backend.position(session.handle, None, 57, 48, 620, 420, 0x0014)
        QtTest.QTest.qWait(400)
        rect = host.backend.types.RECT()
        assert host.backend.rect(session.handle, ctypes.byref(rect))
        assert (rect.left, rect.top) == (origin.x, origin.y), 'Slicer frame moved out of the viewport'
        host_client = host.backend.types.RECT()
        assert host.backend.client_rect(host.host_handle, ctypes.byref(host_client))
        assert (rect.right - rect.left, rect.bottom - rect.top) == (host_client.right, host_client.bottom), (
            'The reopened small slicer did not fill the viewport'
        )
        assert host.set_drop_capture(True), 'Could not enable the transparent FluentCAD drop target'
        app.processEvents()
        assert host.backend.visible(session.handle), 'The slicer vanished while dragging'
        tool = host.drop_surface_handle()
        assert host.drop_surface.acceptDrops(), 'The tool is not registered for Qt drops'
        assert host.backend._owns_drop_surface(host.host_handle, session, tool), 'Drop overlay is not an owned tool'
        overlay_rect = win.RECT()
        assert host.backend.rect(tool, ctypes.byref(overlay_rect))
        assert tuple(getattr(overlay_rect, edge) for edge in ('left', 'top', 'right', 'bottom')) == (
            origin.x, origin.y, origin.x + host_client.right, origin.y + host_client.bottom
        ), 'Drop tool does not cover the slicer viewport'
        layer_info = user.GetLayeredWindowAttributes
        layer_info.restype = win.BOOL
        layer_info.argtypes = (win.HWND, ctypes.POINTER(win.COLORREF), ctypes.POINTER(win.BYTE), ctypes.POINTER(win.DWORD))
        alpha = win.BYTE()
        assert layer_info(tool, None, ctypes.byref(alpha), None) and alpha.value == 1, 'Drop tool opacity is not 1/255'
        # WindowFromPoint includes the top-level overlay, unlike a lookup
        # limited to the slicer host's child HWNDs.
        screen_hit = user.WindowFromPoint
        screen_hit.restype, screen_hit.argtypes = win.HWND, (win.POINT,)
        point = win.POINT(20, round(52 * scale))
        screen_point = win.POINT(origin.x + point.x, origin.y + point.y)
        assert screen_hit(screen_point) == tool, 'Drag overlay does not receive native hit tests'
        assert host.set_drop_capture(False), 'Could not restore the embedded viewport'
        assert not host.backend.visible(tool), 'Drag overlay still blocks the slicer'
        assert hit_child(host.host_handle, point, 0x7) == session.handle, 'Slicer clicks were not restored'
        # A separate compact tool must appear above the real foreign HWND
        # without touching its size, parenting or the surrounding input area.
        picker = TransferDropPanel(str, parent)
        picker.show_over(host)
        app.processEvents()
        assert picker.isVisible(), 'The centred drop picker did not appear'
        assert host.backend.hosted_by(host.host_handle, session), 'The picker detached the slicer'
        translated = picker.targets['color'].mapToGlobal(picker.targets['color'].rect().center())
        native_picker = win.RECT()
        assert host.backend.rect(int(picker.winId()), ctypes.byref(native_picker))
        logical_picker = picker.geometry()
        x = native_picker.left + round((translated.x() - logical_picker.x()) * scale)
        y = native_picker.top + round((translated.y() - logical_picker.y()) * scale)
        native_hit = screen_hit(win.POINT(x, y))
        assert native_hit and host.backend.ancestor(native_hit, 2) == int(picker.winId()), (
            'The centred picker is not above the embedded slicer'
        )
        assert (native_picker.right - native_picker.left) < host_client.right
        assert (native_picker.bottom - native_picker.top) < host_client.bottom
        ghost = ProjectDragCard(parent)
        ghost.begin(('Fixture.fcad',), QtGui.QImage(), QtGui.QIcon(),
                    translated - QtCore.QPoint(0, 35))
        app.processEvents()
        native_ghost = win.RECT()
        assert host.backend.rect(int(ghost.winId()), ctypes.byref(native_ghost))
        assert native_ghost.left < x < native_ghost.right and native_ghost.top < y < native_ghost.bottom
        # GW_HWNDPREV walks toward the front of the desktop Z order.
        hwnd, ghost_hwnd = int(picker.winId()), int(ghost.winId())
        for _ in range(256):
            hwnd = host.backend.window_link(hwnd, 3)
            if not hwnd or hwnd == ghost_hwnd:
                break
        assert hwnd == ghost_hwnd, 'The animated project card is behind the format picker'
        through_ghost = screen_hit(win.POINT(x, y))
        assert through_ghost and host.backend.ancestor(through_ghost, 2) == int(picker.winId()), (
            'The animated project card intercepts the format drop target'
        )
        ghost.stop()
        picker.hide()
        # Treat that already-running process as external to a new consumer.
        # Verify discovery by full executable path and reversible docking.
        assert host.release() and child.poll() is None
        found, _ = windows_slicer_matches(sys.executable)
        assert child.pid in found, 'The running slicer executable path was not recognized'
        external = WindowsSlicerProcesses()
        no_owned_processes = WindowsSlicerProcesses()
        assert external.record(sys.executable, child.pid)
        assert host.watch(child.pid, vendor='orca', process_alive=lambda: child.pid in external.live_pids(),
                          maximize_on_fallback=False)
        assert wait_until(lambda: host.session is not None and host.session.handle == hidden_hwnd)
        external_shutdown = SlicerShutdown(parent, str, host.release, host.backend.close_detached,
                                           processes=no_owned_processes)
        assert external_shutdown.may_close(), 'An external slicer was incorrectly treated as owned'
        external_shutdown.dispose()
        external.dispose()
        assert not host.backend.parent(hidden_hwnd) and child.poll() is None and not prompt_ready.exists()
        print('PASS: found an already-running slicer by executable path, docked it and detached without closing.')
        assert not shutdown.may_close(), 'FluentCAD did not wait for the owned fixture'
        assert host.session is None and not host.backend.parent(session.handle), 'The fixture did not detach'
        assert child.poll() is None, 'Detaching incorrectly stopped the fixture process'
        assert wait_until(prompt_ready.is_file), 'WM_CLOSE did not reach the detached fixture save prompt'
        assert parent.isVisible() and shutdown.waiting and child.poll() is None, 'Closed before answering save prompt'
        acknowledge.touch()
        assert wait_until(lambda: child.poll() is not None), 'Fixture did not exit after answering the save prompt'
        assert child.returncode == 0, 'Fixture did not exit cleanly'
        assert wait_until(lambda: not parent.isVisible()), 'FluentCAD did not finish closing'
        assert not registry.live_pids(), 'Graceful close did not clear the owned process'
        print('PASS: suppressed the non-topmost Orca-style splash, waited for it to finish, embedded, pinned, detected native drops, detached and gracefully closed the owned fixture.')
    finally:
        shutdown.dispose()
        host.release()
        if child.poll() is None:
            child.terminate()  # This is our disposable test process only.
        child.wait(timeout=10)
        exchange.cleanup()


if __name__ == '__main__':
    main()
