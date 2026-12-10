"""Smoke-test hosting and releasing a second process's window on a Windows desktop."""
import ctypes
from ctypes import wintypes as win
import os
from pathlib import Path
import subprocess
import sys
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
    from PySide6 import QtTest, QtWidgets
    from UI.main.slicer_host import NativeSlicerHost

    app = QtWidgets.QApplication([])
    parent = QtWidgets.QWidget()
    parent.resize(900, 600)
    host = NativeSlicerHost(parent)
    QtWidgets.QVBoxLayout(parent).addWidget(host)
    parent.show()
    app.processEvents()
    child = subprocess.Popen([sys.executable, '-c', '''
from PySide6 import QtWidgets
app = QtWidgets.QApplication([])
window = QtWidgets.QWidget()
window.setWindowTitle("Detached slicer test fixture")
window.resize(365, 250)
window.show()
app.exec()
'''])
    try:
        # This Qt fixture is not a vendor slicer. Reuse the known custom
        # caption geometry to verify the real Win32 input hit target.
        host.backend.caption_profile = lambda *_: (106, 30)
        assert host.watch(child.pid, vendor='orca'), 'Windows host not available'
        deadline = time.monotonic() + 10.
        while host.session is None and child.poll() is None and time.monotonic() < deadline:
            QtTest.QTest.qWait(50)
        session = host.session
        assert session is not None, 'The fixture was not embedded'
        assert host.backend.parent(session.handle) == host.host_handle, 'Wrong native parent'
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
        assert host.backend.visible(session.handle), 'The slicer vanished while dragging'
        point = win.POINT(20, round(52 * scale))
        assert hit_child(host.host_handle, point, 0x7) == host.drop_surface_handle(), 'Drag target is below the slicer'
        assert host.set_drop_capture(False), 'Could not restore the embedded viewport'
        assert hit_child(host.host_handle, point, 0x7) == session.handle, 'Slicer clicks were not restored'
        assert host.release(), 'The fixture did not detach'
        assert not host.backend.parent(session.handle), 'The fixture still has a native parent'
        assert child.poll() is None, 'Detaching incorrectly stopped the fixture process'
        print('PASS: embedded, hid window controls, pinned, detached, and preserved a real child process.')
    finally:
        host.release()
        if child.poll() is None:
            child.terminate()  # This is our disposable test process only.
        child.wait(timeout=10)


if __name__ == '__main__':
    main()
