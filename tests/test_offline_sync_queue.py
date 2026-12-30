"""Integration evidence with a transactional fake, not a live cloud provider."""
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase

from UI.model.offline_project_copy import OfflineWorkspace
from UI.model.offline_sync_queue import (
    CloudDocument, CloudRevision, OfflineSyncQueue, SyncConflict, SyncReceipt, _QUEUE_NAME,
)
from test_offline_shared_revision import save_steps, stock


def digest(data):
    return sha256(data).hexdigest()


class ConditionalCloud:
    def __init__(self, revision):
        self.head = revision
        self.commits = {}
        self.writes = []
        self.calls = []
        self.disconnect = False
        self.lose_reply = False

    def commit(self, baseline, operation, data, digest_hex):
        self.calls.append((baseline, operation))
        if self.disconnect:
            raise ConnectionError('offline')
        if operation in self.commits:
            return self.commits[operation]
        if self.head != baseline:
            raise SyncConflict('cloud version changed', operation=operation, actual=self.head)
        if digest(data) != digest_hex:
            raise AssertionError('data changed before upload')
        self.head = CloudRevision(baseline.document, f'rev-{len(self.writes) + 2}', digest_hex)
        receipt = self.commits[operation] = SyncReceipt(operation, self.head)
        self.writes.append(data)
        if self.lose_reply:
            raise TimeoutError('committed, acknowledgement lost')
        return receipt


class OfflineSyncQueueTest(TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.local = self.root / 'Черновик.fcad'
        self.first = stock('Исходная деталь')
        save_steps(self.local, (self.first,))
        self.original = self.local.read_bytes()
        self.workspace = OfflineWorkspace.from_path(self.root)
        self.target = CloudDocument('registered-service', 'project-1', 'item-25')
        self.base = CloudRevision(self.target, 'rev-1', digest(self.original))
        self.cloud = ConditionalCloud(self.base)
        self.edit('Изменение без сети')

    def edit(self, name):
        save_steps(self.local, (replace(self.first, name=name),))
        return self.local.read_bytes()

    def queue(self):
        return OfflineSyncQueue(self.workspace)

    def stage(self, queue):
        return queue.stage(self.local, self.base, self.original)

    def test_disconnect_and_restart_preserve_sealed_saved_bytes(self):
        queue = self.queue()
        edited = self.local.read_bytes()
        request = self.stage(queue)
        self.assertEqual(self.stage(queue), request)
        self.cloud.disconnect = True
        with self.assertRaises(ConnectionError):
            queue.push(request.operation, self.cloud)
        later = self.edit('Следующая несохранённая для облака версия')
        restarted = self.queue()
        self.assertTrue(restarted.job(request.operation).attempted)
        with self.assertRaisesRegex(ValueError, 'attempted upload'):
            self.stage(restarted)
        self.cloud.disconnect = False
        receipt = restarted.push(request.operation, self.cloud)
        self.assertEqual(receipt.revision.document, self.target)
        self.assertEqual(receipt.revision.digest, digest(edited))
        self.assertEqual(self.cloud.writes, [edited])
        self.assertEqual(self.local.read_bytes(), later)
        self.assertEqual(restarted.job(request.operation).saved, receipt.revision)
        calls = len(self.cloud.calls)
        self.assertEqual(self.queue().push(request.operation, self.cloud), receipt)
        self.assertEqual(len(self.cloud.calls), calls)

    def test_replacing_unattempted_snapshot_never_leaves_old_operation_sendable(self):
        queue = self.queue()
        first = self.stage(queue)
        latest = self.edit('Более свежий снимок')
        new = self.stage(self.queue())
        self.assertNotEqual(first.operation, new.operation)
        with self.assertRaisesRegex(ValueError, 'reviewed offline upload'):
            queue.push(first.operation, self.cloud)
        self.assertFalse(self.cloud.calls)
        receipt = self.queue().push(new.operation, self.cloud)
        self.assertEqual(receipt.revision.digest, digest(latest))
        self.assertEqual(self.cloud.writes, [latest])

    def test_conditional_conflict_cannot_replace_peer_cloud_revision(self):
        queue = self.queue()
        pending = self.stage(queue)
        local = self.local.read_bytes()
        peer = CloudRevision(self.target, 'peer-revision', 'a' * 64)
        self.cloud.head = peer
        with self.assertRaisesRegex(SyncConflict, 'cloud version changed'):
            queue.push(pending.operation, self.cloud)
        self.assertEqual(self.cloud.head, peer)
        self.assertEqual(self.local.read_bytes(), local)
        self.assertFalse(self.cloud.writes)
        self.assertIsNone(self.queue().job(pending.operation).saved)

    def test_lost_receipt_then_peer_revision_returns_original_receipt_without_second_write(self):
        queue = self.queue()
        pending = self.stage(queue)
        self.cloud.lose_reply = True
        with self.assertRaises(TimeoutError):
            queue.push(pending.operation, self.cloud)
        receipt = self.cloud.commits[pending.operation]
        peer = CloudRevision(self.target, 'peer-after-written', 'b' * 64)
        self.cloud.head = peer
        self.assertEqual(self.queue().push(pending.operation, self.cloud), receipt)
        self.assertEqual(self.cloud.head, peer)
        self.assertEqual(len(self.cloud.writes), 1)
        self.assertEqual([key for _, key in self.cloud.calls], [pending.operation] * 2)

    def test_wrong_document_version_or_digest_can_never_acknowledge_pending_write(self):
        queue = self.queue()
        pending = self.stage(queue)
        wrong_doc = replace(self.target, item='other')
        for wrong in (
            SyncReceipt('different-operation', CloudRevision(self.target, 'rev-3', pending.digest)),
            SyncReceipt(pending.operation, CloudRevision(wrong_doc, 'rev-3', pending.digest)),
            SyncReceipt(pending.operation, CloudRevision(self.target, 'rev-3', 'c' * 64)),
            SyncReceipt(pending.operation, CloudRevision(self.target, self.base.version, pending.digest)),
        ):
            class BadReceipt:
                def commit(self, *_):
                    return wrong

            with self.subTest(wrong=wrong), self.assertRaisesRegex(ValueError, 'did not confirm'):
                queue.push(pending.operation, BadReceipt())
            self.assertIsNone(self.queue().job(pending.operation).saved)

    def test_refuses_unrelated_original_stale_workspace_or_changed_seal(self):
        queue = self.queue()
        pending = self.stage(queue)
        with self.assertRaisesRegex(ValueError, 'recorded cloud baseline'):
            queue.stage(self.local, self.base, b'not the retained snapshot')
        with self.assertRaisesRegex(ValueError, 'workspace changed'):
            queue.push(pending.operation, self.cloud, current=lambda: False)
        self.assertFalse(queue.job(pending.operation).attempted)
        with closing(sqlite3.connect(self.root / _QUEUE_NAME)) as db, db:
            db.execute('UPDATE job SET data=? WHERE operation=?', (b'changed', pending.operation))
        with self.assertRaisesRegex(ValueError, 'upload bytes changed'):
            queue.push(pending.operation, self.cloud)
        self.assertFalse(self.cloud.calls)
        other = self.root / 'Одноимённый исходник.fcad'
        save_steps(other, (stock(self.first.name),))
        other_bytes = other.read_bytes()
        with self.assertRaisesRegex(ValueError, 'same starting feature'):
            queue.stage(self.local, replace(self.base, digest=digest(other_bytes)), other_bytes)

    def test_definite_conflict_reopens_for_explicit_resolution_without_automatic_write(self):
        queue = self.queue()
        pending = self.stage(queue)
        original_edit = self.local.read_bytes()
        peer_path = self.root / 'Из облака.fcad'
        save_steps(peer_path, (replace(self.first, name='Изменение коллеги'),))
        peer_data = peer_path.read_bytes()
        peer = CloudRevision(self.target, 'peer-concurrent', digest(peer_data))
        self.cloud.head = peer
        with self.assertRaises(SyncConflict):
            queue.push(pending.operation, self.cloud)
        self.assertEqual(self.queue().job(pending.operation).conflict, peer)
        with self.assertRaises(SyncConflict):
            self.queue().push(pending.operation, self.cloud)
        self.assertEqual(len(self.cloud.calls), 1)
        self.assertEqual(self.queue().retained_bytes(pending.operation), original_edit)
        self.assertEqual(self.local.read_bytes(), original_edit)
        resolved_data = self.edit('Изменения сверены вручную')
        review = self.queue().review_conflict(pending.operation, self.local, peer, peer_data)
        self.assertEqual((review.difference.added, review.difference.changed, review.difference.absent), (0, 1, 0))
        self.assertFalse(self.cloud.writes)
        next_job = self.queue().resolve(review)
        self.assertEqual(next_job.baseline, peer)
        self.assertEqual(next_job.digest, digest(resolved_data))
        self.assertEqual(self.queue().job(pending.operation).successor, next_job.operation)
        self.assertEqual(self.queue().retained_bytes(pending.operation), original_edit)
        self.assertEqual(self.cloud.head, peer)
        with self.assertRaisesRegex(ValueError, 'successor'):
            self.queue().push(pending.operation, self.cloud)
        with self.assertRaisesRegex(ValueError, 'workspace changed'):
            self.queue().resolve(review)
        self.assertEqual(len(self.cloud.calls), 1)
        final_data = self.edit('Сверенная версия с последним сохранением')
        last = self.queue().stage(self.local, peer, peer_data)
        self.assertNotEqual(last.operation, next_job.operation)
        self.assertEqual(self.queue().job(pending.operation).successor, last.operation)
        with self.assertRaisesRegex(ValueError, 'reviewed offline upload'):
            self.queue().push(next_job.operation, self.cloud)
        receipt = self.queue().push(last.operation, self.cloud)
        self.assertEqual(receipt.revision.digest, digest(final_data))
        self.assertEqual(self.cloud.writes, [final_data])
        self.assertEqual(self.queue().retained_bytes(pending.operation), original_edit)

    def test_new_peer_tip_or_changed_local_inputs_do_not_use_a_stale_resolution(self):
        queue = self.queue()
        pending = self.stage(queue)
        peer_path = self.root / 'Ветка коллеги.fcad'
        save_steps(peer_path, (replace(self.first, name='Ветка коллеги'),))
        peer_data = peer_path.read_bytes()
        peer = CloudRevision(self.target, 'peer-first', digest(peer_data))
        self.cloud.head = peer
        with self.assertRaises(SyncConflict):
            queue.push(pending.operation, self.cloud)
        self.edit('Первая проверка')
        reviewed = queue.review_conflict(pending.operation, self.local, peer, peer_data)
        self.edit('Новое сохранение')
        with self.assertRaises((OSError, ValueError)):
            queue.resolve(reviewed)
        self.assertIsNone(self.queue().job(pending.operation).successor)
        with self.assertRaisesRegex(ValueError, 'recorded cloud baseline'):
            queue.review_conflict(pending.operation, self.local, peer, self.original)
        successor = queue.resolve(queue.review_conflict(pending.operation, self.local, peer, peer_data))
        self.cloud.head = replace(peer, version='second-peer')
        with self.assertRaises(SyncConflict):
            queue.push(successor.operation, self.cloud)
        self.assertFalse(self.cloud.writes)
        self.assertEqual(self.cloud.head.version, 'second-peer')
        self.assertEqual(self.queue().job(successor.operation).conflict, self.cloud.head)

    def test_unknown_conflict_result_cannot_unlock_ambiguous_attempt(self):
        queue = self.queue()
        pending = self.stage(queue)

        class WrongConflict:
            def commit(neutral, *_):
                raise SyncConflict('unverified', operation='another', actual=replace(self.base, version='peer-2'))

        with self.assertRaises(SyncConflict):
            queue.push(pending.operation, WrongConflict())
        job = self.queue().job(pending.operation)
        self.assertTrue(job.attempted)
        self.assertIsNone(job.conflict)
        with self.assertRaisesRegex(ValueError, 'recorded competing'):
            queue.review_conflict(pending.operation, self.local, self.base, self.original)
        self.edit('Несогласованный новый вариант')
        with self.assertRaisesRegex(ValueError, 'attempted upload'):
            self.stage(queue)

    def test_prior_queue_database_migrates_without_losing_a_sealed_attempt(self):
        pending = self.stage(self.queue())
        with closing(sqlite3.connect(self.root / _QUEUE_NAME)) as db, db:
            db.execute('DROP INDEX active_upload')
            for column in ('conflict_version', 'conflict_digest', 'successor'):
                db.execute(f'ALTER TABLE job DROP COLUMN {column}')
            db.execute("""CREATE UNIQUE INDEX pending
                        ON job(provider, project, item) WHERE saved_version IS NULL""")
        self.assertEqual(self.queue().job(pending.operation), pending)
        receipt = self.queue().push(pending.operation, self.cloud)
        self.assertEqual(receipt.revision.digest, digest(self.local.read_bytes()))
