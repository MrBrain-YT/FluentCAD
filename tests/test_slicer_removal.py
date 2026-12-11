"""Managed slicer trash checks and the Preferences workflow."""

from pathlib import Path
import os
import subprocess
import sys
import tempfile
from time import monotonic, sleep
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtWidgets

from UI.main import slicer_preferences as prefs
from UI.model.slicer_processes import pid_is_running
from UI.model.slicer_removal import (has_installation_record,
                                    prepare_removal, recheck_removal, write_installation_record)


def make_version(root, version='v2.5.3', managed=True, platform=sys.platform):
    package = root / 'orca' / version
    package.mkdir(parents=True)
    name = 'slicer.AppImage' if platform.startswith('linux') else 'orca-slicer.exe'
    exe = package / name
    exe.write_bytes(b'fake slicer for filesystem checks only')
    exe.chmod(0o755)
    data = package / 'presets'
    data.mkdir()
    (data / 'builtin.stl').write_bytes(b'an official asset in this synthetic install')
    if managed:
        write_installation_record(package, 'orca', version, exe, platform)
    return exe


class SlicerRemovalSafetyTest(unittest.TestCase):
    def setUp(self):
        fixture = tempfile.TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name).resolve()
        self.exe = make_version(self.root)

    def test_exact_record_rejects_external_and_legacy_versions(self):
        self.assertTrue(has_installation_record(self.root, 'orca', self.exe, sys.platform))
        removal = prepare_removal(self.root, 'orca', self.exe, sys.platform)
        self.assertEqual(removal.directory, self.exe.parent)
        recheck_removal(removal)
        legacy = make_version(self.root, version='v2.5.2', managed=False)
        human = self.root / 'user' / 'slicer.AppImage'
        human.parent.mkdir()
        human.touch()
        for candidate in (human, legacy):
            with self.subTest(candidate=candidate):
                self.assertFalse(has_installation_record(self.root, 'orca', candidate, sys.platform))
                with self.assertRaisesRegex(ValueError, 'installation record'):
                    prepare_removal(self.root, 'orca', candidate, sys.platform)
        self.assertTrue(legacy.exists() and human.exists() and self.exe.exists())

    def test_new_and_same_size_altered_project_files_prevent_removal(self):
        extra = self.exe.parent / 'original.fcad'
        removal = prepare_removal(self.root, 'orca', self.exe, sys.platform)
        extra.write_bytes(b'private CAD project')
        with self.assertRaisesRegex(ValueError, 'changed or extra'):
            recheck_removal(removal)
        with self.assertRaisesRegex(ValueError, 'changed or extra'):
            prepare_removal(self.root, 'orca', self.exe, sys.platform)
        self.assertEqual(extra.read_bytes(), b'private CAD project')
        extra.unlink()
        asset = self.exe.parent / 'presets' / 'builtin.stl'
        asset.write_bytes(b'x' * asset.stat().st_size)
        with self.assertRaisesRegex(ValueError, 'changed or extra'):
            prepare_removal(self.root, 'orca', self.exe, sys.platform)

    def test_does_not_follow_links_inside_an_installation(self):
        link = self.exe.parent / 'presets' / 'unrelated'
        try:
            link.symlink_to(self.root, target_is_directory=True)
        except OSError:
            self.skipTest('Creating symlinks requires platform permission')
        with self.assertRaisesRegex(ValueError, 'unsafe'):
            prepare_removal(self.root, 'orca', self.exe, sys.platform)

    def test_pid_guard_observes_process_exit_without_terminating_it(self):
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(2)'])
        self.addCleanup(lambda: child.poll() is None and child.terminate())
        self.assertTrue(pid_is_running(child.pid))
        child.wait(timeout=10)
        self.assertFalse(pid_is_running(child.pid))


class SlicerRemovalUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        fixture = tempfile.TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name).resolve()
        self.exe = make_version(self.root)
        self.manual = self.root / 'external' / self.exe.name
        self.manual.parent.mkdir()
        self.manual.write_bytes(b'not managed')
        self.manual.chmod(0o755)
        self.settings = QtCore.QSettings(str(self.root / 'preferences.ini'), QtCore.QSettings.IniFormat)
        self.settings.setValue('printing/selected/orca', str(self.exe))
        self.settings.setValue('printing/executable/orca', str(self.manual))
        self.running = False
        owner = SimpleNamespace(settings=self.settings, printing_workspace=SimpleNamespace(
            slicer_in_use=lambda path: self.running))
        with patch.object(prefs.catalog, 'installation_root', return_value=self.root):
            self.page = prefs.SlicerPreferencesPage(owner)
        self.addCleanup(self.close_page)

    def close_page(self):
        self.page.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(self.page, QtCore.QEvent.DeferredDelete)

    def wait_for_validation(self):
        until = monotonic() + 5
        while self.page.task.pending is not None and monotonic() < until:
            sleep(0.01)
            self.page.task.poll()
        self.assertIsNone(self.page.task.pending)

    def test_real_qfile_reports_missing_directory_as_failure(self):
        self.assertIs(prefs._move_to_trash(self.root / 'not-an-installation'), False)

    def test_confirmed_managed_version_moves_to_trash_and_keeps_external_settings(self):
        self.assertTrue(self.page.remove.isEnabled())
        original = self.page.installed.currentIndex()
        self.page.installed.setCurrentIndex(self.page.installed.findData(str(self.manual)))
        self.assertFalse(self.page.remove.isEnabled())
        self.page.installed.setCurrentIndex(original)
        self.assertTrue(self.page.remove.isEnabled())

        # OS trash is simulated; do not make a lasting change to the user's trash.
        trash = self.root / 'simulated-trash'
        def move(directory):
            directory.rename(trash)
            return True

        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.Yes) as confirm, \
                patch.object(prefs, 'executable_is_running', return_value=False), \
                patch.object(prefs, '_move_to_trash', side_effect=move) as trash_call:
            self.page.remove.click()
            self.wait_for_validation()
            confirm.assert_called_once()
            trash_call.assert_called_once()
        self.assertTrue((trash / self.exe.name).exists())
        self.assertFalse(self.settings.contains('printing/selected/orca'))
        self.assertEqual(self.settings.value('printing/executable/orca'), str(self.manual))
        self.assertEqual(self.page.installed.currentData(), str(self.manual))
        self.assertTrue(self.manual.exists())

    def test_cancel_active_and_unavailable_trash_do_not_remove_files(self):
        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.Cancel) as confirm, \
                patch.object(prefs, '_move_to_trash', return_value=True) as trash_call:
            self.running = True
            self.page.remove.click()
            confirm.assert_not_called()
            self.assertEqual(self.page.status.text(), prefs.SLICER_RUNNING)
            self.running = False
            self.page.remove.click()
            confirm.assert_called_once()
            trash_call.assert_not_called()
        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.Yes), \
                patch.object(prefs, 'executable_is_running', return_value=True), \
                patch.object(prefs, '_move_to_trash', return_value=True) as trash_call:
            self.page.remove.click()
            self.wait_for_validation()
            self.assertEqual(self.page.status.text(), prefs.SLICER_RUNNING)
            trash_call.assert_not_called()
        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.Yes), \
                patch.object(prefs, 'executable_is_running', return_value=False), \
                patch.object(prefs, '_move_to_trash', return_value=False) as trash_call:
            self.page.remove.click()
            self.wait_for_validation()
            trash_call.assert_called_once()
            self.assertEqual(self.page.status.text(), prefs.TRASH_FAILED)
        self.assertTrue(self.exe.is_file())
        self.assertEqual(self.settings.value('printing/selected/orca'), str(self.exe))
