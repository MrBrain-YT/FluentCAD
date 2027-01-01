"""Ordinary local Save publishes both the project and its numbered history."""

from dataclasses import replace
import os
from pathlib import Path
from shutil import copy2
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from build123d import Box

from UI.main.project_workspaces import new_project_file, rename_project_file
from UI.model import local_versions
from UI.model.local_project_save import review_local_save, write_local_project
from UI.model.local_versions import current_number, list_versions, read_version
from UI.model.named_project_versions import list_named_versions
from UI.model.snapshot import save_snapshot


def write_box(path, length):
    save_snapshot(path, Box(length, 2, 3), [], [])


class LocalVersionsTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(root / 'data')))
        self.folder = root / 'projects'
        self.folder.mkdir()
        self.path = self.folder / 'Деталь.fcad'

    def save(self, length, current=lambda: True):
        write_local_project(review_local_save(self.path), lambda stage: write_box(stage, length), current)
        return self.path.read_bytes()

    def stored(self):
        return {p.name: p.read_bytes() for p in local_versions._root().glob('*') if p.is_file()}

    def test_new_and_existing_projects_begin_at_one_without_writing_a_sidecar(self):
        self.save(1)
        existing = self.folder / 'Existing.FCAD'
        write_box(existing, 2)
        for project in (self.path, existing, new_project_file(self.folder / 'Blank')):
            with self.subTest(path=project):
                row, = list_versions(project)
                self.assertEqual((row.number, row.path, row.current), (1, project, True))
                self.assertEqual(current_number(str(project)), 1)
                self.assertEqual(read_version(project, row), project.read_bytes())
        self.assertFalse(local_versions._root().exists())

    def test_replacements_preserve_bytes_sizes_and_original_timestamps_newest_first(self):
        write_box(self.path, 1)
        os.utime(self.path, (1_500_000_000, 1_500_000_000))
        first = self.path.read_bytes()
        second = self.save(2)
        third = self.save(3)
        rows = list_versions(self.path)
        self.assertEqual([(v.number, v.current) for v in rows], [(3, True), (2, False), (1, False)])
        self.assertEqual(rows[-1].modified, 1_500_000_000.)
        self.assertIsInstance(rows[0].modified, float)
        for row, data in zip(rows, (third, second, first), strict=True):
            self.assertEqual(row.path.read_bytes(), data)
            self.assertEqual(row.size, len(data))
            self.assertEqual(read_version(self.path, row), data)
        self.assertEqual(self.path.read_bytes(), third)
        self.assertEqual(tuple(self.folder.iterdir()), (self.path,))
        with (patch.object(local_versions, '_project_stamp', side_effect=AssertionError),
              patch.object(local_versions, '_Snapshot', side_effect=AssertionError),
              patch.object(Path, 'iterdir', side_effect=AssertionError)):
            self.assertEqual(current_number(self.path), 3)

    def test_failed_or_cancelled_save_publishes_neither_history_nor_project(self):
        self.save(1)
        original = self.save(2)
        before, files = list_versions(self.path), self.stored()

        def refuse(_source, _target):
            self.assertEqual(list_versions(self.path), before)
            self.assertEqual(current_number(self.path), 2)
            raise PermissionError('locked')

        with patch('UI.model.local_versions.os.replace', side_effect=refuse):
            with self.assertRaisesRegex(PermissionError, 'locked'):
                self.save(3)
        calls = iter((True, False))
        with self.assertRaisesRegex(ValueError, 'destination changed'):
            self.save(4, lambda: next(calls))
        with self.assertRaises(ValueError):
            write_local_project(review_local_save(self.path), lambda stage: stage.write_bytes(b'broken'))
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list_versions(self.path), before)
        self.assertEqual(self.stored(), files)
        self.save(5)
        self.assertEqual(current_number(self.path), 3)

    def test_snapshot_or_index_io_error_keeps_original_and_allows_retry(self):
        original = self.save(1)
        for effects in ((OSError('full'),), (None, OSError('full'))):
            with patch('UI.model.local_versions.os.fsync', side_effect=effects):
                with self.assertRaisesRegex(OSError, 'full'):
                    self.save(2)
            self.assertEqual(self.path.read_bytes(), original)
            self.assertEqual(current_number(self.path), 1)
            self.assertEqual(self.stored(), {})
        self.save(3)
        self.assertEqual(read_version(self.path, list_versions(self.path)[1]), original)

    def test_second_writer_cannot_commit_while_first_is_preparing_history(self):
        first = self.save(1)
        attempts = []

        def reenter():
            if list(local_versions._root().glob('*.snapshot')):
                with self.assertRaisesRegex(ValueError, 'lock'):
                    self.save(3)
                attempts.append(current_number(self.path))
            return True

        self.save(2, reenter)
        self.assertEqual(attempts, [1])
        self.assertEqual(current_number(self.path), 2)
        self.assertEqual(read_version(self.path, list_versions(self.path)[1]), first)

    def test_altered_backup_during_final_review_aborts_replacement(self):
        first = self.save(1)

        def damage_copy():
            for snapshot in local_versions._root().glob('*.snapshot'):
                snapshot.write_bytes(b'x' * len(first))
            return True

        with self.assertRaises(ValueError):
            self.save(2, damage_copy)
        self.assertEqual(self.path.read_bytes(), first)
        self.assertEqual(self.stored(), {})

    def test_review_rejects_another_project_changed_head_forged_path_and_tampered_copy(self):
        first = self.save(1)
        self.save(2)
        current, previous = list_versions(self.path)
        other = self.folder / 'copy.fcad'
        copy2(self.path, other)
        self.assertEqual(current_number(other), 1)
        with self.assertRaises(ValueError):
            read_version(other, previous)
        with self.assertRaises(ValueError):
            read_version(self.path, replace(previous, path=other))
        previous.path.write_bytes(b'x' * len(first))
        with self.assertRaises(ValueError):
            read_version(self.path, previous)
        with self.assertRaises(ValueError):
            read_version(self.path, list_versions(self.path)[1])
        self.save(3)
        for stale in (current, previous):
            with self.assertRaises(ValueError):
                read_version(self.path, stale)

    def test_missing_copy_does_not_renumber_or_hide_the_other_versions(self):
        first = self.save(1)
        self.save(2)
        self.save(3)
        missing = list_versions(self.path)[1]
        missing.path.unlink()
        rows = list_versions(self.path)
        self.assertEqual([row.number for row in rows], [3, 1])
        self.assertEqual(read_version(self.path, rows[-1]), first)
        with self.assertRaises(ValueError):
            read_version(self.path, missing)

    def test_in_place_edit_with_restored_mtime_invalidates_review(self):
        data = self.save(1)
        current, = list_versions(self.path)
        info = self.path.stat()
        self.path.write_bytes(b'x' * len(data))
        os.utime(self.path, ns=(info.st_atime_ns, info.st_mtime_ns))
        with self.assertRaises(ValueError):
            read_version(self.path, current)

    def test_swapped_index_cannot_attach_history_from_another_file(self):
        self.save(1)
        self.save(2)
        index, = local_versions._root().glob('*.jsonl')
        self.path = self.folder / 'other.fcad'
        self.save(3)
        original = self.save(4)
        other, = set(local_versions._root().glob('*.jsonl')) - {index}
        other.write_bytes(index.read_bytes())
        with self.assertRaises(ValueError):
            list_versions(self.path)
        with self.assertRaises(ValueError):
            self.save(5)
        self.assertEqual(self.path.read_bytes(), original)

    def test_rename_keeps_history_separate_from_named_versions_and_reused_filenames(self):
        original = self.save(1)
        named = self.folder / '.fluentcad-versions' / self.path.name / 'Baseline.fcad'
        named.parent.mkdir(parents=True)
        write_box(named, 4)
        baseline = named.read_bytes()
        second = self.save(2)
        self.assertEqual([v.name for v in list_named_versions(self.path)], ['Baseline'])
        self.assertEqual(current_number(self.path), 2)
        old = self.path
        self.path = rename_project_file(old, 'New name')
        self.assertEqual(current_number(self.path), 2)
        self.assertEqual(list_named_versions(self.path), ())
        self.assertEqual(named.read_bytes(), baseline)
        write_box(old, 4)
        self.assertEqual(current_number(old), 1)
        with self.assertRaises(FileExistsError):
            rename_project_file(self.path, old.stem)
        third = self.save(3)
        self.assertEqual([read_version(self.path, row) for row in list_versions(self.path)],
                         [third, second, original])

    def test_trim_only_after_commit_keeps_numbers_monotonic(self):
        with patch.object(local_versions, '_MAX_HISTORY', 2):
            self.save(1)
            self.save(2)
            self.save(3)
            oldest = list_versions(self.path)[-1]
            with patch('UI.model.local_versions.os.replace', side_effect=PermissionError):
                with self.assertRaises(PermissionError):
                    self.save(4)
            self.assertTrue(oldest.path.is_file())
            self.save(4)
            self.assertFalse(oldest.path.exists())
            self.assertEqual([v.number for v in list_versions(self.path)], [4, 3, 2])
            with patch.object(local_versions, '_MAX_HISTORY_BYTES', self.path.stat().st_size):
                self.save(5)
            self.assertEqual([v.number for v in list_versions(self.path)], [5, 4])
            self.assertEqual(len(self.stored()), 2)
