"""Portable tests of the native host's lifecycle plus Windows ABI smoke coverage."""
import ctypes
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtTest, QtWidgets
from UI.main.slicer_host import NativeSlicerHost, Win32WindowApi, _NativeWindow, _local_step_args


class HostWithFakeId(NativeSlicerHost):
    def winId(self):
        # The backend is mocked. Only the Windows desktop smoke should
        # create native Win32 children and change real window ownership.
        return 42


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
        self.host = HostWithFakeId(self.owner, backend=self.backend)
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

    def test_drag_capture_temporarily_hides_foreign_window_and_restores_pinning(self):
        monitor = QtTest.QSignalSpy(self.host.state_changed)
        self.host.watch(123)
        self.poll_stable()
        registration = self.backend.watch_position.return_value
        handle = self.host.host_handle
        self.backend.resize.reset_mock()
        self.assertTrue(self.host.set_drop_capture(True))
        self.backend.set_drop_capture.assert_called_once_with(handle, self.window, True)
        self.assertTrue(self.host.drop_hint.isVisible())
        self.host.pin_window()
        self.backend.resize.assert_not_called()
        self.assertTrue(self.host.set_drop_capture(False))
        self.backend.set_drop_capture.assert_called_with(handle, self.window, False)
        self.backend.resize.assert_called_once_with(handle, self.window)
        self.assertTrue(self.host.drop_hint.isHidden())
        # A foreign location notification schedules an independent snap-back.
        self.backend.resize.reset_mock()
        callback = self.backend.watch_position.call_args.args[1]
        callback()
        self.assertTrue(self.host.pin_timer.isActive())
        self.host.pin_timer.stop()
        self.host.pin_timer.timeout.emit()
        self.backend.resize.assert_called_with(handle, self.window)
        self.assertEqual(monitor.at(1), ['embedded'])
        self.host.release()
        self.backend.stop_watching_position.assert_called_with(registration)

    def test_native_rect_is_only_corrected_when_out_of_position(self):
        class Rect(ctypes.Structure):
            _fields_ = [(name, ctypes.c_long) for name in ('left', 'top', 'right', 'bottom')]

        class Point(ctypes.Structure):
            _fields_ = [(name, ctypes.c_long) for name in ('x', 'y')]

        api = Win32WindowApi.__new__(Win32WindowApi)
        api.ctypes = ctypes
        api.types = SimpleNamespace(RECT=Rect, POINT=Point)
        api.hosted_by = Mock(return_value=True)
        api.position = Mock(return_value=1)
        screen = (12, 34, 712, 534)

        def assign(value, structure):
            def write(_handle, pointer):
                ctypes.cast(pointer, ctypes.POINTER(structure))[0] = structure(*value)
                return 1
            return write

        api.client_rect = assign((0, 0, 700, 500), Rect)
        api.client_to_screen = assign(screen[:2], Point)
        api.rect = assign(screen, Rect)
        self.assertTrue(api.resize(777, self.window))
        api.position.assert_not_called()
        api.rect = assign((40, 50, 900, 600), Rect)
        self.assertTrue(api.resize(777, self.window))
        api.position.assert_called_once_with(456, None, 0, 0, 700, 500, api._NO_ACTIVATE)
        api.hosted_by.return_value = False
        self.assertFalse(api.resize(777, self.window))
        self.assertEqual(api.position.call_count, 1)

    def test_known_local_step_is_sent_only_to_the_live_vendor_window(self):
        with tempfile.TemporaryDirectory() as folder:
            executable = Path(folder) / 'OrcaSlicer.exe'
            model = Path(folder) / 'Модель; two words.stp'
            executable.touch()
            model.touch()
            api = Win32WindowApi.__new__(Win32WindowApi)
            api.ctypes = ctypes
            api.types = SimpleNamespace(DWORD=ctypes.c_uint32)
            api.hosted_by = Mock(return_value=True)
            api.get_property = Mock(return_value=4)
            api.ping = Mock()
            api.window_class = Mock(side_effect=lambda hwnd, name, size: setattr(name, 'value', 'wxWindowNR') or 10)
            parent = 777
            exe, step = executable.resolve(), model.resolve()
            safe = _local_step_args(exe, (step,))
            self.assertIn('Модель; two words.stp', safe)
            self.assertIn('";"', safe)
            self.assertIsNone(_local_step_args(exe, (exe,)))
            self.assertIsNone(_local_step_args(exe, ()))
            self.assertFalse(api.send_models(parent, self.window, 'anycubic', exe, (step,)))
            api.ping.assert_not_called()

            class Data(ctypes.Structure):
                _fields_ = [('kind', ctypes.c_size_t), ('length', ctypes.c_uint32), ('data', ctypes.c_void_p)]

            def copydata(hwnd, msg, sender, payload, flags, timeout, result):
                self.assertEqual((hwnd, msg, sender, flags, timeout), (456, 0x004A, parent, 3, 500))
                message = Data.from_address(payload)
                self.assertEqual(message.kind, 1)
                self.assertEqual(ctypes.wstring_at(message.data), safe)
                self.assertEqual(message.length, ctypes.sizeof(ctypes.create_unicode_buffer(safe)))
                ctypes.cast(result, ctypes.POINTER(ctypes.c_size_t))[0] = 0
                return 1

            api.ping.side_effect = copydata
            self.assertTrue(api.send_models(parent, self.window, 'orca', exe, (step,)))
            api.ping.assert_called_once()
            api.ping.reset_mock()
            api.hosted_by.return_value = False
            self.assertFalse(api.send_models(parent, self.window, 'orca', exe, (step,)))
            api.ping.assert_not_called()

    @unittest.skipUnless(sys.platform == 'win32', 'Requires Windows user32')
    def test_win32_declarations_load_without_mutating_a_window(self):
        api = Win32WindowApi()
        self.assertFalse(api.belongs_to(0, 0))
        self.assertEqual(api.find_window(0), 0)


if __name__ == '__main__':
    unittest.main()
