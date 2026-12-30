"""Version tracking, integrity checks and no-clobber behavior for cloud copies."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from UI.model.fusion_team import Conflict, Entry, FusionError, Version
from UI.model.fusion_sync import Binding, apply_review, binding_key, digest, review


class SyncTest(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name).resolve() / 'Деталь.step'
        self.path.write_bytes(b'old')
        self.original = Version('item', 'one', 1, self.path.name, 'storage')
        self.later = replace(self.original, id='two', number=2, storage='next')
        self.binding = Binding('p', 'item', str(self.path), 'one', digest(b'old'))
        self.team = Mock()
        self.team.tip.return_value = self.original
        self.team.contents.return_value = ()
        self.team.download.return_value = b'new'

    def plan(self):
        return review(self.team, 'p', 'folder', self.path, item='item', binding=self.binding)

    def test_create_and_restore_link_without_storing_auth(self):
        plan = review(self.team, 'p', 'folder', self.path)
        self.team.publish.return_value = self.original
        self.team.download.return_value = b'old'
        saved, backup = apply_review(self.team, plan)
        self.assertIsNone(backup)
        self.assertEqual(Binding.load(saved.encode(), 'p', 'item'), self.binding)
        self.assertIsNone(Binding.load(saved.encode(), 'other', 'item'))
        self.assertNotEqual(binding_key('p', 'item'), binding_key('pi', 'tem'))
        self.assertEqual(self.plan().action, 'same')
        self.team.contents.return_value = (Entry('x', self.path.name.upper(), 'items'),)
        with self.assertRaises(Conflict):
            review(self.team, 'p', 'folder', self.path)

    def test_local_edit_publishes_one_verified_version_only(self):
        self.path.write_bytes(b'new')
        self.team.publish.return_value = self.later
        plan = self.plan()
        self.assertEqual(plan.action, 'push')
        saved, _ = apply_review(self.team, plan)
        self.team.publish.assert_called_once_with('p', 'folder', self.path.name, b'new', self.original)
        self.assertEqual(saved.version, 'two')
        self.assertEqual(saved.checksum, digest(b'new'))
        self.team.download.return_value = b'wrong'
        with self.assertRaises(Conflict):
            apply_review(self.team, plan)

    def test_remote_edit_preserves_local_backup_and_advances_binding(self):
        self.team.tip.return_value = self.later
        plan = self.plan()
        self.assertEqual(plan.action, 'pull')
        saved, backup = apply_review(self.team, plan)
        self.assertEqual(backup.read_bytes(), b'old')
        self.assertEqual(self.path.read_bytes(), b'new')
        self.assertEqual(saved.version, 'two')
        self.team.publish.assert_not_called()

    def test_changed_during_review_on_either_side_cannot_clobber_the_other(self):
        self.team.tip.return_value = self.later
        plan = self.plan()
        self.team.tip.return_value = self.original
        with self.assertRaises(Conflict):
            apply_review(self.team, plan)
        self.team.tip.return_value = self.later
        self.path.write_bytes(b'edit')
        with self.assertRaises(Conflict):
            apply_review(self.team, plan)
        with self.assertRaises(Conflict):
            self.plan()
        self.assertEqual(self.path.read_bytes(), b'edit')
        self.team.tip.return_value = self.original
        plan = self.plan()
        self.path.write_bytes(b'further change')
        with self.assertRaises(Conflict):
            apply_review(self.team, plan)
        self.team.publish.assert_not_called()

    def test_lost_receipt_can_reconcile_equal_bytes_without_second_write(self):
        self.team.tip.return_value = self.later
        self.path.write_bytes(b'new')
        plan = self.plan()
        self.assertEqual(plan.action, 'match')
        self.assertEqual(apply_review(self.team, plan)[0].version, 'two')
        self.team.publish.assert_not_called()

    def test_first_download_never_replaces_existing_file_or_changes_extension(self):
        with self.assertRaises(Conflict):
            review(self.team, 'p', 'folder', self.path, item='item')
        with self.assertRaises(FusionError):
            review(self.team, 'p', 'folder', self.path.with_suffix('.exe'), item='item')
        target = self.path.with_name('copy.step')
        plan = review(self.team, 'p', 'folder', target, item='item')
        target.write_bytes(b'created later')
        with self.assertRaises(FileExistsError):
            apply_review(self.team, plan)
        self.assertEqual(target.read_bytes(), b'created later')
        self.assertEqual(len(list(target.parent.iterdir())), 2)
        target.unlink()
        saved, _ = apply_review(self.team, plan)
        self.assertEqual(saved.path, str(target))
        self.assertEqual(target.read_bytes(), b'new')

    def test_malformed_fcad_cannot_replace_the_local_file(self):
        path = self.path.with_suffix('.fcad')
        self.team.tip.return_value = replace(self.original, name=path.name)
        plan = review(self.team, 'p', 'folder', path, item='item')
        with self.assertRaises(ValueError):
            apply_review(self.team, plan)
        self.assertFalse(path.exists())
