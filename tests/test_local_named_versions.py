"""Named local versions pin the reviewed bytes and never overwrite model files."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.local_versions import list_versions, read_version
from UI.model.named_project_versions import (
    list_named_versions, load_named_version, project_revision, promote_named_version, save_named_version,
)
from UI.model.snapshot import save_snapshot


def write_box(path, size):
    step = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': [size, 2., 3.],
                                              'position': [0., 0., 0.]})
    graph = FeatureGraph([step])
    save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
    return graph


class LocalNamedVersionsTest(unittest.TestCase):
    def test_retains_old_native_history_when_current_project_changes(self):
        with TemporaryDirectory() as directory:
            path = Path(directory).resolve() / 'Design.fcad'
            old = write_box(path, 2.)
            original = path.read_bytes()
            self.assertEqual(list_named_versions(path), ())
            saved = save_named_version(path, 'Первый вариант', project_revision(path))
            self.assertEqual(saved.read_bytes(), original)
            self.assertEqual(path.read_bytes(), original)
            new = write_box(path, 7.)
            current = path.read_bytes()
            row, = list_named_versions(path)
            self.assertEqual(row.name, 'Первый вариант')
            loaded = load_named_version(path, row, project_revision(path))
            self.assertEqual(loaded[5].to_data(), old.to_data())
            self.assertNotEqual(loaded[5].to_data(), new.to_data())
            self.assertEqual(path.read_bytes(), current)

    def test_stale_review_duplicate_and_bad_names_fail_without_overwriting(self):
        with TemporaryDirectory() as directory:
            path = Path(directory).resolve() / 'Design.fcad'
            write_box(path, 2.)
            stamp = project_revision(path)
            saved = save_named_version(path, 'Baseline', stamp)
            captured = saved.read_bytes()
            for invalid in ('..', '../escape', 'CON', 'foo\\bar', 'hidden\x00name', 'bad.'):
                with self.assertRaisesRegex(ValueError, 'valid local version'):
                    save_named_version(path, invalid, stamp)
            with self.assertRaisesRegex(ValueError, 'already exists'):
                save_named_version(path, 'baseline', stamp)
            with self.assertRaisesRegex(ValueError, 'project or version changed'):
                save_named_version(path, 'Another', stamp, unchanged=lambda: False)
            self.assertEqual(saved.read_bytes(), captured)
            row, = list_named_versions(path)
            write_box(path, 3.)
            with self.assertRaisesRegex(ValueError, 'project or version changed'):
                load_named_version(path, row, stamp)
            write_box(saved, 4.)
            with self.assertRaisesRegex(ValueError, 'reviewed file changed'):
                load_named_version(path, row, project_revision(path))

    def test_promote_backs_up_current_and_preserves_the_selected_version(self):
        with TemporaryDirectory() as directory:
            path = Path(directory).resolve() / 'Design.fcad'
            self.enterContext(patch('UI.model.local_versions._root', return_value=path.parent / 'history'))
            old = write_box(path, 2.)
            selected_path = save_named_version(path, 'First', project_revision(path))
            saved_bytes = selected_path.read_bytes()
            write_box(path, 7.)
            latest_bytes, stamp = path.read_bytes(), project_revision(path)
            row, = list_named_versions(path)
            with self.assertRaisesRegex(ValueError, 'project or version changed'):
                promote_named_version(path, row, stamp, 'Cancelled', unchanged=lambda: False)
            self.assertEqual(path.read_bytes(), latest_bytes)
            self.assertEqual(len(list_named_versions(path)), 1)
            with patch('UI.model.named_project_versions.os.replace', side_effect=PermissionError('locked')):
                with self.assertRaisesRegex(PermissionError, 'locked'):
                    promote_named_version(path, row, stamp, 'Before failed promotion')
            self.assertEqual(path.read_bytes(), latest_bytes)
            self.assertEqual(len(list_named_versions(path)), 2)
            data, backup = promote_named_version(path, row, stamp, 'Before promotion')
            self.assertEqual(data[5].to_data(), old.to_data())
            self.assertEqual(path.read_bytes(), saved_bytes)
            self.assertEqual(selected_path.read_bytes(), saved_bytes)
            self.assertEqual(backup.read_bytes(), latest_bytes)
            current, previous = list_versions(path)
            self.assertEqual(current.number, 2)
            self.assertEqual(read_version(path, previous), latest_bytes)
            self.assertFalse(list(path.parent.glob('.stage-promote-*.tmp')))
