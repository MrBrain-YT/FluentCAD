"""3D Printing entry point, local drop and non-destructive STEP handoff."""
from functools import partial
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import build123d as cad

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from UI.main.content import LayoutManager
from UI.main.project_data_panel import ProjectFileList
from UI.model.ActionManager import ActionManager
from UI.model.slicer_handoff import export_slicer_step, project_paths
from UI.model.snapshot import save_snapshot


class PrintingWorkspaceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.exe = self.directory / ('OrcaSlicer.exe' if sys.platform == 'win32' else 'orca-slicer')
        self.exe.touch()
        self.exe.chmod(0o755)
        self.detected = {}
        self.enterContext(patch('UI.main.printing_workspace.find_system_slicers',
                                side_effect=lambda key: self.detected.get(key, ())))
        self.installations = []
        self.enterContext(patch('UI.main.printing_workspace.catalog.installation_root', return_value=self.directory))
        self.enterContext(patch('UI.main.printing_workspace.catalog.installed_slicers',
                                side_effect=lambda root, key, **kwargs: tuple(self.installations) if key == 'orca' else ()))
        self.enterContext(patch('UI.main.printing_workspace.export_slicer_step',
                                new=partial(export_slicer_step, export_root=self.directory / 'exports')))

        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.central_widget = QtWidgets.QWidget()
        owner.window.setCentralWidget(owner.central_widget)
        owner.main_layout = owner.get_main_layout()
        owner.tool_tabs_widgets, owner.command_actions, owner.global_actions = {}, {}, []
        owner.action_manager = ActionManager(None)
        owner.settings = QtCore.QSettings(str(self.directory / 'settings.ini'), QtCore.QSettings.IniFormat)
        owner.preferences = {}
        owner.documents = SimpleNamespace(current=SimpleNamespace(title='An open model'), refresh=Mock())
        owner.add_timeline = Mock()
        owner.add_workspace()
        owner.timeline_strip = QtWidgets.QFrame()
        owner.modeling_layout.addWidget(owner.timeline_strip)
        owner.window.resize(1000, 620)
        owner.window.show()
        self.app.processEvents()
        self.owner = owner

    def enter(self):
        owner = self.owner
        owner.refresh_workspace_menu()
        action = next(a for a in owner.workspace_switcher.menu().actions() if a.text() == '3D Printing')
        action.trigger()
        self.app.processEvents()
        return owner.printing_workspace

    def snapshot(self):
        path = self.directory / 'Separate test model.fcad'
        save_snapshot(path, cad.Box(2, 3, 5), [], [])
        return path

    def test_enter_design_switch_and_inactive_model_is_untouched(self):
        owner = self.owner
        live = cad.Box(2, 2, 2)
        owner.action_manager.current_part = live
        self.installations = [('v2.3', self.exe)]
        printing = self.enter()
        self.assertTrue(printing.isVisible())
        self.assertTrue(owner.render_container.isHidden())
        self.assertTrue(owner.timeline_strip.isHidden())
        owner.refresh_workspace_menu()
        next(a for a in owner.workspace_switcher.menu().actions() if a.text() == 'Design').trigger()
        self.assertTrue(printing.isHidden())
        self.assertFalse(owner.render_container.isHidden())
        self.assertFalse(owner.timeline_strip.isHidden())
        self.assertIs(owner.action_manager.current_part, live)

    def test_drop_from_sidebar_queues_without_install_then_exports_step(self):
        path = self.snapshot()
        original = path.read_bytes()
        active = cad.Box(2, 2, 2)
        self.owner.action_manager.current_part = active
        printing = self.enter()
        self.assertTrue(printing.installer.isVisible())
        listing = ProjectFileList()
        item = QtWidgets.QListWidgetItem(path.stem, listing)
        item.setData(QtCore.Qt.UserRole, str(path))
        listing.setCurrentItem(item)
        with patch('UI.main.project_data_panel.QtGui.QDrag') as drag:
            listing.startDrag(QtCore.Qt.CopyAction)
            mime = drag.return_value.setMimeData.call_args.args[0]
            self.assertEqual(mime.urls()[0].toLocalFile(), str(path))
        event = QtGui.QDropEvent(QtCore.QPointF(30, 30), QtCore.Qt.CopyAction, mime,
                                 QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
        with patch.object(QtCore.QProcess, 'startDetached', return_value=(True, 123)) as launch:
            printing.dropEvent(event)
            self.assertTrue(event.isAccepted())
            self.assertEqual(printing.pending_paths, (path.resolve(),))
            launch.assert_not_called()
            self.installations.append(('v2.3', self.exe))
            printing.refresh_installed()
            printing.use_pending.click()
            for _ in range(100):
                QtTest.QTest.qWait(20)
                if printing.last_exports:
                    break
            self.assertTrue(printing.last_exports, printing.result.text())
            step, = printing.last_exports
            launch.assert_called_once_with(str(self.exe), [str(step)], str(self.exe.parent))
        self.assertEqual(step.suffix, '.stp')
        self.assertAlmostEqual(cad.import_step(step).volume, 30.)
        self.assertEqual(path.read_bytes(), original)
        self.assertIs(self.owner.action_manager.current_part, active)

    def test_send_current_never_uses_saved_or_preview_geometry(self):
        self.installations = [('v2.3', self.exe)]
        printing = self.enter()
        self.owner.action_manager.current_part = cad.Box(1, 2, 3)
        with patch.object(QtCore.QProcess, 'startDetached', return_value=(True, 123)) as launch:
            self.owner.timeline_preview = object()
            printing.send_current()
            launch.assert_not_called()
            self.owner.timeline_preview = None
            printing.send_current()
            launch.assert_called_once()
        step, = printing.last_exports
        self.assertAlmostEqual(cad.import_step(step).volume, 6.)

    def test_no_writable_managed_folder_still_offers_manual_slicer(self):
        with patch('UI.main.printing_workspace.catalog.installation_root',
                   side_effect=OSError('Read only')):
            printing = self.enter()
        self.assertTrue(printing.isVisible())
        self.assertIsNone(printing.root)
        self.assertTrue(printing.locate.isEnabled())
        self.assertFalse(printing.install.isEnabled())
        self.assertIn('No writable installation folder', printing.notice.text())

    def test_switching_to_printing_suspends_hidden_cad_shortcuts(self):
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

    def test_first_open_finds_an_existing_other_vendor_without_launching_it(self):
        found = self.directory / ('bambu-studio.exe' if sys.platform == 'win32' else 'bambu-studio')
        found.touch()
        found.chmod(0o755)
        self.detected['bambu'] = (found,)
        with patch.object(QtCore.QProcess, 'startDetached') as launch:
            printing = self.enter()
            for _ in range(50):
                QtTest.QTest.qWait(20)
                if printing.discovery is None:
                    break
            self.assertEqual(printing.key(), 'bambu')
            self.assertEqual(printing.installed.currentData(), str(found))
            self.assertTrue(printing.installer.isHidden())
            launch.assert_not_called()

    def test_manual_executable_is_saved_per_slicer(self):
        printing = self.enter()
        manual = self.directory / ('Custom application.exe' if sys.platform == 'win32' else 'Custom application')
        manual.touch()
        manual.chmod(0o755)
        with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(manual), '')):
            printing.locate_executable()
        self.assertEqual(printing.installed.currentData(), str(manual))
        self.assertEqual(self.owner.settings.value('printing/executable/orca'), str(manual))
        printing.slicers.setCurrentIndex(printing.slicers.findData('bambu'))
        self.assertEqual(printing.installed.count(), 0)
        printing.slicers.setCurrentIndex(printing.slicers.findData('orca'))
        self.assertEqual(printing.installed.currentData(), str(manual))

    def test_existing_local_project_paths_only(self):
        path = self.snapshot()
        other = self.directory / 'ignored.stp'
        other.touch()
        self.assertEqual(project_paths((path, path, other, self.directory / 'missing.fcad')), (path.resolve(),))


if __name__ == '__main__':
    unittest.main()
