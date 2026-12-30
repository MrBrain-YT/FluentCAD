"""Version tracking, integrity checks and no-clobber behavior for cloud copies."""
from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import ANY, Mock, patch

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

    def divergent(self):
        self.path.write_bytes(b'local edit')
        self.team.tip.return_value = self.later
        return review(self.team, 'p', 'folder', self.path, item='item',
                      binding=self.binding, allow_conflict=True)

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
        self.team.tip.return_value = self.later
        saved, _ = apply_review(self.team, plan)
        self.team.publish.assert_called_once_with('p', 'folder', self.path.name, b'new', self.original,
                                                  before_commit=ANY)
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
        self.team.download.return_value = b'changed without a new version ID'
        with self.assertRaises(Conflict):
            apply_review(self.team, plan)
        self.team.publish.assert_not_called()

    def test_verified_new_file_never_overwrites_a_competing_write(self):
        from UI.model.fusion_sync import _publish_new, _staged
        fresh = self.path.with_name('Узел.step')
        # Windows must not depend on hard links. POSIX must not use a
        # replacing rename, even when the destination did not exist earlier.
        unsupported = 'link' if os.name == 'nt' else 'rename'
        with patch.object(os, unsupported, side_effect=OSError('unsupported')):
            with _staged(fresh, b'first') as tmp:
                _publish_new(tmp, fresh)
            with _staged(fresh, b'second') as tmp, self.assertRaises(FileExistsError):
                _publish_new(tmp, fresh)
        self.assertEqual(fresh.read_bytes(), b'first')
        self.assertEqual(set(fresh.parent.iterdir()), {fresh, self.path})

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

    def test_conflict_preview_is_read_only_and_requires_an_explicit_choice(self):
        plan = self.divergent()
        self.assertEqual(plan.action, 'conflict')
        self.assertEqual(plan.binding, self.binding)
        self.assertEqual((plan.local_size, plan.local), (10, digest(b'local edit')))
        self.assertEqual((plan.cloud_size, plan.cloud), (3, digest(b'new')))
        self.assertEqual(plan.version, self.later)
        for choice in (None, '', 'match', 'overwrite', 'copy'):
            with self.subTest(choice=choice), self.assertRaises(FusionError):
                apply_review(self.team, plan, resolution=choice)
        self.team.publish.assert_not_called()
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.assertEqual(self.path.read_bytes(), b'local edit')
        self.team.download.assert_called_once_with(self.later)

    def test_conflict_pull_requires_a_durable_local_backup(self):
        plan = self.divergent()
        with patch('UI.model.fusion_sync._backup', side_effect=OSError('full disk')), self.assertRaises(OSError):
            apply_review(self.team, plan, resolution='pull')
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.assertEqual(self.path.read_bytes(), b'local edit')
        saved, backup = apply_review(self.team, plan, resolution='pull')
        self.assertEqual(saved, replace(self.binding, checksum=digest(b'new'), version='two'))
        self.assertEqual(backup.read_bytes(), b'local edit')
        self.assertEqual(self.path.read_bytes(), b'new')
        with self.assertRaises(Conflict):
            apply_review(self.team, plan, resolution='pull')
        self.team.publish.assert_not_called()

    def test_conflict_push_backs_up_verified_cloud_before_publishing(self):
        plan = self.divergent()
        newest = replace(self.later, id='three', number=3, storage='third')

        def append(project, folder, name, data, previous, *, before_commit):
            self.assertEqual((project, folder, name, data, previous),
                             ('p', 'folder', self.path.name, b'local edit', self.later))
            self.assertEqual(next(self.path.parent.glob('*.cloud-v2.before-sync-*')).read_bytes(), b'new')
            before_commit()
            self.team.tip.return_value = newest
            self.team.download.return_value = data
            return newest

        self.team.publish.side_effect = append
        with patch('UI.model.fusion_sync.os.fsync', side_effect=OSError('full disk')), self.assertRaises(OSError):
            apply_review(self.team, plan, resolution='push')
        self.team.publish.assert_not_called()
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        saved, backup = apply_review(self.team, plan, resolution='push')
        self.assertEqual(saved, replace(self.binding, checksum=plan.local, version='three'))
        self.assertEqual(backup.read_bytes(), b'new')
        self.assertEqual(self.path.read_bytes(), b'local edit')
        with self.assertRaises(Conflict):
            apply_review(self.team, plan, resolution='push')
        self.team.publish.assert_called_once()

    def test_conflict_copy_never_overwrites_or_uses_a_different_extension(self):
        plan = self.divergent()
        for target in (self.path, self.path.with_suffix('.stl')):
            with self.assertRaises(FusionError):
                apply_review(self.team, plan, resolution='copy', copy_to=target)
        target = self.path.with_name('another.step')
        saved, backup = apply_review(self.team, plan, resolution='copy', copy_to=target)
        self.assertIsNone(backup)
        self.assertEqual(saved.path, str(target))
        self.assertEqual(target.read_bytes(), b'new')
        self.assertEqual(self.path.read_bytes(), b'local edit')
        self.team.publish.assert_not_called()

    def test_conflict_rechecks_file_identity_digest_tip_and_download_for_each_direction(self):
        for choice in ('pull', 'push', 'copy'):
            for change in ('identity', 'digest', 'version', 'storage', 'bytes'):
                with self.subTest(choice=choice, change=change):
                    self.team.download.return_value = b'new'
                    plan = self.divergent()
                    if change == 'identity':
                        duplicate = self.path.with_suffix('.tmp')
                        duplicate.write_bytes(self.path.read_bytes())
                        os.replace(duplicate, self.path)
                    elif change == 'digest':
                        stamp = self.path.stat()
                        self.path.write_bytes(b'other edit')
                        os.utime(self.path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                    elif change == 'version':
                        self.team.tip.return_value = self.original
                    elif change == 'storage':
                        self.team.tip.return_value = replace(self.later, storage='other')
                    else:
                        self.team.download.return_value = b'NEW'
                    expected = self.path.read_bytes()
                    destination = self.path.with_name('copy.step') if choice == 'copy' else None
                    with self.assertRaises(Conflict):
                        apply_review(self.team, plan, resolution=choice, copy_to=destination)
                    self.assertEqual(self.path.read_bytes(), expected)
                    self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.team.publish.assert_not_called()

    def test_mutation_during_preview_or_after_staging_prevents_replacement(self):
        def change_local(remote):
            self.path.write_bytes(b'during preview')
            return b'new'

        self.team.download.side_effect = change_local
        with self.assertRaises(Conflict):
            self.divergent()
        self.team.download.side_effect = None
        plan = self.divergent()
        self.team.tip.side_effect = [self.later, self.later, self.original]
        with self.assertRaises(Conflict):
            apply_review(self.team, plan, resolution='pull')
        self.assertEqual(self.path.read_bytes(), b'local edit')
        self.assertFalse(list(self.path.parent.glob('.fusion-*')))
        self.team.publish.assert_not_called()

    def test_backup_or_source_changed_at_the_last_cloud_check_stops_local_replace(self):
        for what in ('backup', 'source'):
            with self.subTest(what=what):
                plan = self.divergent()

                def last_check(project, item):
                    backup = next(self.path.parent.glob('*.before-sync-*'), None)
                    if backup:
                        target = backup if what == 'backup' else self.path
                        target.write_bytes(b'changed')
                    return self.later

                self.team.tip.side_effect = last_check
                with self.assertRaises(Conflict):
                    apply_review(self.team, plan, resolution='pull')
                self.team.tip.side_effect = None
                self.assertEqual(self.path.read_bytes(), b'local edit' if what == 'backup' else b'changed')
                backup, = self.path.parent.glob('*.before-sync-*')
                backup.unlink()
                self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_failed_local_commit_preserves_both_original_and_backup(self):
        plan = self.divergent()
        with patch('UI.model.fusion_sync.os.replace', side_effect=PermissionError('locked')), \
                self.assertRaises(PermissionError):
            apply_review(self.team, plan, resolution='pull')
        backup, = self.path.parent.glob('*.before-sync-*')
        self.assertEqual(backup.read_bytes(), b'local edit')
        self.assertEqual(self.path.read_bytes(), b'local edit')
        self.assertFalse(list(self.path.parent.glob('.fusion-*')))
        self.team.publish.assert_not_called()

    def test_failed_or_concurrent_readback_never_confirms_an_upload(self):
        self.path.write_bytes(b'new')
        plan = self.plan()
        self.team.publish.return_value = self.later
        with self.assertRaises(Conflict):
            apply_review(self.team, plan)
        self.team.tip.return_value = self.later
        self.team.download.return_value = b'corrupt'
        with self.assertRaises(Conflict):
            apply_review(self.team, plan)
        self.assertEqual(self.path.read_bytes(), b'new')

    def test_invalid_fcadpack_does_not_replace_a_local_edit(self):
        self.path = self.path.with_suffix('.fcadpack')
        self.binding = replace(self.binding, path=str(self.path))
        self.later = replace(self.later, name=self.path.name)
        plan = self.divergent()
        with self.assertRaises(ValueError):
            apply_review(self.team, plan, resolution='pull')
        self.assertEqual(self.path.read_bytes(), b'local edit')
        self.assertFalse(list(self.path.parent.glob('*.before-sync-*')))
