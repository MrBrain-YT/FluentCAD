"""Automatic slicer lifecycle, drag and drop, preferences and STEP handoff."""
from functools import partial
import os
from pathlib import Path
import sys
import tempfile
from threading import Event
from time import monotonic
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import build123d as cad

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from UI.main.content import LayoutManager
from UI.main.preferences import PreferencesDialog, preference_values
from UI.main.project_data_panel import ProjectFileList
from UI.model.ActionManager import ActionManager
from UI.model.slicer_handoff import export_slicer_transfer, project_paths
from UI.model.snapshot import save_snapshot


class PrintingWorkspaceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name).resolve()
        self.exe = self.make_exe('orca-slicer')
        self.bambu = self.make_exe('bambu-studio')
        self.installed = {}
        self.system = {}
        self.enterContext(patch('UI.main.printing_workspace.scan_slicers', side_effect=lambda: dict(self.system)))
        self.enterContext(patch('UI.main.slicer_preferences.scan_slicers', side_effect=lambda: dict(self.system)))
        self.enterContext(patch('UI.main.printing_workspace.catalog.installation_root', return_value=self.directory))
        self.enterContext(patch('UI.main.slicer_preferences.catalog.installed_slicers',
                                side_effect=lambda root, key, **kwargs: self.installed.get(key, ())))
        self.enterContext(patch('UI.main.printing_workspace.export_slicer_transfer',
                                new=partial(export_slicer_transfer, export_root=self.directory / 'exports')))
        self.launch = self.enterContext(patch.object(QtCore.QProcess, 'startDetached', return_value=(True, 0)))
        self.existing = self.enterContext(patch('UI.main.printing_workspace.windows_slicer_matches',
                                                return_value=((), False)))
        self.hidden_launch = self.enterContext(patch('UI.main.printing_workspace.launch_hidden_windows',
            side_effect=lambda exe, models: SimpleNamespace(
                pid=self.launch(exe, [str(p) for p in models], str(Path(exe).parent))[1], poll=lambda: None)))

        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(self.close_window, owner.window)
        owner.central_widget = QtWidgets.QWidget()
        owner.window.setCentralWidget(owner.central_widget)
        owner.main_layout = owner.get_main_layout()
        owner.tool_tabs_widgets, owner.command_actions, owner.global_actions = {}, {}, []
        owner.shortcut_registry = {}
        owner.action_manager = ActionManager(None)
        owner.settings = QtCore.QSettings(str(self.directory / 'settings.ini'), QtCore.QSettings.IniFormat)
        owner.settings.setValue('printing/transfer_mode', 'step')
        owner.preferences = preference_values(owner.settings)
        owner.documents = SimpleNamespace(current=SimpleNamespace(title='An open model'), refresh=Mock())
        owner.add_timeline = Mock()
        owner.add_workspace()
        owner.timeline_strip = QtWidgets.QFrame()
        owner.modeling_layout.addWidget(owner.timeline_strip)
        owner.window.resize(1000, 620)
        owner.window.show()
        self.app.processEvents()
        self.owner = owner

    def test_detached_slicer_does_not_inherit_the_canvas_software_driver(self):
        from UI.graphics_driver import GraphicsDriverSession, SOFTWARE_DRIVER
        self.owner.window.fluentcad_graphics_driver = GraphicsDriverSession(
            'linux', {}, active_driver=SOFTWARE_DRIVER)
        workspace = self.enter()
        child = Mock()
        child.startDetached.return_value = (True, 123)
        inherited = {'LIBGL_ALWAYS_SOFTWARE': '1', '__GLX_VENDOR_LIBRARY_NAME': 'mesa',
                     'FCAD_TEST_KEEP_CHILD_ENV': 'keep-me'}
        with patch.dict(os.environ, inherited), patch('UI.main.printing_workspace.QtCore.QProcess', return_value=child):
            result = workspace.start_detached_slicer(str(self.exe), [self.directory / 'part.step'])
            self.assertEqual(os.environ['LIBGL_ALWAYS_SOFTWARE'], '1')
        self.assertEqual(result, (True, 123))
        child.setProgram.assert_called_once_with(str(self.exe))
        child.setArguments.assert_called_once_with([str(self.directory / 'part.step')])
        child.setWorkingDirectory.assert_called_once_with(str(self.directory))
        env = child.setProcessEnvironment.call_args.args[0]
        self.assertFalse(env.contains('LIBGL_ALWAYS_SOFTWARE'))
        self.assertFalse(env.contains('__GLX_VENDOR_LIBRARY_NAME'))
        self.assertEqual(env.value('FCAD_TEST_KEEP_CHILD_ENV'), 'keep-me')

    def close_window(self, window):
        window.close()
        window.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(window, QtCore.QEvent.DeferredDelete)

    def make_exe(self, name):
        path = self.directory / (name + '.exe' if sys.platform == 'win32' else name)
        path.touch()
        path.chmod(0o755)
        return path.resolve()

    def wait(self, ready, *, timeout=2.4, diagnostic=None):
        deadline = monotonic() + timeout
        while True:
            self.app.processEvents()
            if ready():
                return
            if monotonic() >= deadline:
                break
            QtTest.QTest.qWait(20)
        self.fail(diagnostic() if diagnostic else 'Background printing operation did not complete')

    def enter(self):
        owner = self.owner
        owner.refresh_workspace_menu()
        action = next(a for a in owner.workspace_switcher.menu().actions() if a.text() == '3D Printing')
        action.trigger()
        self.app.processEvents()
        printing = owner.printing_workspace
        self.wait(lambda: printing.scan.pending is None)
        return printing

    def snapshot(self):
        path = self.directory / 'Separate test model.fcad'
        save_snapshot(path, cad.Box(2, 3, 5), [], [])
        return path

    def test_enter_auto_launches_switcher_is_left_of_slicer_and_design_stays_untouched(self):
        self.installed['orca'] = [('v2.3', self.exe)]
        owner = self.owner
        live = cad.Box(2, 2, 2)
        owner.action_manager.current_part = live
        printing = self.enter()
        self.assertTrue(printing.isVisible())
        self.assertTrue(printing.toolbar.isVisible())
        self.assertTrue(owner.render_container.isHidden())
        self.assertLess(owner.workspace_switcher.x(), printing.toolbar.x())
        self.assertTrue(owner.timeline_strip.isHidden())
        self.launch.assert_called_once_with(str(self.exe), [], str(self.exe.parent))
        owner.refresh_workspace_menu()
        next(a for a in owner.workspace_switcher.menu().actions() if a.text() == 'Design').trigger()
        self.assertTrue(printing.isHidden())
        self.assertTrue(printing.toolbar.isHidden())
        self.assertFalse(owner.render_container.isHidden())
        self.assertIs(owner.action_manager.current_part, live)
        self.enter()
        self.launch.assert_called_once()

    def test_toolbar_accepts_files_without_a_visible_drop_label(self):
        printing = self.enter()
        self.assertEqual(printing.toolbar.findChildren(QtWidgets.QLabel), [])
        margin = self.owner.workspace_ribbon_row.contentsMargins()
        self.assertGreater(margin.top(), 0)
        self.assertGreater(margin.left(), 6)
        project = self.snapshot()
        mime = QtCore.QMimeData()
        mime.setUrls([QtCore.QUrl.fromLocalFile(str(project))])
        event = QtGui.QDropEvent(QtCore.QPointF(5, 6), QtCore.Qt.CopyAction, mime,
                                 QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
        self.assertTrue(printing.eventFilter(printing.toolbar, event))
        self.assertEqual(printing.pending_paths, (project.resolve(),))
        self.owner.leave_printing_workspace()
        self.assertEqual(self.owner.workspace_ribbon_row.contentsMargins().top(), 0)

    def test_sliser_tab_has_three_accessible_icons_and_selects_vendor_in_one_click(self):
        self.installed['orca'] = [('v2.3', self.exe)]
        self.installed['bambu'] = [('v2.9', self.bambu)]
        printing = self.enter()
        self.assertEqual(printing.toolbar.tabText(0), 'SLISER')
        buttons = printing.slicer_buttons
        self.assertEqual([button.accessibleName() for button in buttons.values()],
                         ['OrcaSlicer', 'Bambu Studio', 'Anycubic Slicer Next'])
        self.assertTrue(all(not button.icon().isNull() for button in buttons.values()))
        self.assertTrue(buttons['orca'].isChecked())
        buttons['bambu'].click()
        self.assertEqual(self.owner.settings.value('printing/slicer'), 'bambu')
        self.assertTrue(buttons['bambu'].isChecked())
        self.assertFalse(buttons['orca'].isChecked())
        self.launch.assert_called_with(str(self.bambu), [], str(self.bambu.parent))

    def test_drop_from_sidebar_queues_then_automatically_sends_step(self):
        path = self.snapshot()
        original = path.read_bytes()
        active = cad.Box(2, 2, 2)
        self.owner.action_manager.current_part = active
        printing = self.enter()
        self.assertTrue(printing.configure.isVisible())
        listing = self.owner.data_panel.projects
        item = QtWidgets.QListWidgetItem(path.stem, listing)
        item.setData(QtCore.Qt.UserRole, str(path))
        listing.setCurrentItem(item)

        def drop(*_):
            self.assertTrue(printing._dragging)
            mime = drag.return_value.setMimeData.call_args.args[0]
            self.assertEqual(Path(mime.urls()[0].toLocalFile()).resolve(), path.resolve())
            event = QtGui.QDropEvent(QtCore.QPointF(30, 30), QtCore.Qt.CopyAction, mime,
                                     QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
            printing.dropEvent(event)
            self.assertTrue(event.isAccepted())

        with patch('UI.main.project_data_panel.QtGui.QDrag') as drag:
            drag.return_value.exec.side_effect = drop
            listing.startDrag(QtCore.Qt.CopyAction)
            self.assertFalse(printing._dragging)
        self.assertEqual(printing.pending_paths, (path.resolve(),))
        self.launch.assert_not_called()
        self.installed['orca'] = [('v2.3', self.exe)]
        printing.refresh_environment()
        self.wait(lambda: bool(printing.last_exports))
        step, = printing.last_exports
        self.launch.assert_called_once_with(str(self.exe), [str(step)], str(self.exe.parent))
        self.assertEqual(step.suffix, '.stp')
        self.assertAlmostEqual(cad.import_step(step).volume, 30.)
        self.assertEqual(path.read_bytes(), original)
        self.assertIs(self.owner.action_manager.current_part, active)
        printing.copy_export_paths()
        self.assertEqual(self.app.clipboard().text(), str(step))
        printing.resend_exports()
        self.assertEqual(self.launch.call_count, 2)

    def test_active_host_gets_the_step_without_starting_a_second_instance(self):
        self.installed['orca'] = [('v2.3', self.exe)]
        printing = self.enter()
        host = printing.host_for(str(self.exe))
        self.owner.action_manager.current_part = cad.Box(1, 2, 3)
        with patch.object(host, 'send_models', return_value=True) as deliver:
            self.owner.timeline_preview = object()
            printing.send_current()
            deliver.assert_not_called()
            self.owner.timeline_preview = None
            printing.send_current()
        step, = printing.last_exports
        deliver.assert_called_once_with('orca', str(self.exe), (step,))
        self.launch.assert_called_once()
        self.assertAlmostEqual(cad.import_step(step).volume, 6.)

    def test_windows_start_hides_the_new_slicer_and_spins_until_failure_or_docking(self):
        printing = self.enter()
        host = printing.host_for(str(self.exe))
        host.backend = Mock()
        host.backend.process_windows.return_value = ()
        printing.detected = {'orca': (self.exe,)}
        child = Mock(pid=321)
        child.poll.return_value = None
        self.hidden_launch.side_effect = None
        self.hidden_launch.return_value = child
        with patch('UI.main.printing_workspace.sys', SimpleNamespace(platform='win32')), \
                patch.object(printing.shutdown, 'record'), patch.object(host, 'watch', wraps=host.watch) as watch:
            printing.ensure_running()
        self.hidden_launch.assert_called_once_with(str(self.exe), ())
        self.launch.assert_not_called()
        self.assertTrue(watch.call_args.kwargs['process_alive']())
        self.assertTrue(printing.loading_ring.isVisible())
        self.assertTrue(printing.loading_ring.timer.isActive())
        child.poll.return_value = 1
        host.poll()
        self.assertFalse(printing.loading_ring.isVisible())
        self.assertFalse(printing.loading_ring.timer.isActive())
        self.assertTrue(printing.restart.isEnabled())

    def test_windows_reuses_verified_external_frame_without_launching_or_owning_it(self):
        printing = self.enter()
        exe = str(self.bambu)
        host = printing.host_for(exe)
        host.backend = Mock()
        self.existing.return_value = ((321,), False)
        tracker = Mock()
        tracker.record.return_value = True
        tracker.live_pids.return_value = {321}
        model = self.directory / 'part.step'
        with patch('UI.main.printing_workspace.sys', SimpleNamespace(platform='win32')), \
                patch('UI.main.printing_workspace.WindowsSlicerProcesses', return_value=tracker), \
                patch.object(printing.shutdown, 'record') as owned, \
                patch.object(host, 'watch', wraps=host.watch) as watch:
            self.assertTrue(printing.launch(exe, 'bambu', (model,)))
            self.assertTrue(printing.launch(exe, 'bambu'))
            self.assertTrue(watch.call_args.kwargs['process_alive']())
            self.assertFalse(watch.call_args.kwargs['maximize_on_fallback'])
            self.assertIsNone(host.startup_windows)
            self.assertEqual(host.process_id, 321)
            self.assertEqual(printing._waiting_models[exe], ('bambu', (model,)))
            host.session = Mock()
            with patch.object(host, 'send_models', return_value=True) as deliver:
                printing.native_state_changed(exe, 'embedded')
                deliver.assert_called_once_with('bambu', exe, (model,))
            host.backend.detach.return_value = True
            self.assertTrue(printing.release_slicers())
            host.backend.detach.assert_called_once()
            tracker.dispose.assert_called_once()
            owned.assert_not_called()
        tracker.record.assert_called_once_with(exe, 321)
        self.hidden_launch.assert_not_called()
        self.launch.assert_not_called()
        self.assertNotIn(exe, printing._processes)
        self.assertNotIn(exe, printing._adopted)

    def test_windows_multiple_or_unverified_matches_never_launch_a_duplicate(self):
        printing = self.enter()
        exe = str(self.bambu)
        host = printing.host_for(exe)
        host.backend = Mock()
        with patch('UI.main.printing_workspace.sys', SimpleNamespace(platform='win32')), \
                patch('UI.main.printing_workspace.WindowsSlicerProcesses') as trackers:
            for matches in (((21, 22), False), ((), True), ((21,), True)):
                self.existing.return_value = matches
                self.assertFalse(printing.launch(exe, 'bambu'))
            trackers.assert_not_called()
        self.assertFalse(host.active)
        self.hidden_launch.assert_not_called()
        self.launch.assert_not_called()

    def test_windows_reenter_rechecks_a_previously_detached_slicer_and_never_relaunches_to_send(self):
        printing = self.enter()
        exe = str(self.bambu)
        host = printing.host_for(exe)
        host.backend = Mock()
        printing._launched.add(exe)
        self.existing.return_value = ((321,), False)
        tracker = Mock()
        tracker.record.return_value = True
        tracker.live_pids.return_value = {321}
        with patch('UI.main.printing_workspace.sys', SimpleNamespace(platform='win32')), \
                patch('UI.main.printing_workspace.WindowsSlicerProcesses', return_value=tracker), \
                patch.object(printing, 'selected_executable', return_value=exe):
            with patch.object(host, 'watch', wraps=host.watch) as watch:
                self.assertFalse(printing.launch(exe, 'bambu', (self.directory / 'part.step',),
                                                 wait_for_window=False))
                watch.assert_not_called()
                printing.ensure_running()
                watch.assert_called_once()
            self.assertTrue(host.active)
            self.assertTrue(printing.release_slicers())
        self.hidden_launch.assert_not_called()
        self.launch.assert_not_called()

    def test_windows_no_discovered_pid_keeps_existing_launch_request_across_reentry(self):
        printing = self.enter()
        exe = str(self.bambu)
        host = printing.host_for(exe)
        host.backend = Mock()
        printing._launched.add(exe)
        with patch('UI.main.printing_workspace.sys', SimpleNamespace(platform='win32')), \
                patch.object(printing, 'selected_executable', return_value=exe):
            for _ in range(3):
                printing.ensure_running()
        self.assertTrue(exe in printing._launched)
        self.hidden_launch.assert_not_called()
        self.launch.assert_not_called()

    def test_windows_external_fallback_leaves_it_alone_and_does_not_send_by_relaunch(self):
        printing = self.enter()
        exe = str(self.bambu)
        host = printing.host_for(exe)
        host.backend = Mock()
        self.existing.return_value = ((321,), False)
        tracker = Mock()
        tracker.record.return_value = True
        tracker.live_pids.return_value = {321}
        with patch('UI.main.printing_workspace.sys', SimpleNamespace(platform='win32')), \
                patch('UI.main.printing_workspace.WindowsSlicerProcesses', return_value=tracker):
            self.assertTrue(printing.launch(exe, 'bambu', (self.directory / 'part.step',)))
            host.fallback(120)
            host.backend.maximize_separate.assert_not_called()
            self.assertNotIn(exe, printing._waiting_models)
        tracker.dispose.assert_called_once()
        self.hidden_launch.assert_not_called()
        self.launch.assert_not_called()

    def test_project_drop_while_slicer_is_starting_waits_for_the_open_window(self):
        self.installed['orca'] = [('v2.3', self.exe)]
        printing = self.enter()
        host = printing.host_for(str(self.exe))
        host.process_id = 123
        with patch.object(host, 'send_models', return_value=True) as deliver:
            printing.send_paths([self.snapshot()])
            self.wait(lambda: printing.export.pending is None)
            self.launch.assert_called_once()
            deliver.assert_not_called()
            self.assertIn(str(self.exe), printing._waiting_models)
            printing.native_state_changed(str(self.exe), 'embedded')
            deliver.assert_called_once()
            self.assertNotIn(str(self.exe), printing._waiting_models)
        host.process_id = 0

    def test_current_appearance_sends_a_color_3mf_without_resaving_document(self):
        self.installed['orca'] = [('v2.3', self.exe)]
        printing = self.enter()
        self.owner.settings.setValue('printing/transfer_mode', 'color')
        self.owner.action_manager.current_part = cad.Box(1, 2, 3)
        self.owner.model_browser = SimpleNamespace(
            body_appearance_snapshot=lambda: [{'body': 'live-body', 'color': '#ca3522'}],
            body_labels=[{'id': 'live-body', 'name': 'Live part'}],
            _current_body_ids=lambda: ['live-body'],
        )
        printing.send_active.trigger()
        self.assertIsNone(printing._transfer_dialog)
        self.wait(lambda: printing.export.pending is None)
        color_file, = printing.last_exports
        self.assertEqual(color_file.suffix, '.3mf')
        self.assertEqual(self.launch.call_args.args[1], [str(color_file)])
        self.assertEqual(len(tuple(color_file.parent.glob('*.stp'))), 1)
        self.assertEqual(self.owner.action_manager.current_part.volume, 6.)

    def test_queued_file_keeps_its_drop_format_even_when_setting_changes(self):
        from UI.model.body_visibility import describe_body
        printing = self.enter()
        colored = self.directory / 'Already queued.fcad'
        body = cad.Box(2, 3, 5)
        save_snapshot(colored, body, [], [],
                      view={'body_appearances': [{'body': describe_body(body), 'color': '#198e91'}]})
        self.owner.settings.setValue('printing/transfer_mode', 'color')
        self.assertTrue(printing.send_paths([colored]))
        self.assertEqual(printing.pending_paths, (colored,))
        self.owner.settings.setValue('printing/transfer_mode', 'step')
        self.installed['orca'] = [('v2.3', self.exe)]
        printing.refresh_environment()
        self.wait(lambda: printing.scan.pending is None, timeout=10,
                  diagnostic=lambda: 'Slicer discovery did not finish')
        self.assertEqual(printing.selected_executable(), str(self.exe), printing.result.text())
        self.assertFalse(printing.pending_paths, printing.result.text())
        # Native STEP and mesh writers run on the export worker. Wait for
        # completion, not just for success, so export errors surface directly.
        self.wait(lambda: printing.export.pending is None, timeout=10,
                  diagnostic=lambda: f'Queued color export did not finish: {printing.result.text()}')
        self.assertFalse(printing.failed_paths, printing.result.text())
        color_file, = printing.last_exports
        self.assertEqual(color_file.suffix, '.3mf')
        self.assertTrue(color_file.is_file())
        plain = self.directory / 'Dropped with STEP selected.fcad'
        plain.write_bytes(colored.read_bytes())
        self.assertTrue(printing.send_paths([plain]))
        self.wait(lambda: printing.export.pending is None, timeout=10,
                  diagnostic=lambda: f'STEP export did not finish: {printing.result.text()}')
        self.assertFalse(printing.failed_paths, printing.result.text())
        step_file, = printing.last_exports
        self.assertEqual(step_file.suffix, '.stp')
        self.assertEqual(tuple(step_file.parent.iterdir()), (step_file,))

    def test_valid_project_still_sends_if_a_batch_contains_a_broken_file(self):
        self.installed['orca'] = [('v2.3', self.exe)]
        printing = self.enter()
        valid = self.snapshot()
        broken = self.directory / 'Broken.fcad'
        broken.write_text('broken input')
        printing.send_paths([broken, valid])
        self.wait(lambda: printing.export.pending is None)
        step, = printing.last_exports
        self.assertEqual(printing.failed_paths, (broken.resolve(),))
        self.assertEqual(self.launch.call_args.args[1], [str(step)])
        self.assertTrue(printing.retry.isEnabled())
        broken.write_bytes(valid.read_bytes())
        printing.retry_failed()
        self.wait(lambda: printing.export.pending is None)
        self.assertEqual(printing.failed_paths, ())
        self.assertEqual(printing.last_exports[0].stem, 'Broken')

    def test_ask_opens_after_drop_once_for_the_batch_and_cancel_does_not_export(self):
        self.owner.settings.remove('printing/transfer_mode')
        self.installed['orca'] = [('v2.3', self.exe)]
        printing = self.enter()
        first = self.snapshot()
        second = first.with_name('Another model.fcad')
        second.write_bytes(first.read_bytes())
        mime = QtCore.QMimeData()
        mime.setUrls([QtCore.QUrl.fromLocalFile(str(path)) for path in (first, second)])
        event = QtGui.QDropEvent(QtCore.QPointF(5, 6), QtCore.Qt.CopyAction, mime,
                                 QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)

        printing.capture_drag(True)
        self.assertIsNone(printing._transfer_dialog)
        printing.dropEvent(event)
        self.assertFalse(event.isAccepted())
        self.assertIsNone(printing._transfer_dialog)
        self.assertFalse(printing.pending_paths)
        self.assertIsNone(printing.export.pending)
        printing.capture_drag(False)

        printing.dropEvent(event)
        picker = printing._transfer_dialog
        self.wait(picker.isVisible)
        self.assertEqual(picker.windowTitle(), 'Transfer format')
        QtTest.QTest.keyClick(picker, QtCore.Qt.Key_Escape)
        self.assertIsNone(printing._transfer_dialog)
        self.assertFalse(printing.pending_paths)
        self.assertFalse(printing.last_exports)
        self.launch.assert_called_once()  # initial slicer launch only

        printing.dropEvent(event)
        picker = printing._transfer_dialog
        self.wait(picker.isVisible)
        self.assertTrue(picker.format_buttons['step'].isChecked())
        picker.send.click()
        self.wait(lambda: len(printing.last_exports) == 2)
        self.assertEqual([path.suffix for path in printing.last_exports], ['.stp', '.stp'])
        self.assertEqual(self.launch.call_count, 2)
        self.assertFalse(self.owner.settings.contains('printing/transfer_mode'))

    def test_two_drop_cells_appear_at_viewport_center_only_while_hovering(self):
        self.owner.settings.remove('printing/transfer_mode')
        printing = self.enter()
        panel = printing.transfer_drop
        viewport = printing.viewport
        center = viewport.mapToGlobal(viewport.rect().center())
        outside = viewport.mapToGlobal(QtCore.QPoint(-20, -20))
        self.assertTrue(panel.isHidden())
        self.assertNotIn(panel, printing.toolbar.findChildren(QtWidgets.QWidget))
        with patch.object(printing, 'native_drop_available', return_value=True):
            self.assertFalse(printing.native_drop_target(outside))
            printing.native_drop_target(center)
            self.app.processEvents()
            self.assertTrue(panel.isVisible())
            self.assertTrue(panel.windowFlags() & QtCore.Qt.FramelessWindowHint)
            self.assertLessEqual((panel.geometry().center() - center).manhattanLength(), 2)
            self.assertLess(panel.width(), viewport.width())
            self.assertLess(panel.height(), viewport.height())
            project = self.snapshot()
            for mode, button in panel.targets.items():
                printing.native_drop_target(center)
                self.app.processEvents()
                point = button.mapToGlobal(button.rect().center())
                with patch.object(printing, 'queue_paths') as queue:
                    self.assertTrue(printing.native_drop_target(point))
                    self.assertTrue(button.isDown())
                    queue.assert_not_called()
                    printing.send_internal_paths((str(project),), point)
                    queue.assert_called_once_with((project.resolve(),), mode)
                    self.assertTrue(panel.isHidden())
                self.assertIsNone(printing._transfer_dialog)
            printing.native_drop_target(center)
            self.assertTrue(panel.isVisible())
            printing.native_drop_target(outside)
            self.assertTrue(panel.isHidden())
        self.assertFalse(self.owner.settings.contains('printing/transfer_mode'))

    def test_qt_drop_cell_accepts_fcad_and_cancel_hides_center_window(self):
        self.owner.settings.remove('printing/transfer_mode')
        printing = self.enter()
        panel = printing.transfer_drop
        center = printing.viewport.mapToGlobal(printing.viewport.rect().center())
        printing.capture_drag(True)
        printing.update_drop_target(center)
        self.app.processEvents()
        button = panel.targets['color']
        project = self.snapshot()
        mime = QtCore.QMimeData()
        mime.setUrls([QtCore.QUrl.fromLocalFile(str(project))])
        drag = QtGui.QDragEnterEvent(QtCore.QPoint(5, 6), QtCore.Qt.CopyAction, mime,
                                     QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
        drop = QtGui.QDropEvent(QtCore.QPointF(5, 6), QtCore.Qt.CopyAction, mime,
                                QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
        with patch.object(printing, 'queue_paths') as queue:
            self.app.sendEvent(button, drag)
            self.assertTrue(drag.isAccepted())
            queue.assert_not_called()
            self.app.sendEvent(button, drop)
            self.assertTrue(drop.isAccepted())
            queue.assert_called_once_with((project.resolve(),), 'color')
        self.assertTrue(panel.isHidden())
        self.assertIsNone(printing._transfer_dialog)
        printing.update_drop_target(center)
        printing.capture_drag(False)
        self.assertTrue(panel.isHidden())

    def test_dropping_on_settings_link_opens_format_preferences_without_export(self):
        self.owner.settings.remove('printing/transfer_mode')
        printing = self.enter()
        panel = printing.transfer_drop
        center = printing.viewport.mapToGlobal(printing.viewport.rect().center())
        with patch.object(printing, 'native_drop_available', return_value=True), \
                patch.object(self.owner, 'open_preferences') as preferences, \
                patch.object(printing, 'queue_paths') as queue:
            printing.native_drop_target(center)
            self.app.processEvents()
            point = panel.settings.mapToGlobal(panel.settings.rect().center())
            self.assertTrue(printing.native_drop_target(point))
            printing.send_internal_paths((self.snapshot(),), point)
            self.wait(lambda: preferences.called)
            preferences.assert_called_once_with('3D Printing')
            queue.assert_not_called()
        self.assertTrue(panel.isHidden())
        self.assertFalse(self.owner.settings.contains('printing/transfer_mode'))

    def test_choose_color_once_for_the_current_model_without_changing_policy(self):
        self.owner.settings.setValue('printing/transfer_mode', 'ask')
        self.installed['orca'] = [('v2.3', self.exe)]
        printing = self.enter()
        self.owner.action_manager.current_part = cad.Box(1, 2, 3)
        self.owner.model_browser = SimpleNamespace(
            body_appearance_snapshot=lambda: [{'body': 'live-body', 'color': '#ca3522'}],
            body_labels=[{'id': 'live-body', 'name': 'Live part'}],
            _current_body_ids=lambda: ['live-body'],
        )
        printing.send_active.trigger()
        picker = printing._transfer_dialog
        self.wait(picker.isVisible)
        picker.format_buttons['color'].click()
        picker.send.click()
        self.wait(lambda: bool(printing.last_exports))
        self.assertEqual(printing.last_exports[0].suffix, '.3mf')
        self.assertEqual(self.owner.settings.value('printing/transfer_mode'), 'ask')
        printing.send_active.trigger()
        new_picker = printing._transfer_dialog
        self.wait(new_picker.isVisible)
        self.assertTrue(new_picker.format_buttons['step'].isChecked())
        new_picker.cancel.click()

    def test_preferences_apply_no_color_without_reentering_printing(self):
        self.owner.settings.setValue('printing/transfer_mode', 'ask')
        self.installed['orca'] = [('v2.3', self.exe)]
        printing = self.enter()
        dialog = PreferencesDialog(self.owner, '3D Printing')
        self.addCleanup(dialog.deleteLater)
        field = dialog.slicer_page.transfer_policy
        self.assertEqual(field.currentData(), 'ask')
        center = printing.viewport.mapToGlobal(printing.viewport.rect().center())
        printing.update_drop_target(center)
        self.assertTrue(printing.transfer_drop.isVisible())
        field.setCurrentIndex(field.findData('step'))
        dialog.reject()
        self.assertEqual(self.owner.settings.value('printing/transfer_mode'), 'ask')

        with patch.object(self.owner, 'apply_preferences'):
            self.assertTrue(dialog.apply())
        self.assertEqual(self.owner.settings.value('printing/transfer_mode'), 'step')
        self.assertTrue(printing.transfer_drop.isHidden())
        self.assertIsNone(printing.update_drop_target(center))
        self.assertTrue(printing.send_paths([self.snapshot()]))
        self.assertIsNone(printing._transfer_dialog)
        self.wait(lambda: bool(printing.last_exports))
        self.assertEqual(printing.last_exports[0].suffix, '.stp')

    def test_cancel_retry_keeps_failed_project_available(self):
        self.owner.settings.setValue('printing/transfer_mode', 'ask')
        printing = self.enter()
        project = self.snapshot()
        printing.failed_paths = (project,)
        printing.retry_failed()
        picker = printing._transfer_dialog
        self.wait(picker.isVisible)
        picker.cancel.click()
        self.assertEqual(printing.failed_paths, (project,))
        self.assertFalse(printing.pending_paths)

    def test_preferences_owns_manual_selection_and_canonicalizes_windows_paths(self):
        printing = self.enter()
        dialog = PreferencesDialog(self.owner, '3D Printing')
        self.addCleanup(dialog.deleteLater)
        page = dialog.slicer_page
        self.assertIs(dialog.tabs.currentWidget(), page)
        self.assertFalse(printing.isAncestorOf(page))
        manual = self.make_exe('Custom application')
        with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(manual), '')):
            page.choose()
        self.assertEqual(Path(self.owner.settings.value('printing/executable/orca')).resolve(), manual)
        self.assertFalse(self.owner.settings.contains('printing/executable/bambu'))
        self.launch.assert_not_called()
        printing.refresh_environment()
        self.wait(lambda: bool(self.launch.call_count))
        self.launch.assert_called_once_with(str(manual), [], str(manual.parent))

    def test_preferences_download_progress_and_installed_selection(self):
        from UI.model.slicer_catalog import Release
        dialog = PreferencesDialog(self.owner, '3D Printing')
        self.addCleanup(dialog.deleteLater)
        page = dialog.slicer_page
        release = Release('v1.2.3', 'https://example.invalid/mock', True, 'mock', 'sha', 100)
        page.releases.addItem('Mock official version', release)
        self.assertTrue(page.install.isEnabled())
        called = []
        advance = Event()
        self.addCleanup(advance.set)

        def install(key, selected, root, *, platform_name, progress, cancelled):
            called.append((key, selected, root))
            progress('download', 250, 1000)
            if not advance.wait(timeout=10):
                raise RuntimeError('Test did not release the installer')
            progress('verify')
            progress('install')
            return self.exe

        with patch('UI.main.slicer_preferences.catalog.install_portable', side_effect=install):
            page.download()
            self.wait(lambda: page.progress.maximum() == 1000 and page.progress.value() >= 225)
            self.assertFalse(dialog._finish_slicer_work())
            advance.set()
            self.wait(lambda: page.task.pending is None)
        self.assertEqual(called, [('orca', release, self.directory)])
        self.assertEqual(page.progress.value(), 1000)
        self.assertEqual(self.owner.settings.value('printing/selected/orca'), str(self.exe))

    def test_first_open_automatically_uses_existing_other_vendor(self):
        self.system['bambu'] = (self.bambu,)
        printing = self.enter()
        self.assertEqual(printing.vendor, 'bambu')
        self.launch.assert_called_once_with(str(self.bambu), [], str(self.bambu.parent))

    def test_printing_suspends_hidden_cad_shortcuts(self):
        owner = self.owner
        edit = QtGui.QShortcut(QtGui.QKeySequence('Ctrl+Z'), owner.window)
        data = QtGui.QShortcut(QtGui.QKeySequence('Ctrl+Alt+P'), owner.window)
        owner.shortcut_registry = {'Undo': (edit, 'Ctrl+Z'), 'Toggle Data Panel': (data, 'Ctrl+Alt+P')}
        printing = self.enter()
        self.assertFalse(edit.isEnabled())
        self.assertTrue(data.isEnabled())
        owner.enter_printing_workspace()
        owner.cancel_selection()
        self.assertTrue(printing.isHidden())
        self.assertTrue(edit.isEnabled())
        self.assertTrue(data.isEnabled())

    def test_closed_slicer_can_reopen_in_the_same_viewport(self):
        self.installed['orca'] = [('v2.3', self.exe)]
        printing = self.enter()
        first_host = printing.host_for(str(self.exe))
        self.launch.assert_called_once()
        printing.native_state_changed(str(self.exe), 'closed')
        self.assertNotIn(str(self.exe), printing._launched)
        self.assertTrue(printing.restart.isEnabled())
        printing.restart.trigger()
        self.assertEqual(self.launch.call_count, 2)
        self.assertEqual(printing._active_exe, str(self.exe))
        self.assertIs(printing.host_for(str(self.exe)), first_host)

    def test_removal_guard_respects_live_process_then_allows_exited_process(self):
        self.installed['orca'] = [('v2.3', self.exe)]
        printing = self.enter()
        # The detached process is simulated, never inspected or signalled.
        printing._processes[str(self.exe)] = {123}
        with patch('UI.main.printing_workspace.pid_is_running', side_effect=(True, False)):
            self.assertTrue(printing.slicer_in_use(self.exe))
            self.assertFalse(printing.slicer_in_use(self.exe))
        self.assertNotIn(str(self.exe), printing._launched)
        self.assertFalse(printing.slicer_in_use(self.bambu))

    def test_project_list_filters_and_deduplicates_files(self):
        path = self.snapshot()
        other = self.directory / 'ignored.stp'
        other.touch()
        self.assertEqual(project_paths((path, path, other, self.directory / 'missing.fcad')), (path.resolve(),))
