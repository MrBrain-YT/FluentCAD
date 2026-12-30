"""Real SQLite service transactions, recovery and competing offline clients."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase
from uuid import uuid4

from UI.model.offline_project_copy import OfflineWorkspace
from UI.model.offline_sync_queue import OfflineSyncQueue, SyncConflict
from UI.model.reference_revision_store import ReferenceRevisionStore
from test_offline_shared_revision import save_steps, stock


def digest(data):
    return sha256(data).hexdigest()


class ReferenceRevisionStoreTest(TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.path = self.root / 'server.sqlite'
        self.store = ReferenceRevisionStore(self.path)
        self.stock = stock('Исходное тело')
        self.original = self.saved('Начальная версия', 'Исходник')
        self.base = self.store.create_document('project-a', 'part', self.original)
        self.document = self.base.document

    def saved(self, name, feature):
        path = self.root / f'{name}.fcad'
        save_steps(path, (replace(self.stock, name=feature),))
        return path.read_bytes()

    def queue(self, key, data):
        directory = self.root / key
        directory.mkdir()
        local = directory / 'Работа.fcad'
        local.write_bytes(data)
        queue = OfflineSyncQueue(OfflineWorkspace.from_path(directory))
        return queue, queue.stage(local, self.base, self.original)

    def test_two_independent_clients_enforce_compare_and_write_in_sqlite(self):
        left = self.saved('Первая правка', 'Правка А')
        right = self.saved('Вторая правка', 'Правка Б')
        clients = (self.queue('client-a', left), self.queue('client-b', right))
        rendezvous = Barrier(2, timeout=10)
        store_path, document = self.path, self.document

        class AtWriteGate:
            def commit(self, *args):
                transport = ReferenceRevisionStore(store_path).bind(document)
                self.seen = transport.head().revision
                rendezvous.wait()
                return transport.commit(*args)

        def push(entry):
            queue, job = entry
            gate = AtWriteGate()
            try:
                result = queue.push(job.operation, gate).revision
                return ('accepted', result, gate.seen)
            except SyncConflict as error:
                return ('conflict', error.actual, gate.seen)

        with ThreadPoolExecutor(max_workers=2) as threads:
            results = tuple(threads.map(push, clients))
        self.assertCountEqual([status for status, _, _ in results], ['accepted', 'conflict'])
        winning = [version for status, version, _ in results if status == 'accepted'][0]
        self.assertTrue(all(seen == self.base and version == winning for _, version, seen in results))
        service = self.store.bind(self.document)
        self.assertEqual(service.history(), (self.base, winning))
        loser = [i for i, (status, _, _) in enumerate(results) if status == 'conflict'][0]
        losing_queue, losing_job = clients[loser]
        self.assertEqual(losing_queue.retained_bytes(losing_job.operation), (left, right)[loser])
        self.assertEqual(losing_queue.job(losing_job.operation).conflict, winning)
        self.assertEqual(service.read_version(self.base.version).data, self.original)

    def test_lost_reply_recovers_exact_receipt_after_restart_and_later_edit(self):
        first = self.saved('Локальная правка', 'Офлайн')
        queue, job = self.queue('offline-client', first)
        service = self.store.bind(self.document)

        class LostReply:
            def commit(self, *args):
                service.commit(*args)
                raise TimeoutError('response lost after durable commit')

        with self.assertRaises(TimeoutError):
            queue.push(job.operation, LostReply())
        accepted = service.head().revision
        peer = self.saved('Облачная правка', 'Коллега')
        service.commit(accepted, uuid4().hex, peer, digest(peer))
        later = service.head().revision
        reopened = ReferenceRevisionStore(self.path).bind(self.document)
        result = OfflineSyncQueue(queue.workspace).push(job.operation, reopened)
        self.assertEqual(result.revision, accepted)
        self.assertEqual(reopened.history(), (self.base, accepted, later))
        self.assertEqual(reopened.head().data, peer)
        self.assertEqual(reopened.read_version(accepted.version).data, first)

    def test_immutable_rejection_and_token_reuse_never_make_another_write(self):
        service = self.store.bind(self.document)
        peer = self.saved('В облаке', 'Правка коллеги')
        accepted = service.commit(self.base, uuid4().hex, peer, digest(peer)).revision
        local = self.saved('Моя правка', 'Моя правка без сети')
        operation = uuid4().hex
        with self.assertRaises(SyncConflict) as first:
            service.commit(self.base, operation, local, digest(local))
        self.assertEqual(first.exception.actual, accepted)
        tip = service.commit(accepted, uuid4().hex, self.original, digest(self.original)).revision
        restarted = ReferenceRevisionStore(self.path).bind(self.document)
        with self.assertRaises(SyncConflict) as duplicate:
            restarted.commit(self.base, operation, local, digest(local))
        self.assertEqual(duplicate.exception.actual, accepted)
        with self.assertRaisesRegex(ValueError, 'different revision request'):
            restarted.commit(tip, operation, local, digest(local))
        self.assertEqual(restarted.history(), (self.base, accepted, tip))

    def test_scope_and_body_are_checked_before_acceptance(self):
        first = self.store.bind(self.document)
        other = self.store.create_document('project-b', 'part', self.original)
        second = self.store.bind(other.document)
        foreign = ReferenceRevisionStore(self.root / 'other.sqlite')
        remote = foreign.create_document('project-a', 'part', self.original)
        with self.assertRaisesRegex(ValueError, 'different revision store'):
            self.store.bind(remote.document)
        with self.assertRaisesRegex(ValueError, 'bound to another'):
            second.commit(self.base, uuid4().hex, self.original, digest(self.original))
        with self.assertRaisesRegex(ValueError, 'not in this project'):
            second.read_version(self.base.version)
        with self.assertRaisesRegex(ValueError, 'submitted bytes'):
            first.commit(self.base, uuid4().hex, self.original, 'a' * 64)
        with self.assertRaises(FileExistsError):
            self.store.create_document('project-a', 'part', self.original)
        with self.assertRaisesRegex(ValueError, 'baseline digest'):
            first.commit(replace(self.base, digest='b' * 64), uuid4().hex, self.original, digest(self.original))
        operation = uuid4().hex
        result = first.commit(self.base, operation, self.original, digest(self.original))
        with self.assertRaisesRegex(ValueError, 'different revision request'):
            second.commit(other, operation, self.original, digest(self.original))
        self.assertEqual(first.history(), (self.base, result.revision))
        self.assertEqual(second.history(), (other,))

    def test_existing_handle_refuses_replaced_or_missing_server_database(self):
        existing = self.store.bind(self.document)
        safe_path = self.root / 'saved-server.sqlite'
        self.path.replace(safe_path)
        with self.assertRaises(sqlite3.OperationalError):
            existing.head()
        self.assertFalse(self.path.exists())
        replacement = ReferenceRevisionStore(self.path)
        replacement.create_document('project-a', 'part', self.original)
        with self.assertRaisesRegex(ValueError, 'store changed'):
            existing.commit(self.base, uuid4().hex, self.original, digest(self.original))
        self.assertEqual(len(replacement.bind(replace(self.document, provider=replacement.provider)).history()), 1)
