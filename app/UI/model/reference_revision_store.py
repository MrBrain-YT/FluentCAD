"""Transactional reference provider for FluentCAD revisions.

The database is local to a trusted service process. This module is not a
network server or a deployed cloud, and is not an Autodesk APS adapter.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
import sqlite3
from stat import S_ISREG
from uuid import uuid4

from UI.model.offline_shared_revision import _independent_graph
from UI.model.offline_sync_queue import CloudDocument, CloudRevision, SyncConflict, SyncReceipt
from UI.model.portable_project import MAX_PROJECT_BYTES
from UI.model.reference_project_upload import (
    ProjectUploadNameConflict, ProjectUploadReceipt, ProjectUploadReview, ProjectUploadScope,
    SealedProjectUpload, _UPLOAD_OPERATION, upload_name_key,
)


_OPERATION = re.compile(r'[0-9a-f]{32}', re.ASCII)


@dataclass(frozen=True, slots=True)
class RevisionRecord:
    revision: CloudRevision
    data: bytes


class ReferenceRevisionStore:
    """Immutable versions and CAS decision/receipt in one server transaction."""

    def __init__(self, path):
        self.path = Path(path)
        if not self.path.is_absolute() or self.path.parent.resolve(strict=True) != self.path.parent:
            raise ValueError('Choose an absolute local path for the reference revision database.')
        with self._transaction() as db:
            db.execute('CREATE TABLE IF NOT EXISTS instance (only INTEGER PRIMARY KEY CHECK(only=1), id TEXT NOT NULL)')
            db.execute('INSERT OR IGNORE INTO instance VALUES (1, ?)', ('fluentcad-reference:' + uuid4().hex,))
            self.provider, = db.execute('SELECT id FROM instance WHERE only=1').fetchone()
            db.execute('''CREATE TABLE IF NOT EXISTS version (
                version TEXT PRIMARY KEY NOT NULL, project TEXT NOT NULL, item TEXT NOT NULL,
                digest TEXT NOT NULL, data BLOB NOT NULL
            )''')
            db.execute('''CREATE TABLE IF NOT EXISTS head (
                project TEXT NOT NULL, item TEXT NOT NULL,
                version TEXT NOT NULL REFERENCES version(version), PRIMARY KEY(project, item)
            )''')
            db.execute('''CREATE TABLE IF NOT EXISTS attempt (
                operation TEXT PRIMARY KEY NOT NULL, project TEXT NOT NULL, item TEXT NOT NULL,
                expected_version TEXT NOT NULL, expected_digest TEXT NOT NULL, submitted_digest TEXT NOT NULL,
                result TEXT NOT NULL REFERENCES version(version),
                accepted INTEGER NOT NULL CHECK(accepted IN (0, 1))
            )''')

            db.execute('''CREATE TABLE IF NOT EXISTS uploaded_name (
                project TEXT NOT NULL, name_key TEXT NOT NULL, item TEXT NOT NULL,
                PRIMARY KEY(project, name_key), UNIQUE(project, item),
                FOREIGN KEY(project, item) REFERENCES head(project, item)
            )''')
            db.execute('''CREATE TABLE IF NOT EXISTS project_upload (
                operation TEXT PRIMARY KEY NOT NULL, project TEXT NOT NULL, name TEXT NOT NULL,
                digest TEXT NOT NULL, item TEXT, first_version TEXT REFERENCES version(version),
                CHECK((item IS NULL) = (first_version IS NULL))
            )''')

    @contextmanager
    def _transaction(self, *, write=True):
        # The path is trusted local server configuration, never a request parameter.
        if self.path.is_symlink() or self.path.parent.resolve(strict=True) != self.path.parent:
            raise ValueError('The reference revision database path changed.')
        try:
            status = self.path.lstat()
        except FileNotFoundError:
            pass
        else:
            if not S_ISREG(status.st_mode) or status.st_nlink != 1:
                raise ValueError('The revision database must be a regular local file.')
        existing = hasattr(self, 'provider')
        db = sqlite3.connect(self.path.as_uri() + '?mode=rw' if existing else self.path,
                             timeout=10, uri=existing)
        try:
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('PRAGMA synchronous=FULL')
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            if hasattr(self, 'provider'):
                instance = db.execute('SELECT id FROM instance WHERE only=1').fetchone()
                if instance != (self.provider,):
                    raise ValueError('The selected reference revision store changed.')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _scope(self, document):
        if not isinstance(document, CloudDocument) or document.provider != self.provider:
            raise ValueError('The reviewed document belongs to a different revision store.')
        return document.project, document.item

    def _revision(self, db, document, version):
        entry = db.execute('SELECT digest FROM version WHERE version=? AND project=? AND item=?',
                           (version, *self._scope(document))).fetchone()
        if entry is None:
            raise ValueError('The requested version is not in this project and document.')
        return CloudRevision(document, version, entry[0])

    def _head(self, db, document):
        row = db.execute('SELECT version FROM head WHERE project=? AND item=?', self._scope(document)).fetchone()
        if row is None:
            raise ValueError('No such document in the selected project.')
        return self._revision(db, document, row[0])

    @staticmethod
    def _digest(data):
        if type(data) is not bytes or not 0 < len(data) <= MAX_PROJECT_BYTES:
            raise ValueError('The revision payload must be a nonempty bounded file.')
        return sha256(data).hexdigest()

    def _append(self, db, document, data, digest):
        scope = self._scope(document)
        version = uuid4().hex
        db.execute('INSERT INTO version(version, project, item, digest, data) VALUES (?, ?, ?, ?, ?)',
                   (version, *scope, digest, data))
        db.execute('''INSERT INTO head(project, item, version) VALUES (?, ?, ?)
                      ON CONFLICT(project, item) DO UPDATE SET version=excluded.version''', (*scope, version))
        return CloudRevision(document, version, digest)

    def create_document(self, project, item, data):
        """Create a new server-side item only; never replace by display name."""
        document = CloudDocument(self.provider, project, item)
        digest = self._digest(data)
        with self._transaction() as db:
            existing = db.execute('SELECT 1 FROM head WHERE project=? AND item=?', self._scope(document)).fetchone()
            if existing is not None:
                raise FileExistsError('This document already exists in the selected project.')
            return self._append(db, document, data, digest)

    def bind(self, document):
        """Bind transport to one document. An outer service must authorize that scope."""
        self._scope(document)
        return BoundRevisionTransport(self, document)

    def bind_project_upload(self, scope):
        """Only an authorized project-level caller should receive this local capability."""
        if not isinstance(scope, ProjectUploadScope) or scope.provider != self.provider:
            raise ValueError('The selected project belongs to a different revision store.')
        return BoundProjectUpload(self, scope)

    def _create_uploaded_item(self, scope, operation, name, data, digest):
        if (scope.provider != self.provider or not isinstance(operation, str)
                or not _UPLOAD_OPERATION.fullmatch(operation)):
            raise ValueError('Use the exact new-item approval for this project.')
        key = upload_name_key(name)
        if self._digest(data) != digest:
            raise ValueError('The submitted bytes do not match the reviewed file.')
        _independent_graph(data)
        request = (scope.project, name, digest)
        with self._transaction() as db:
            prior = db.execute('''SELECT project, name, digest, item, first_version
                                  FROM project_upload WHERE operation=?''', (operation,)).fetchone()
            if prior is not None:
                if prior[:3] != request:
                    raise ValueError('That operation belongs to a different new-item request.')
                item, first = prior[3:]
            else:
                taken = db.execute('SELECT 1 FROM uploaded_name WHERE project=? AND name_key=?',
                                   (scope.project, key)).fetchone()
                item, first = None, None
                if taken is None:
                    item = 'item:' + uuid4().hex
                    document = CloudDocument(self.provider, scope.project, item)
                    if db.execute('SELECT 1 FROM head WHERE project=? AND item=?', self._scope(document)).fetchone():
                        raise ValueError('The generated item identifier already exists.')
                    first = self._append(db, document, data, digest).version
                    db.execute('INSERT INTO uploaded_name VALUES (?, ?, ?)', (scope.project, key, item))
                db.execute('INSERT INTO project_upload VALUES (?, ?, ?, ?, ?, ?)',
                           (operation, *request, item, first))
            revision = self._revision(db, CloudDocument(self.provider, scope.project, item), first) if item else None
        if revision is None:
            raise ProjectUploadNameConflict('This name is already in use in the selected project.')
        return ProjectUploadReceipt(operation, scope, name, revision)

    def _read(self, document, version=None):
        with self._transaction(write=False) as db:
            revision = self._head(db, document) if version is None else self._revision(db, document, version)
            data, = db.execute('SELECT data FROM version WHERE version=?', (revision.version,)).fetchone()
            if self._digest(data) != revision.digest:
                raise ValueError('The stored version bytes do not match the recorded digest.')
        return RevisionRecord(revision, data)

    def _history(self, document):
        with self._transaction(write=False) as db:
            self._head(db, document)
            return tuple(CloudRevision(document, version, digest) for version, digest in db.execute(
                'SELECT version, digest FROM version WHERE project=? AND item=? ORDER BY rowid',
                self._scope(document)))

    def _commit(self, baseline, operation, data, digest):
        document = baseline.document
        scope = self._scope(document)
        if not isinstance(operation, str) or not _OPERATION.fullmatch(operation):
            raise ValueError('Use the exact queued operation ID.')
        if self._digest(data) != digest:
            raise ValueError('The submitted bytes do not match the queued digest.')
        request = (*scope, baseline.version, baseline.digest, digest)
        with self._transaction() as db:
            earlier = db.execute('''SELECT project, item, expected_version, expected_digest,
                                           submitted_digest, result, accepted FROM attempt WHERE operation=?''',
                                 (operation,)).fetchone()
            if earlier is not None:
                if earlier[:5] != request:
                    raise ValueError('That operation ID belongs to a different revision request.')
                result = self._revision(db, document, earlier[5])
                accepted = bool(earlier[6])
            else:
                if self._revision(db, document, baseline.version) != baseline:
                    raise ValueError('The baseline digest does not match the stored revision.')
                current = self._head(db, document)
                # Compare the version and content, not merely a display name or a prior GET.
                accepted = current == baseline
                result = self._append(db, document, data, digest) if accepted else current
                db.execute('''INSERT INTO attempt(operation, project, item, expected_version, expected_digest,
                                                  submitted_digest, result, accepted) VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                           (operation, *request, result.version, int(accepted)))
        if not accepted:
            raise SyncConflict('The reviewed version no longer matches the reference service.',
                               operation=operation, actual=result)
        return SyncReceipt(operation, result)


@dataclass(frozen=True, slots=True)
class BoundRevisionTransport:
    store: ReferenceRevisionStore
    document: CloudDocument

    def head(self):
        return self.store._read(self.document)

    def read_version(self, version):
        return self.store._read(self.document, version)

    def history(self):
        return self.store._history(self.document)

    def commit(self, baseline, operation, data, digest):
        if not isinstance(baseline, CloudRevision) or baseline.document != self.document:
            raise ValueError('This transport is bound to another project or document.')
        return self.store._commit(baseline, operation, data, digest)


@dataclass(frozen=True, slots=True)
class BoundProjectUpload:
    store: ReferenceRevisionStore
    scope: ProjectUploadScope

    def create(self, sealed):
        if (not isinstance(sealed, SealedProjectUpload)
                or not isinstance(sealed.review, ProjectUploadReview)
                or sealed.review.scope != self.scope or type(sealed.payload) is not bytes
                or len(sealed.payload) != sealed.review.size):
            raise ValueError('Use the exact new-item approval for this project.')
        return self.submit(sealed.operation, sealed.review.name, sealed.payload, sealed.review.digest)

    def submit(self, operation, name, data, digest):
        return self.store._create_uploaded_item(self.scope, operation, name, data, digest)
