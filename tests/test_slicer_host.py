"""Portable tests of the native host's lifecycle plus Windows ABI smoke coverage."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtTest, QtWidgets
from UI.main.slicer_host import NativeSlicerHost, Win32WindowApi, _NativeWindow


class NativeSlicerHostTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.backend = Mock(spec=Win32WindowApi)
        self.backend.find_window.return_value = 456
        self.window = _NativeWindow(456, 123, 0x00C00000, (20, 40, 900, 600))
        self.backend.embed.return_value = self.window
        self.backend.detach.return_value = True
        self.backend.belongs_to.return_value = True
        self.owner = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(self.owner)
        self.host = NativeSlicerHost(self.owner, backend=self.backend)
        layout.addWidget(self.host)
        self.owner.show()
        self.addCleanup(self.owner.close)
        self.addCleanup(self.host.release)

    def poll_stable(self):
        for _ in range(3):
            self.host.poll()

    def test_waits_until_our_process_has_a_stable_window_then_detaches(self):
        monitor = QtTest.QSignalSpy(self.host.state_changed)
        self.assertTrue(self.host.watch(123))
        self.host.poll()
        self.host.poll()
        self.backend.embed.assert_not_called()
        self.host.poll()
        self.backend.embed.assert_called_once()
        parent, handle, pid = self.backend.embed.call_args.args
        self.assertEqual((handle, pid), (456, 123))
        self.assertTrue(parent)
        self.assertTrue(self.host.isVisible())
        self.backend.resize.assert_called_with(parent, self.window)
        self.assertEqual(monitor.at(1), ['embedded'])
        self.assertTrue(self.host.release())
        self.backend.detach.assert_called_once_with(parent, self.window)
        self.assertTrue(self.host.isHidden())
        self.assertFalse(self.host.active)

    def test_rejecting_parent_change_keeps_external_window_and_stops_polling(self):
        self.backend.embed.return_value = None
        monitor = QtTest.QSignalSpy(self.host.state_changed)
        self.host.watch(123)
        self.poll_stable()
        self.assertEqual(monitor.at(1), ['fallback'])
        self.assertFalse(self.host.active)
        self.assertTrue(self.host.isHidden())
        self.backend.detach.assert_not_called()

    def test_missing_window_times_out_without_touching_an_unrelated_instance(self):
        self.backend.find_window.return_value = 0
        monitor = QtTest.QSignalSpy(self.host.state_changed)
        with patch('UI.main.slicer_host.time.monotonic', side_effect=(5., 18.)):
            self.host.watch(123)
            self.host.poll()
        self.backend.find_window.assert_called_once_with(123)
        self.backend.embed.assert_not_called()
        self.assertEqual(monitor.at(1), ['fallback'])

    def test_closed_window_is_not_detached_after_its_handle_can_be_recycled(self):
        monitor = QtTest.QSignalSpy(self.host.state_changed)
        self.host.watch(123)
        self.poll_stable()
        self.backend.belongs_to.return_value = False
        self.host.poll()
        self.assertEqual(monitor.at(2), ['closed'])
        self.backend.detach.assert_not_called()

    @unittest.skipUnless(sys.platform == 'win32', 'Requires Windows user32')
    def test_win32_declarations_load_without_mutating_a_window(self):
        api = Win32WindowApi()
        self.assertFalse(api.belongs_to(0, 0))
        self.assertEqual(api.find_window(0), 0)


if __name__ == '__main__':
    unittest.main()
