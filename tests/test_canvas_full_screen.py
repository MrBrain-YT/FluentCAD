"""Full-screen navigation must not lose maximized or normal window state."""
import os
from pathlib import Path
import sys
import unittest

from PySide6 import QtCore, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.canvas_full_screen import CanvasFullScreen


class CanvasFullScreenTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.window = QtWidgets.QMainWindow()
        self.addCleanup(self.window.close)
        self.window.show()
        self.presentation = CanvasFullScreen(self.window)

    def test_command_toggles_and_restores_normal_geometry(self):
        self.window.resize(620, 430)
        self.window.move(31, 42)
        before = QtCore.QRect(self.window.geometry())
        self.assertEqual(self.presentation.command.text(), 'Enter Full Screen')
        self.presentation.command.trigger()
        self.assertTrue(self.presentation.active())
        self.assertEqual(self.presentation.command.text(), 'Exit Full Screen')
        self.assertFalse(self.presentation.enter())
        self.assertTrue(self.presentation.exit())
        self.assertFalse(self.window.isMaximized())
        self.assertEqual(self.window.geometry(), before)
        self.assertFalse(self.presentation.exit())

    def test_maximized_window_returns_to_maximized(self):
        self.window.showMaximized()
        self.assertTrue(self.presentation.enter())
        self.assertTrue(self.presentation.active())
        self.assertTrue(self.presentation.exit())
        self.assertTrue(self.window.isMaximized())
        self.assertFalse(self.presentation.active())

    def test_display_menu_reads_the_current_native_state(self):
        menu = QtWidgets.QMenu(self.window)
        menu.addAction(self.presentation.command)
        menu.aboutToShow.connect(self.presentation.sync)
        self.window.showFullScreen()
        menu.aboutToShow.emit()
        self.assertEqual(self.presentation.command.text(), 'Exit Full Screen')
        self.window.showNormal()
        menu.aboutToShow.emit()
        self.assertEqual(self.presentation.command.text(), 'Enter Full Screen')


if __name__ == '__main__':
    unittest.main()
