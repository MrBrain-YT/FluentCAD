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
window.resize(700, 500)
window.show()
app.exec()
'''])
    try:
        assert host.watch(child.pid), 'Windows host not available'
        deadline = time.monotonic() + 10.
        while host.session is None and child.poll() is None and time.monotonic() < deadline:
            QtTest.QTest.qWait(50)
        session = host.session
        assert session is not None, 'The fixture was not embedded'
        assert host.backend.parent(session.handle) == host.host_handle, 'Wrong native parent'
        assert host.release(), 'The fixture did not detach'
        assert not host.backend.parent(session.handle), 'The fixture still has a native parent'
        assert child.poll() is None, 'Detaching incorrectly stopped the fixture process'
        print('PASS: embedded, detached, and preserved a real child process.')
    finally:
        host.release()
        if child.poll() is None:
            child.terminate()  # This is our disposable test process only.
        child.wait(timeout=10)


if __name__ == '__main__':
    main()
