"""Revisions are checked after staging, not merely when Save As opens."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from build123d import Box

from UI.model.local_project_save import review_local_save, write_local_project
from UI.model.snapshot import load_snapshot, save_snapshot


def save_box(path, size):
    save_snapshot(path, Box(size, 2, 3), [], [])


class LocalProjectSaveTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        history = self.enterContext(TemporaryDirectory())
        self.enterContext(patch('UI.model.local_versions._root', return_value=Path(history).resolve()))
        self.path = self.root / 'save.fcad'

    def test_existing_bytes_are_untouched_until_valid_staged_snapshot_is_ready(self):
        save_box(self.path, 7.)
        prior = self.path.read_bytes()
        reviewed = review_local_save(self.path)
        observed = []

        def write(stage):
            observed.append(stage.parent.parent)
            self.assertEqual(self.path.read_bytes(), prior)
            save_box(stage, 5.)
            self.assertEqual(self.path.read_bytes(), prior)

        result = write_local_project(reviewed, write)
        self.assertEqual(result, self.path)
        self.assertEqual(observed, [self.root])
        self.assertAlmostEqual(load_snapshot(result)[0].volume, 30.)
        self.assertEqual(tuple(self.root.iterdir()), (self.path,))

    def test_file_appearing_or_changing_during_staging_is_never_replaced(self):
        for initially_exists in (False, True):
            with self.subTest(initially_exists=initially_exists):
                self.path.unlink(missing_ok=True)
                if initially_exists:
                    save_box(self.path, 2.)
                reviewed = review_local_save(self.path)

                def write(stage):
                    save_box(stage, 6.)
                    save_box(self.path, 13.)

                with self.assertRaisesRegex(ValueError, 'destination changed'):
                    write_local_project(reviewed, write)
                self.assertAlmostEqual(load_snapshot(self.path)[0].volume, 78.)
                self.assertEqual(tuple(self.root.iterdir()), (self.path,))

    def test_failure_after_writing_leaves_current_file_and_removes_stage(self):
        save_box(self.path, 7.)
        original = self.path.read_bytes()
        reviewed = review_local_save(self.path)

        def fake_archive(stage):
            stage.write_text('Not a FluentCAD file')

        with self.assertRaises(ValueError):
            write_local_project(reviewed, fake_archive)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(tuple(self.root.iterdir()), (self.path,))

        stale = False
        def switch(stage):
            nonlocal stale
            save_box(stage, 9.)
            stale = True

        with self.assertRaisesRegex(ValueError, 'destination changed'):
            write_local_project(reviewed, switch, lambda: not stale)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(tuple(self.root.iterdir()), (self.path,))
