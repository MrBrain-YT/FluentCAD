"""Offline Windows/Linux executable discovery, with no programs executed."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.slicer_discovery import find_system_slicers, usable_executable


class SlicerDiscoveryTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def executable(self, relative, mode=0o755):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('fixture, not executed')
        path.chmod(mode)
        return path

    @unittest.skipIf(os.name == 'nt', 'POSIX execute permissions are required')
    def test_linux_path_user_and_appimage_candidates_are_filtered_and_unique(self):
        local = self.executable('.local/bin/orca-slicer')
        image = self.executable('Applications/OrcaSlicer_Linux_AppImage_V2.5.3.AppImage')
        self.executable('Applications/BambuStudio.AppImage')
        self.executable('Downloads/OrcaSlicer_not-executable.AppImage', mode=0o644)
        self.executable('Downloads/OrcaSlicer.desktop')
        with patch('UI.model.slicer_discovery._dir_entries', wraps=lambda p: p.iterdir() if p.is_relative_to(self.root) and p.is_dir() else ()):
            found = find_system_slicers('orca', platform_name='linux', home=self.root,
                                        env={'PATH': f'.:{local.parent}:{local.parent}'})
        self.assertEqual(found[:2], (local, image))
        self.assertEqual(found.count(local), 1)
        self.assertIsNone(usable_executable('orca-slicer', windows=False))
        self.assertIsNone(usable_executable(self.root / 'Downloads/OrcaSlicer.desktop', windows=False))

    def test_windows_path_program_files_local_apps_and_registry(self):
        on_path = self.executable('path/orca-slicer.exe')
        in_program_files = self.executable('Program Files/OrcaSlicer/orcaslicer.exe')
        in_local_appdata = self.executable('AppData/Local/Programs/OrcaSlicer/orca-slicer.exe')
        env = {'PATH': f'".;{on_path.parent}";{on_path.parent}', 'ProgramFiles': str(self.root / 'Program Files'),
               'LOCALAPPDATA': str(self.root / 'AppData/Local')}
        registered = self.executable('custom/orca-slicer.exe')
        with patch('UI.model.slicer_discovery.sys.platform', 'win32'), \
                patch('UI.model.slicer_discovery._windows_registry', return_value=(registered, on_path)):
            candidates = find_system_slicers('orca', env=env, home=self.root)
        self.assertEqual(candidates, (on_path, registered, in_program_files, in_local_appdata))
        self.assertIsNone(usable_executable(self.executable('installer.msi'), windows=True))

    def test_missing_and_unrelated_paths_are_not_suggested(self):
        self.executable('Program Files/Other Tool/orca-slicer.exe')
        self.executable('path/anything.exe')
        with patch('UI.model.slicer_discovery._windows_registry', return_value=()):
            found = find_system_slicers('orca', platform_name='win32', home=self.root,
                                        env={'PATH': str(self.root / 'path'), 'ProgramFiles': str(self.root / 'Program Files')})
        self.assertEqual(found, ())
