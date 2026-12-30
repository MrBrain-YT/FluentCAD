"""Checked-out projects preserve the original remote baseline while offline."""
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from UI.model.cloud_offline_checkout import CloudOfflineCheckouts
from UI.model.offline_project_copy import OfflineWorkspace
from UI.model.offline_sync_queue import SyncConflict
from UI.model.reference_revision_store import ReferenceRevisionStore
from test_offline_shared_revision import save_steps, stock


def digest(data):
    return sha256(data).hexdigest()


class CloudOfflineCheckoutTest(TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.local = self.root / 'Offline'
        self.local.mkdir()
        self.workspace = OfflineWorkspace.from_path(self.local)
        self.server_path = self.root / 'server.sqlite'
        self.server = ReferenceRevisionStore(self.server_path)
        self.body = stock('Исходное тело')
        self.original = self.root / 'Исходник.fcad'
        save_steps(self.original, (self.body,))
        self.original_data = self.original.read_bytes()
        self.base = self.server.create_document('Подразделение', 'Деталь', self.original_data)
        self.service = self.server.bind(self.base.document)

    def checkout(self, name='Работа.fcad'):
        return CloudOfflineCheckouts(self.workspace).retain(self.service.head(), name)

    def save(self, path, name):
        save_steps(path, (replace(self.body, name=name),))
        return path.read_bytes()

    def test_disconnect_save_reopen_review_and_sync_keep_original_cloud_binding(self):
        offline = self.checkout()
        self.assertEqual(offline.baseline, self.base)
        self.assertEqual(offline.local.read_bytes(), self.original_data)
        parked = self.root / 'parked.sqlite'
        self.server_path.rename(parked)
        new_data = self.save(offline.local, 'Правка без сети')
        reopened = CloudOfflineCheckouts(OfflineWorkspace.from_path(self.local))
        review = reopened.review(offline.local)
        self.assertEqual(review.checkout, offline)
        self.assertEqual(review.difference.changed, 1)
        self.assertEqual(review.digest, digest(new_data))
        job = reopened.prepare_upload(review)
        self.assertEqual(job.baseline, self.base)
        self.assertFalse(job.attempted)
        self.assertEqual(reopened.queue.retained_bytes(job.operation), new_data)
        parked.rename(self.server_path)
        accepted = reopened.queue.push(job.operation, self.service)
        self.assertEqual(accepted.revision.document, self.base.document)
        self.assertEqual(self.service.head().data, new_data)
        self.assertEqual(self.service.read_version(self.base.version).data, self.original_data)

    def test_peer_tip_is_not_substituted_and_local_copy_survives_conflict(self):
        offline = self.checkout()
        peer_data = self.save(self.root / 'Правка коллеги.fcad', 'Правка коллеги')
        peer = self.service.commit(self.base, uuid4().hex, peer_data, digest(peer_data))
        new_data = self.save(offline.local, 'Моя правка')
        reopened = CloudOfflineCheckouts(self.workspace)
        pending = reopened.prepare_upload(reopened.review(offline.local))
        self.assertEqual(pending.baseline, self.base)
        with self.assertRaises(SyncConflict):
            reopened.queue.push(pending.operation, self.service)
        self.assertEqual(reopened.queue.job(pending.operation).conflict, peer.revision)
        self.assertEqual(reopened.queue.retained_bytes(pending.operation), new_data)
        self.assertEqual(self.service.head().data, peer_data)

    def test_refuses_duplicate_spoofed_unregistered_or_unreviewed_local_changes(self):
        model = CloudOfflineCheckouts(self.workspace)
        with self.assertRaisesRegex(ValueError, 'downloaded file'):
            model.retain(replace(self.service.head(), data=b'partial'), 'Неверный.fcad')
        self.assertEqual(tuple(self.local.iterdir()), ())
        offline = self.checkout()
        with self.assertRaisesRegex(ValueError, 'already matches'):
            model.review(offline.local)
        with self.assertRaises(FileExistsError):
            self.checkout('РАБОТА.fcad')
        ordinary_path = self.local / 'Копия.fcad'
        self.save(ordinary_path, 'Без связи с облаком')
        with self.assertRaisesRegex(ValueError, 'no registered'):
            model.review(ordinary_path)
        self.save(offline.local, 'Первая правка')
        reviewed = model.review(offline.local)
        self.save(offline.local, 'Более свежий снимок')
        with self.assertRaises((ValueError, OSError)):
            model.prepare_upload(reviewed)
        self.assertEqual(self.service.history(), (self.base,))
        self.assertEqual(model.review(offline.local).digest, digest(offline.local.read_bytes()))

    def test_publication_failure_never_attaches_origin_to_a_competing_local_file(self):
        model = CloudOfflineCheckouts(self.workspace)
        target = self.local / 'Совпадение.fcad'
        competitor = self.save(self.root / 'Другой снимок.fcad', 'Другой пользователь')
        original_record = self.service.head()

        def competing_link(source, destination, *, follow_symlinks):
            self.assertFalse(follow_symlinks)
            self.assertEqual(destination, target)
            target.write_bytes(competitor)
            raise FileExistsError

        with patch('UI.model.cloud_offline_checkout.os.link', side_effect=competing_link):
            with self.assertRaises(FileExistsError):
                model.retain(original_record, target.name)
        self.assertEqual(target.read_bytes(), competitor)
        with self.assertRaisesRegex(ValueError, 'no registered'):
            model.review(target)
        self.assertEqual(self.service.history(), (self.base,))

    def test_receipt_advances_exact_history_without_overwriting_newer_local_edit(self):
        model = CloudOfflineCheckouts(self.workspace)
        offline = self.checkout()
        first = self.save(offline.local, 'Первая автономная правка')
        job = model.prepare_upload(model.review(offline.local))
        self.assertEqual(job.checkout_token, offline.token)
        receipt = model.queue.push(job.operation, self.service)
        second = self.save(offline.local, 'Вторая автономная правка')
        peer_data = self.save(self.root / 'Новая облачная версия.fcad', 'Коллега')
        peer = self.service.commit(receipt.revision, uuid4().hex, peer_data, digest(peer_data))
        reopened = CloudOfflineCheckouts(OfflineWorkspace.from_path(self.local))
        unadvanced = reopened.review(offline.local)
        with self.assertRaisesRegex(ValueError, 'Record the acknowledged'):
            reopened.prepare_upload(unadvanced)
        with self.assertRaisesRegex(ValueError, 'exact acknowledged'):
            reopened.acknowledge(offline, receipt, self.service.head())
        historical = self.service.read_version(receipt.revision.version)
        self.assertEqual(historical.data, first)
        updated = reopened.acknowledge(offline, receipt, historical)
        self.assertEqual(reopened.acknowledge(offline, receipt, historical), updated)
        self.assertEqual(reopened.checkout(offline.local), updated)
        self.assertEqual(offline.local.read_bytes(), second)
        self.assertEqual(self.service.head().revision, peer.revision)
        second_job = reopened.prepare_upload(reopened.review(offline.local))
        self.assertEqual(second_job.baseline, receipt.revision)
        with self.assertRaises(SyncConflict):
            reopened.queue.push(second_job.operation, self.service)
        self.assertEqual(reopened.queue.retained_bytes(second_job.operation), second)

    def test_exact_receipt_cannot_be_applied_to_another_checkout_of_the_same_document(self):
        model = CloudOfflineCheckouts(self.workspace)
        first = self.checkout('Первая копия.fcad')
        second = self.checkout('Вторая копия.fcad')
        data = self.save(first.local, 'Моя редакция')
        second.local.write_bytes(data)
        job = model.prepare_upload(model.review(first.local))
        with self.assertRaisesRegex(ValueError, 'owned by another checkout'):
            model.prepare_upload(model.review(second.local))
        receipt = model.queue.push(job.operation, self.service)
        with self.assertRaisesRegex(ValueError, 'not a recorded upload'):
            model.acknowledge(second, receipt, self.service.read_version(receipt.revision.version))
        self.assertEqual(model.checkout(second.local), second)
        self.assertEqual(model.checkout(first.local), first)
        self.assertEqual(second.local.read_bytes(), data)

    def test_conflict_successor_receipt_advances_original_checkout_after_explicit_review(self):
        model = CloudOfflineCheckouts(self.workspace)
        offline = self.checkout()
        original_edit = self.save(offline.local, 'Мой вариант')
        job = model.prepare_upload(model.review(offline.local))
        peer_data = self.save(self.root / 'Вариант коллеги.fcad', 'Вариант коллеги')
        peer = self.service.commit(self.base, uuid4().hex, peer_data, digest(peer_data))
        with self.assertRaises(SyncConflict):
            model.queue.push(job.operation, self.service)
        alternate = self.local / 'Другая копия.fcad'
        self.save(alternate, 'Сверено в другой копии')
        with self.assertRaisesRegex(ValueError, 'selected checkout'):
            separate = model.queue.review_conflict(job.operation, alternate, peer.revision, peer_data)
            model.queue.resolve(separate)
        resolved = self.save(offline.local, 'Согласованная редакция')
        review = model.queue.review_conflict(job.operation, offline.local, peer.revision, peer_data)
        successor = model.queue.resolve(review)
        self.assertEqual(successor.checkout_token, offline.token)
        receipt = model.queue.push(successor.operation, self.service)
        advanced = model.acknowledge(offline, receipt, self.service.read_version(receipt.revision.version))
        self.assertEqual(advanced.baseline, receipt.revision)
        self.assertEqual(model.checkout(offline.local), advanced)
        self.assertEqual(model.queue.retained_bytes(job.operation), original_edit)
        self.assertEqual(offline.local.read_bytes(), resolved)
        self.save(offline.local, 'Новые изменения')
        next_job = model.prepare_upload(model.review(offline.local))
        self.assertEqual(next_job.baseline, advanced.baseline)
