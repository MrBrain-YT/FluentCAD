"""Qt splash stages and the native taskbar icon, without starting CAD."""
import os
from pathlib import Path
import sys
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtGui, QtWidgets
from UI.main.app_icon import MainWindow, application_icon
from UI.main.startup_screen import StartupScreen


class StartupScreenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.previous = cls.app.windowIcon()
        cls.app.setWindowIcon(application_icon())

    @classmethod
    def tearDownClass(cls):
        cls.app.setWindowIcon(cls.previous)

    def test_artwork_and_progress_in_each_interface_language(self):
        screen = self.app.primaryScreen()
        for language, word in [('Russian', 'Загрузка'), ('English', 'Loading')]:
            with self.subTest(language=language):
                splash = StartupScreen(screen, language)
                self.addCleanup(splash.close)
                self.assertEqual(splash.width(), splash.height() * 2)
                self.assertTrue(screen.availableGeometry().contains(splash.geometry()))
                self.assertFalse(splash.windowIcon().isNull())
                splash.stage(0)
                self.assertIn(word, splash.message())
                first = splash.grab().toImage()
                self.assertGreater(first.pixelColor(first.width() * 3 // 4, first.height() // 3).lightness(), 40)
                messages = {splash.message()}
                for stage in range(1, 4):
                    splash.stage(stage)
                    messages.add(splash.message())
                self.assertEqual(len(messages), 4)
                last = splash.grab().toImage()
                x, y = round(last.width() * .30), round(last.height() * .89)
                self.assertGreater(last.pixelColor(x, y).blue(), first.pixelColor(x, y).blue())

    def test_taskbar_recovers_both_icon_sizes_after_native_reset(self):
        if self.app.platformName() != 'windows':
            self.skipTest('Requires a Windows HWND')
        import ctypes
        from ctypes import wintypes
        from UI.main.app_icon import _TASKBAR_MESSAGES

        send = ctypes.WinDLL('user32').SendMessageW
        send.argtypes = wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
        send.restype = ctypes.c_ssize_t
        window = MainWindow()
        self.addCleanup(window.close)
        window.setAttribute(QtCore.Qt.WA_ShowWithoutActivating)
        window.setGeometry(-1200, -1300, 360, 240)
        window.show()
        self.app.processEvents()
        hwnd = int(window.winId())

        def icons():
            return [send(hwnd, 0x007F, slot, 0) for slot in (0, 1)]

        def check_artwork():
            for native in icons():
                self.assertTrue(native)
                frame = QtGui.QImage.fromHICON(native)
                expected = self.app.windowIcon().pixmap(frame.size(), 1.).toImage()
                self.assertEqual(frame.pixelColor(0, 0).alpha(), 0)
                x, y = frame.width() // 2, frame.height() // 2
                self.assertEqual(frame.pixelColor(x, y), expected.pixelColor(x, y))

        check_artwork()
        self.assertEqual(len(_TASKBAR_MESSAGES), 2)
        for signal in (None, *_TASKBAR_MESSAGES):
            for slot in (0, 1):
                send(hwnd, 0x0080, slot, 0)
            self.assertEqual(icons(), [0, 0])
            if signal:
                # Explorer can recreate the taskbar without resetting Qt's icon.
                window._refresh_icon.stop()
                send(hwnd, signal, 0, 0)
            self.app.processEvents()
            check_artwork()
        window.hide()
        window.destroy()
        window.show()
        self.app.processEvents()
        hwnd = int(window.winId())
        check_artwork()
