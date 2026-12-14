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

from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from UI.main.slicer_host import NativeSlicerHost, Win32WindowApi, _NativeWindow, _local_model_args


class HostWithFakeId(NativeSlicerHost):
    def winId(self):
        # The backend is mocked. Only the Windows desktop smoke should
        # create native Win32 children and change real window ownership.
        return 42

    def caption_handle(self):
        return 43

    def drop_surface_handle(self):
        return 44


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
        self.backend.hosted_by.return_value = True
        self.owner = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(self.owner)
        self.host = HostWithFakeId(self.owner, backend=self.backend)
        layout.addWidget(self.host)
        self.owner.show()
        self.addCleanup(self.close_owner)
        self.addCleanup(self.host.release)

    def close_owner(self):
        self.owner.close()
        self.owner.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(self.owner, QtCore.QEvent.DeferredDelete)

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
        self.backend.maximize_separate.assert_called_once_with(456, 123)

    def test_bambu_retries_same_owned_window_while_its_ui_is_busy(self):
        monitor = QtTest.QSignalSpy(self.host.state_changed)

        def embed(parent, handle, pid):
            self.assertEqual((parent, handle, pid), (42, 456, 123))
            pending = self.backend.embed.call_count == 1
            self.backend.attach_pending = pending
            return None if pending else self.window

        self.backend.embed.side_effect = embed
        self.backend.caption_profile.return_value = None
        with patch('UI.main.slicer_host.time.monotonic', return_value=25.) as clock:
            self.host.watch(123, vendor='bambu')
            self.assertEqual(self.host.deadline, 70.)
            self.poll_stable()
            self.assertEqual(monitor.count(), 1)
            self.backend.maximize_separate.assert_not_called()
            self.host.poll()
            self.assertEqual(self.backend.embed.call_count, 1)
            clock.return_value = 25.8
            self.host.poll()
        self.assertEqual(self.backend.embed.call_count, 2)
        self.assertEqual(monitor.at(1), ['embedded'])
        self.assertTrue(self.host.active)

    def test_busy_window_falls_back_once_retry_budget_expires(self):
        monitor = QtTest.QSignalSpy(self.host.state_changed)
        self.backend.embed.return_value = None
        self.backend.attach_pending = True
        with patch('UI.main.slicer_host.time.monotonic', return_value=0.) as clock:
            self.host.watch(123, vendor='bambu')
            self.poll_stable()
            self.assertEqual(monitor.count(), 1)
            clock.return_value = 46.
            self.host.poll()
        self.assertEqual(monitor.at(1), ['fallback'])
        self.backend.maximize_separate.assert_called_once_with(456, 123)
        self.assertFalse(self.host.active)

    def test_native_embed_reports_only_busy_as_retryable_and_never_ignores_dpi(self):
        api = Win32WindowApi.__new__(Win32WindowApi)
        api.ctypes = ctypes
        api.belongs_to = lambda handle, pid: (handle, pid) == (456, 123)
        api.parent = lambda _: None
        api.ping = Mock(return_value=0)
        api.awareness = Mock(side_effect=(1, 2))
        api.same_awareness = lambda parent, child: parent == child
        api.set_parent = Mock()
        api.set_style = Mock()
        self.assertIsNone(api.embed(42, 456, 123))
        self.assertTrue(api.attach_pending)
        api.ping.return_value = 1
        self.assertIsNone(api.embed(42, 456, 123))
        self.assertFalse(api.attach_pending)
        api.set_parent.assert_not_called()
        api.set_style.assert_not_called()
        self.assertIsNone(api.embed(42, 456, 999))
        self.assertFalse(api.attach_pending)
        self.assertEqual(api.ping.call_count, 2)

    def test_missing_window_times_out_without_touching_an_unrelated_instance(self):
        self.backend.find_window.return_value = 0
        monitor = QtTest.QSignalSpy(self.host.state_changed)
        with patch('UI.main.slicer_host.time.monotonic', side_effect=(5., 26.)):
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

    def test_lost_native_parent_falls_back_instead_of_showing_an_empty_viewport(self):
        monitor = QtTest.QSignalSpy(self.host.state_changed)
        self.host.watch(123)
        self.poll_stable()
        self.backend.hosted_by.return_value = False
        self.host.poll()
        self.assertEqual(monitor.at(2), ['fallback'])
        self.backend.detach.assert_called_once_with(42, self.window)
        self.backend.maximize_separate.assert_called_once_with(456, 123)
        self.assertFalse(self.host.active)

    def test_drag_capture_preserves_foreign_window_and_receives_local_project(self):
        monitor = QtTest.QSignalSpy(self.host.state_changed)
        files = QtTest.QSignalSpy(self.host.paths_dropped)
        registration = object()
        self.backend.watch_position.return_value = registration
        self.host.watch(123)
        self.poll_stable()
        handle = self.host.host_handle
        self.assertTrue(self.host.set_drop_capture(True))
        self.backend.configure_drop_surface.assert_called_once_with(handle, self.window, 44)
        self.assertTrue(self.host.drop_surface.isVisible())
        self.assertTrue(self.host.drop_surface.isWindow())
        self.assertTrue(self.host.drop_surface.acceptDrops())
        self.backend.position_drop_surface.assert_called_with(handle, self.window, 44)
        self.assertIs(self.host.session, self.window)
        mime = QtCore.QMimeData()
        project = str(Path(tempfile.gettempdir()).resolve() / 'Drop model.fcad')
        mime.setUrls([QtCore.QUrl.fromLocalFile(project), QtCore.QUrl('https://example.invalid/ignore.fcad')])
        event = QtGui.QDropEvent(QtCore.QPointF(15, 15), QtCore.Qt.CopyAction, mime,
                                 QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
        self.host.drop_surface.dropEvent(event)
        self.assertTrue(event.isAccepted())
        self.assertEqual(Path(files.at(0)[0][0]), Path(project))
        self.assertTrue(self.host.set_drop_capture(False))
        self.assertTrue(self.host.drop_surface.isHidden())
        self.assertFalse(self.host.drop_surface.acceptDrops())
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

    def test_ole_capture_polls_without_moving_or_raising_native_surfaces(self):
        self.backend.caption_profile.return_value = (106, 30)
        self.host.watch(123, vendor='orca')
        self.poll_stable()
        self.assertTrue(self.host.set_drop_capture(True))
        self.backend.resize.reset_mock()
        self.backend.raise_host_child.reset_mock()
        self.backend.position_drop_surface.reset_mock()
        for _ in range(100):
            self.host.schedule_pin()
            self.host.poll()
        self.assertFalse(self.host.pin_timer.isActive())
        self.backend.resize.assert_not_called()
        self.backend.raise_host_child.assert_not_called()
        self.backend.position_drop_surface.assert_not_called()
        self.assertTrue(self.host.set_drop_capture(False))
        self.backend.resize.assert_called_once_with(self.host.host_handle, self.window)

    def test_unsupported_transparent_capture_never_hides_the_slicer(self):
        self.backend.configure_drop_surface.return_value = False
        self.host.watch(123)
        self.poll_stable()
        self.assertFalse(self.host.set_drop_capture(True))
        self.assertIs(self.host.session, self.window)
        self.assertTrue(self.host.isVisible())
        self.assertTrue(self.host.drop_surface.isHidden())

    def test_hiding_viewport_disarms_its_owned_drop_tool(self):
        self.host.watch(123)
        self.poll_stable()
        self.assertTrue(self.host.set_drop_capture(True))
        self.owner.hide()
        self.assertFalse(self.host.drop_capture)
        self.assertTrue(self.host.drop_surface.isHidden())
        self.assertFalse(self.host.drop_surface.acceptDrops())
        self.assertIs(self.host.session, self.window)

    def test_embedded_caption_cover_is_pinned_resized_and_removed_on_release(self):
        self.backend.caption_profile.return_value = (106, 30)
        monitor = QtTest.QSignalSpy(self.host.state_changed)
        self.assertTrue(self.host.watch(123, vendor='orca'))
        self.poll_stable()
        self.owner.resize(720, 440)
        self.host.pin_window()
        cover = self.host.caption_cover
        self.assertIsNotNone(cover)
        self.assertTrue(cover.isVisible())
        self.assertEqual(cover.geometry().getRect(), (self.host.width() - 106, 0, 106, 30))
        self.backend.raise_host_child.assert_called_with(self.host.host_handle, self.window, 43)
        self.assertEqual(monitor.at(1), ['embedded'])
        self.assertTrue(self.host.set_drop_capture(True))
        self.assertTrue(cover.isVisible())
        self.assertTrue(self.host.set_drop_capture(False))
        self.assertTrue(cover.isVisible())
        self.assertTrue(self.host.release())
        self.assertTrue(cover.isHidden())

    def test_chrome_cover_not_created_for_unrecognized_caption(self):
        self.backend.caption_profile.return_value = None
        self.assertTrue(self.host.watch(123, vendor='orca'))
        self.poll_stable()
        self.assertTrue(self.host.caption_cover.isHidden())

    def test_native_caption_is_created_before_foreign_window_is_attached(self):
        self.backend.caption_profile.return_value = (106, 30)
        with patch.object(self.host, 'caption_handle', wraps=self.host.caption_handle) as caption:
            def embed(parent, handle, pid):
                caption.assert_called_once()
                self.assertTrue(self.host.caption_cover.isHidden())
                self.assertTrue(self.host.isVisible())
                self.assertEqual((parent, handle, pid), (42, 456, 123))
                return self.window

            self.backend.embed.side_effect = embed
            self.assertTrue(self.host.watch(123, vendor='orca'))
            self.poll_stable()
            self.assertTrue(self.host.caption_cover.isVisible())

    def test_small_borderless_window_is_found_and_maximize_does_not_target_splash_or_neighbors(self):
        class Rect(ctypes.Structure):
            _fields_ = [(name, ctypes.c_long) for name in ('left', 'top', 'right', 'bottom')]

        api = Win32WindowApi.__new__(Win32WindowApi)
        api.ctypes = ctypes
        api.types = SimpleNamespace(RECT=Rect)
        api.enum_callback = lambda callback: callback
        api.enumerate = lambda callback, _: [callback(handle, 0) for handle in (100, 200, 300)]
        api.belongs_to = lambda handle, pid: pid == 123 and handle in (100, 200)
        api.visible = lambda _handle: True
        api.iconic = lambda _handle: False
        api.parent = lambda _handle: None
        api.style = lambda handle, index: (api._THICKFRAME | api._SYSTEM_BUTTONS) if handle == 200 and index == -16 else 0
        api.show_window = Mock(return_value=1)

        def rect(handle, pointer):
            area = ctypes.cast(pointer, ctypes.POINTER(Rect)).contents
            area.right, area.bottom = (350, 240) if handle == 200 else (550, 360)
            return True

        api.rect = rect
        self.assertEqual(api.find_window(123), 200)
        self.assertFalse(api.maximize_separate(300, 123))
        self.assertTrue(api.maximize_separate(200, 123))
        api.show_window.assert_called_once_with(200, 3)

    def test_startup_classifier_excludes_dialogs_and_other_processes(self):
        api = Win32WindowApi.__new__(Win32WindowApi)
        api.ctypes = ctypes
        api.belongs_to = lambda handle, pid: pid == 123 and handle in (1, 2, 3, 4)
        api.parent = lambda _: None
        styles = {
            1: (api._CAPTION | api._SYSTEM_MENU, 0, 'wxWindowNR'),
            2: (api._POPUP, 0x88, 'wxWindowNR'),
            3: (api._CAPTION | api._SYSTEM_MENU, 0, '#32770'),
            4: (api._POPUP, 0x89, 'wxWindowNR'),
        }
        api.style = lambda handle, position: styles[handle][int(position == -20)]

        def name(handle, value, capacity):
            value.value = styles[handle][2]
            return len(value.value)

        api.window_class = name
        self.assertEqual(api.startup_kind(1, 123), 'main')
        self.assertEqual(api.startup_kind(2, 123), 'splash')
        self.assertIsNone(api.startup_kind(3, 123))
        self.assertIsNone(api.startup_kind(4, 123))
        self.assertIsNone(api.startup_kind(2, 456))

    def test_orca_253_non_topmost_frame_is_an_untitled_tool_of_the_hidden_wx_owner(self):
        api = Win32WindowApi.__new__(Win32WindowApi)
        api.ctypes = ctypes
        api.belongs_to = lambda handle, pid: pid == 123 and handle in (1, 2, 3, 4)
        api.parent = lambda _: 4
        api.window_link = lambda _, kind: 4 if kind == 4 else None
        api.style = lambda _, index: api._POPUP if index == -16 else 0x80  # no TOPMOST
        api.visible = lambda handle: handle != 4

        def name(handle, value, capacity):
            value.value = 'wxTLWHiddenParent' if handle == 4 else 'wxWindowNR'
            return len(value.value)

        def title(handle, value, capacity):
            value.value = 'Printer settings' if handle == 2 else ''
            return len(value.value)

        api.window_class = name
        api.window_text = title
        self.assertEqual(api.startup_kind(1, 123, vendor='orca'), 'splash')
        self.assertIsNone(api.startup_kind(2, 123, vendor='orca'))
        self.assertIsNone(api.startup_kind(1, 999, vendor='orca'))
        api.window_link = lambda *_: 3  # ordinary owner rather than wx's hidden shell
        self.assertIsNone(api.startup_kind(1, 123, vendor='orca'))

    def test_vendor_selection_waits_for_the_real_main_frame_instead_of_larger_auxiliary(self):
        class Rect(ctypes.Structure):
            _fields_ = [(name, ctypes.c_long) for name in ('left', 'top', 'right', 'bottom')]

        api = Win32WindowApi.__new__(Win32WindowApi)
        api.ctypes = ctypes
        api.types = SimpleNamespace(RECT=Rect)
        api.enum_callback = lambda callback: callback
        api.enumerate = lambda callback, _: [callback(handle, 0) for handle in (1, 2)]
        api.belongs_to = lambda _, pid: pid == 123
        api.parent = lambda _: None
        api.window_class = lambda *_: 0  # auxiliary is not a Bambu wx main frame
        api.style = lambda _, kind: api._THICKFRAME | api._SYSTEM_BUTTONS if kind == -16 else 0
        api.visible = lambda handle: handle == 1
        api.iconic = lambda _: False
        ready = set()
        api.get_property = lambda handle, _: handle in ready

        def rect(handle, pointer):
            area = ctypes.cast(pointer, ctypes.POINTER(Rect)).contents
            area.right, area.bottom = (900, 600) if handle == 1 else (370, 250)
            return True

        api.rect = rect
        self.assertEqual(api.find_window(123, vendor='orca'), 0)
        self.assertEqual(api.find_window(123, vendor='bambu'), 0)
        ready.add(2)
        self.assertEqual(api.find_window(123, vendor='orca'), 2)
        self.assertEqual(api.find_window(123, vendor='bambu'), 2)
        self.assertEqual(api.find_window(888, vendor='orca'), 0)

    def test_bambu_title_fallback_still_excludes_dialogs_tools_and_other_processes(self):
        class Rect(ctypes.Structure):
            _fields_ = [(name, ctypes.c_long) for name in ('left', 'top', 'right', 'bottom')]

        api = Win32WindowApi.__new__(Win32WindowApi)
        api.ctypes = ctypes
        api.types = SimpleNamespace(RECT=Rect)
        api.enum_callback = lambda callback: callback
        handles = [1, 2, 3, 4, 5, 6, 7, 8]
        api.enumerate = lambda callback, _: [callback(handle, 0) for handle in handles]
        api.belongs_to = lambda handle, pid: pid == 123 and handle != 2
        api.parent = lambda handle: 10 if handle == 4 else None
        api.visible = lambda _: True
        api.iconic = lambda _: False
        api.get_property = lambda handle, _: handle == 8
        api.style = lambda handle, index: (
            (api._THICKFRAME | api._SYSTEM_BUTTONS | (0x08000000 if handle == 6 else 0))
            if index == -16 else (0x80 if handle == 5 else 0)
        )

        def kind(handle, value, capacity):
            value.value = '#32770' if handle == 3 else 'wxWindowNR'
            return len(value.value)

        def title(handle, value, capacity):
            value.value = 'BambuStudio preferences' if handle == 7 else 'Project - BambuStudio'
            return len(value.value)

        def rect(handle, pointer):
            area = ctypes.cast(pointer, ctypes.POINTER(Rect)).contents
            area.right, area.bottom = (420, 300) if handle == 8 else (700, 500)
            return True

        api.window_class, api.window_text, api.rect = kind, title, rect
        self.assertEqual(api.find_window(123, vendor='bambu'), 8)
        handles.remove(8)
        self.assertEqual(api.find_window(123, vendor='bambu'), 1)
        self.assertEqual(api.find_window(123, vendor='orca'), 0)
        handles.remove(1)
        self.assertEqual(api.find_window(123, vendor='bambu'), 0)

    def test_anycubic_legacy_main_requires_full_app_suffix_and_minimize_maximize(self):
        api = Win32WindowApi.__new__(Win32WindowApi)
        api.ctypes = ctypes
        api.get_property = lambda *_: 0
        captions = {1: 'Настройки принтера', 2: 'Model – Anycubic Slicer Next 2.0.0.7',
                    3: 'Preferences for Anycubic Slicer Next', 4: 'AnycubicSlicerNext'}

        def title(hwnd, value, capacity):
            value.value = captions[hwnd]
            return len(value.value)

        api.window_text = title
        api.style = lambda handle, _: api._SYSTEM_BUTTONS if handle != 4 else api._CAPTION
        self.assertFalse(api._vendor_main_frame(1, 'anycubic'))
        self.assertTrue(api._vendor_main_frame(2, 'anycubic'))
        self.assertFalse(api._vendor_main_frame(3, 'anycubic'))
        self.assertFalse(api._vendor_main_frame(4, 'anycubic'))

    def test_splash_is_hidden_until_destroyed_then_main_is_docked(self):
        windows = {456: 'main', 800: 'splash', 900: None}
        self.backend.caption_profile.return_value = None
        visible = {456, 800, 900}
        self.backend.process_windows.side_effect = lambda _: tuple(windows)
        self.backend.startup_kind.side_effect = lambda window, _, **_options: windows.get(window)
        self.backend.visible = Mock(side_effect=visible.__contains__)
        self.backend.show_window = Mock(side_effect=lambda window, _: visible.discard(window) or True)
        self.assertTrue(self.host.watch(123, vendor='orca', shield_startup=True))
        self.assertEqual(visible, {900})
        self.assertTrue(self.host.startup_windows.splash_active())
        self.poll_stable()
        self.backend.embed.assert_not_called()
        # A vendor explicitly shows the splash again after initial startup.
        visible.add(800)
        listener = self.backend.watch_startup_windows.call_args.args[1]
        listener(800)
        self.assertEqual(visible, {900})
        windows.pop(800)
        self.host.poll()
        self.backend.embed.assert_called_once()
        self.assertIsNone(self.host.startup_windows)
        self.assertIs(self.host.session, self.window)

    def test_accepts_hidden_or_minimized_main_frame_but_not_visible_splash(self):
        class Rect(ctypes.Structure):
            _fields_ = [(name, ctypes.c_long) for name in ('left', 'top', 'right', 'bottom')]

        api = Win32WindowApi.__new__(Win32WindowApi)
        api.ctypes = ctypes
        api.types = SimpleNamespace(RECT=Rect)
        api.enum_callback = lambda callback: callback
        handles = [800, 801]
        api.enumerate = lambda callback, _: [callback(handle, 0) for handle in handles]
        api.belongs_to = lambda _, pid: pid == 123
        api.visible = lambda handle: handle == 800
        api.iconic = lambda handle: handle == 802
        api.parent = lambda _: None
        api.style = lambda handle, kind: api._CAPTION | api._SYSTEM_MENU if kind == -16 and handle != 800 else 0

        def rect(handle, pointer):
            area = ctypes.cast(pointer, ctypes.POINTER(Rect)).contents
            area.right, area.bottom = {800: (700, 500), 801: (370, 250), 802: (160, 30)}[handle]
            return True

        api.rect = rect
        self.assertEqual(api.find_window(123), 801)
        handles[:] = [800, 802]
        self.assertEqual(api.find_window(123), 802)
        self.assertEqual(api.find_window(456), 0)

    def test_reveal_only_restores_a_hidden_child_in_the_visible_owning_host(self):
        api = Win32WindowApi.__new__(Win32WindowApi)
        api.hosted_by = Mock(return_value=True)
        api.visible = Mock(side_effect=lambda handle: handle == 42)
        api.iconic = Mock(return_value=False)
        api.show_window = Mock()
        api.reveal_embedded(42, self.window)
        api.show_window.assert_called_once_with(456, 4)
        api.show_window.reset_mock()
        api.visible.return_value = False
        api.visible.side_effect = None
        api.reveal_embedded(42, self.window)
        api.show_window.assert_not_called()
        api.hosted_by.return_value = False
        api.visible.return_value = True
        api.reveal_embedded(42, self.window)
        api.show_window.assert_not_called()

    def test_startup_helper_requests_hidden_show_without_using_a_shell(self):
        from UI.model import slicer_processes
        fake = SimpleNamespace(STARTUPINFO=lambda: SimpleNamespace(dwFlags=0),
                               STARTF_USESHOWWINDOW=1, SW_HIDE=0, DEVNULL=-3,
                               DETACHED_PROCESS=8, CREATE_NEW_PROCESS_GROUP=512, Popen=Mock())
        exe = Path(tempfile.gettempdir()) / 'vendor slicer.exe'
        with patch.object(slicer_processes, 'subprocess', fake):
            self.assertIs(slicer_processes.launch_hidden_windows(exe, ('Model A.stp',)), fake.Popen.return_value)
        args, kwargs = fake.Popen.call_args
        self.assertEqual(args, ([str(exe), 'Model A.stp'],))
        self.assertEqual(kwargs['startupinfo'].dwFlags, 1)
        self.assertEqual(kwargs['startupinfo'].wShowWindow, 0)
        self.assertEqual(kwargs['creationflags'], 520)
        self.assertNotIn('shell', kwargs)

    def test_owned_process_exit_stops_waiting_without_attaching_a_window(self):
        monitor = QtTest.QSignalSpy(self.host.state_changed)
        self.host.watch(123, process_alive=lambda: False)
        self.host.poll()
        self.assertEqual(monitor.at(1), ['closed'])
        self.assertFalse(self.host.active)
        self.backend.find_window.assert_not_called()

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
            safe = _local_model_args(exe, (step,))
            self.assertIn('Модель; two words.stp', safe)
            self.assertIn('";"', safe)
            self.assertIsNone(_local_model_args(exe, (exe,)))
            self.assertIsNone(_local_model_args(exe, ()))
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
