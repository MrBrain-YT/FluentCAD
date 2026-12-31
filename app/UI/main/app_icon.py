"""Render FluentCAD's vector mark for its native windows and release builds."""
from pathlib import Path
import sys

from PySide6 import QtCore, QtGui, QtSvg, QtWidgets


ICON_FILE = Path(__file__).resolve().parents[1] / 'images' / 'fluentcad.svg'
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)


def render_app_icon(size):
    renderer = QtSvg.QSvgRenderer(str(ICON_FILE))
    if not renderer.isValid():
        raise RuntimeError(f'Cannot load the FluentCAD icon: {ICON_FILE}')
    image = QtGui.QImage(size, size, QtGui.QImage.Format.Format_RGBA8888)
    image.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(image)
    try:
        renderer.render(painter)
    finally:
        painter.end()
    return image


def application_icon():
    icon = QtGui.QIcon()
    for size in ICON_SIZES:
        icon.addPixmap(QtGui.QPixmap.fromImage(render_app_icon(size)))
    return icon


if sys.platform == 'win32':
    import ctypes
    from ctypes import wintypes

    _register = ctypes.windll.user32.RegisterWindowMessageW
    _register.argtypes = (wintypes.LPCWSTR,)
    _register.restype = wintypes.UINT
    _TASKBAR_MESSAGES = {_register('TaskbarCreated'), _register('TaskbarButtonCreated')} - {0}
    _WM_SETICON = 0x0080


class MainWindow(QtWidgets.QMainWindow):
    """Keep the Windows taskbar and title bar in sync with Qt's application icon."""

    def __init__(self):
        super().__init__()
        self._refresh_icon = QtCore.QTimer(self)
        self._refresh_icon.setSingleShot(True)
        self._refresh_icon.timeout.connect(self._sync_icon)
        self.setWindowIcon(QtGui.QGuiApplication.windowIcon())

    def _sync_icon(self):
        # A native handle can be replaced while the QWidget and its QIcon
        # survive. Let Qt own both HICONs, including replacing and freeing them.
        handle = self.windowHandle()
        if handle is not None and self.isVisible():
            handle.setIcon(self.windowIcon())

    def showEvent(self, event):
        super().showEvent(event)
        if sys.platform == 'win32':
            self._sync_icon()

    if sys.platform == 'win32':
        def nativeEvent(self, event_type, message):
            msg = wintypes.MSG.from_address(int(message))
            if (msg.message in _TASKBAR_MESSAGES
                    or (msg.message == _WM_SETICON and not msg.lParam)):
                # Defer until Windows has finished processing the reset. Never
                # send another WM_SETICON from inside the original one.
                self._refresh_icon.start(0)
            return super().nativeEvent(event_type, message)
