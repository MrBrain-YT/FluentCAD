"""New project files are created once under an explicit project approval."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase
from uuid import uuid4

from UI.model.reference_project_upload import (
    ProjectUploadNameConflict, ProjectUploadScope, review_project_upload, seal_project_upload,
)
from UI.model.reference_revision_store import ReferenceRevisionStore
from test_offline_shared_revision import save_steps, stock


class ReferenceProjectUploadTest(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.database = self.root / 'reference.sqlite'
        self.store = ReferenceRevisionStore(self.database)
        self.scope = ProjectUploadScope(self.store.provider, 'Проект А')

    def source(self, name='Модель.fcad', body='Первое тело'):
        path = self.root / name
        save_steps(path, (stock(body),))
        return path

    def sealed(self, name='Модель.fcad', body='Первое тело', display=None):
        return seal_project_upload(review_project_upload(self.scope, self.source(name, body), display))

    def test_receipt_is_the_original_creation_after_lost_reply_and_new_edit(self):
        source = self.source()
        reviewed = review_project_upload(self.scope, source)
        upload = seal_project_upload(reviewed)
        service = self.store.bind_project_upload(self.scope)
        first = None

        class LostReply:
            scope = self.scope

            def create(self, sealed):
                nonlocal first
                first = service.create(sealed)
                raise TimeoutError('reply lost')

        with self.assertRaises(TimeoutError):
            upload.send(LostReply())
        expected_bytes = source.read_bytes()
        new_bytes = self.source(source.name, 'Новое тело').read_bytes()
        accessor = self.store.bind(first.first_revision.document)
        peer = accessor.commit(first.first_revision, uuid4().hex, new_bytes, sha256(new_bytes).hexdigest())
        fresh = ReferenceRevisionStore(self.database).bind_project_upload(self.scope)
        self.assertEqual(upload.send(fresh), first)
        self.assertEqual(accessor.history(), (first.first_revision, peer.revision))
        self.assertEqual(accessor.read_version(first.first_revision.version).data, expected_bytes)
        self.assertEqual(accessor.head().data, new_bytes)
        self.assertEqual(first.name, source.name)
        self.assertNotEqual(first.first_revision.document.item, source.name)

    def test_competing_creations_have_one_winner_without_case_or_unicode_alias(self):
        requests = (
            self.sealed('a.fcad', 'Первый', 'Épure.fcad'),
            self.sealed('b.fcad', 'Второй', 'e\u0301PURE.FCAD'),
        )
        gate = Barrier(2, timeout=10)

        def create(entry):
            service = ReferenceRevisionStore(self.database).bind_project_upload(self.scope)
            gate.wait()
            try:
                return entry.send(service)
            except ProjectUploadNameConflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            result = tuple(pool.map(create, requests))
        successful = [i for i, receipt in enumerate(result) if receipt is not None]
        self.assertEqual(len(successful), 1)
        winner, = successful
        version = result[winner].first_revision
        self.assertEqual(self.store.bind(version.document).history(), (version,))
        self.assertEqual(self.store.bind(version.document).head().data, requests[winner].payload)
        reopened = ReferenceRevisionStore(self.database).bind_project_upload(self.scope)
        with self.assertRaises(ProjectUploadNameConflict):
            requests[1 - winner].send(reopened)

    def test_same_name_in_another_project_needs_its_own_approval(self):
        source = self.source()
        upload = seal_project_upload(review_project_upload(self.scope, source))
        service = self.store.bind_project_upload(self.scope)
        first = upload.send(service)
        other = replace(self.scope, project='Проект Б')
        other_capability = self.store.bind_project_upload(other)
        with self.assertRaises(ValueError):
            upload.send(other_capability)
        with self.assertRaises(ValueError):
            other_capability.create(upload)
        with self.assertRaises(ValueError):
            self.store.bind_project_upload(replace(self.scope, provider='another-provider'))
        with self.assertRaises(ValueError):
            upload.send(self.store.bind(first.first_revision.document))
        second = seal_project_upload(review_project_upload(other, source)).send(other_capability)
        self.assertEqual(second.name, first.name)
        self.assertNotEqual(second.first_revision.document, first.first_revision.document)

    def test_operation_cannot_be_reused_with_different_name_or_content(self):
        upload = self.sealed()
        capability = self.store.bind_project_upload(self.scope)
        receipt = upload.send(capability)
        alternative = self.sealed('Другая.fcad', 'Отличается')
        candidates = [
            replace(upload, review=replace(upload.review, name='Другая.fcad')),
            replace(alternative, operation=upload.operation,
                    review=replace(alternative.review, name=upload.review.name)),
            replace(upload, payload=alternative.payload),
        ]
        for candidate in candidates:
            with self.subTest(candidate=candidate.review.name), self.assertRaises(ValueError):
                capability.create(candidate)
        self.assertEqual(upload.send(capability), receipt)
        self.assertEqual(alternative.send(capability).name, 'Другая.fcad')

    def test_receipt_failure_rolls_back_first_revision_and_name(self):
        upload = self.sealed()
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("""CREATE TRIGGER reject_receipt BEFORE INSERT ON project_upload
                          BEGIN SELECT RAISE(ABORT, 'receipt unavailable'); END""")
        service = self.store.bind_project_upload(self.scope)
        with self.assertRaises(sqlite3.IntegrityError):
            upload.send(service)
        with closing(sqlite3.connect(self.database)) as db, db:
            for table in ('head', 'version', 'uploaded_name', 'project_upload'):
                self.assertEqual(db.execute(f'SELECT COUNT(*) FROM {table}').fetchone(), (0,))
            db.execute('DROP TRIGGER reject_receipt')
        receipt = upload.send(service)
        self.assertEqual(self.store.bind(receipt.first_revision.document).history(), (receipt.first_revision,))

    def test_local_change_and_unsafe_names_are_rejected_before_publication(self):
        source = self.source()
        review = review_project_upload(self.scope, source)
        self.source(source.name, 'Другая модель')
        with self.assertRaises(ValueError):
            seal_project_upload(review)
        for name in ('../Запас.fcad', 'LPT1.fcad', '.Скрытый.fcad', 'Архив.f3d'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                review_project_upload(self.scope, source, name)
        with self.assertRaises(ValueError):
            review_project_upload(self.scope, Path(source.name))
        forged = self.root / 'Подделка.fcad'
        forged.write_bytes(b'Not a saved FluentCAD project')
        with self.assertRaises(ValueError):
            review_project_upload(self.scope, forged)

    def test_linked_path_is_not_a_reviewed_local_file(self):
        source = self.source()
        hard = self.root / 'Ссылка.fcad'
        os.link(source, hard)
        with self.assertRaises(ValueError):
            review_project_upload(self.scope, hard)
        with self.assertRaises(ValueError):
            review_project_upload(self.scope, source)
        hard.unlink()
        self.assertEqual(review_project_upload(self.scope, source).source, source)

    def test_client_rejects_mismatched_receipt_even_from_correct_scope(self):
        upload = self.sealed()
        receipt = upload.send(self.store.bind_project_upload(self.scope))

        class WrongReceipt:
            scope = self.scope

            def create(self, sealed):
                return replace(receipt, first_revision=replace(receipt.first_revision, digest='a' * 64))

        with self.assertRaisesRegex(ValueError, 'did not confirm'):
            upload.send(WrongReceipt())
