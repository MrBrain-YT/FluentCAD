"""Durable, explicit post-offline upload intent, independent of a provider.

A transport must implement server-side conditional commit and operation receipts.
A local shared folder or an unconditional upload is not such a transport.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
import sqlite3
from stat import S_ISREG
from typing import Protocol
from uuid import uuid4

from UI.model.named_project_versions import _reviewed_file
from UI.model.offline_project_copy import OfflineWorkspace, _resident_source
from UI.model.offline_shared_revision import GraphDifference, _compare_graphs, _independent_graph
from UI.model.portable_project import MAX_PROJECT_BYTES, _read_local


_STALE = 'The offline workspace changed. Review the saved project again.'
_BUSY = 'This cloud document already has an attempted upload. Resolve it before queuing another.'
_BAD_RECEIPT = 'The cloud service did not confirm the exact requested revision.'
_QUEUE_NAME = '.fluentcad-offline-sync.sqlite3'
_MAX_QUEUED_BYTES = 4 * MAX_PROJECT_BYTES
_DIGEST = re.compile(r'[0-9a-f]{64}', re.ASCII)


def _identifier(value):
    return isinstance(value, str) and 0 < len(value) <= 512 and all(c.isprintable() for c in value)


@dataclass(frozen=True, slots=True)
class CloudDocument:
    provider: str
    project: str
    item: str

    def __post_init__(self):
        if not all(map(_identifier, (self.provider, self.project, self.item))):
            raise ValueError('Choose an exact provider, project and cloud document.')


@dataclass(frozen=True, slots=True)
class CloudRevision:
    document: CloudDocument
    version: str
    digest: str

    def __post_init__(self):
        if (not isinstance(self.document, CloudDocument) or not _identifier(self.version)
                or not isinstance(self.digest, str) or not _DIGEST.fullmatch(self.digest)):
            raise ValueError('Choose an exact cloud revision and its verified file digest.')


@dataclass(frozen=True, slots=True)
class SyncReceipt:
    operation: str
    revision: CloudRevision


class SyncConflict(ValueError):
    """Definitive conditional denial, optionally carrying the competing cloud tip."""

    def __init__(self, message, *, operation=None, actual=None):
        super().__init__(message)
        self.operation, self.actual = operation, actual


class OfflineSyncTransport(Protocol):
    def commit(self, baseline: CloudRevision, operation: str, data: bytes, digest: str) -> SyncReceipt:
        """Atomically compare exact baseline and write; retrying operation returns its original receipt.

        The exact operation ID must be looked up before checking the head so an
        accepted write can be acknowledged even after another edit. On mismatch
        raise SyncConflict. On unavailability or an uncertain result raise an
        exception, do not report a receipt. Do not retry unconditionally.
        """


@dataclass(frozen=True, slots=True)
class SyncJob:
    operation: str
    baseline: CloudRevision
    digest: str
    attempted: bool
    saved_version: str | None
    conflict: CloudRevision | None
    successor: str | None
    checkout_token: str | None

    @property
    def saved(self):
        return None if self.saved_version is None else CloudRevision(self.baseline.document,
                                                                     self.saved_version, self.digest)


@dataclass(frozen=True, slots=True)
class ConflictReview:
    workspace: OfflineWorkspace
    operation: str
    remote: CloudRevision
    local: Path
    local_stamp: tuple
    digest: str
    difference: GraphDifference


class OfflineSyncQueue:
    def __init__(self, workspace):
        if not isinstance(workspace, OfflineWorkspace):
            raise TypeError('An offline workspace is required.')
        self.workspace = workspace

    @contextmanager
    def _transaction(self):
        if not self.workspace.folder.unchanged():
            raise ValueError(_STALE)
        path = self.workspace.path / _QUEUE_NAME
        try:
            entry = path.lstat()
        except FileNotFoundError:
            pass
        else:
            _resident_source(path, entry)
            if not S_ISREG(entry.st_mode) or entry.st_nlink != 1 or path.resolve(strict=True) != path:
                raise ValueError(_STALE)
        # DELETE journal keeps queue and recovery on the selected local filesystem.
        db = sqlite3.connect(path)
        try:
            db.execute('PRAGMA journal_mode=DELETE')
            db.execute('PRAGMA synchronous=FULL')
            db.execute('BEGIN IMMEDIATE')
            db.execute('''CREATE TABLE IF NOT EXISTS job (
                operation TEXT PRIMARY KEY NOT NULL,
                provider TEXT NOT NULL, project TEXT NOT NULL, item TEXT NOT NULL,
                baseline_version TEXT NOT NULL, baseline_digest TEXT NOT NULL,
                digest TEXT NOT NULL, attempted INTEGER NOT NULL DEFAULT 0,
                saved_version TEXT, data BLOB,
                conflict_version TEXT, conflict_digest TEXT, successor TEXT, checkout_token TEXT
            )''')
            columns = {record[1] for record in db.execute('PRAGMA table_info(job)')}
            if 'successor' not in columns:
                for column in ('conflict_version', 'conflict_digest', 'successor'):
                    db.execute(f'ALTER TABLE job ADD COLUMN {column} TEXT')
                db.execute('DROP INDEX IF EXISTS pending')
            if 'checkout_token' not in columns:
                db.execute('ALTER TABLE job ADD COLUMN checkout_token TEXT')
            db.execute('''CREATE UNIQUE INDEX IF NOT EXISTS active_upload
                ON job(provider, project, item) WHERE saved_version IS NULL AND successor IS NULL''')
            yield db
            if not self.workspace.folder.unchanged():
                raise ValueError(_STALE)
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _load(db, operation):
        row = db.execute('''SELECT provider, project, item, baseline_version, baseline_digest,
                                   digest, attempted, saved_version, conflict_version, conflict_digest, successor, checkout_token
                            FROM job WHERE operation=?''', (operation,)).fetchone()
        if row is None:
            raise ValueError('Choose a reviewed offline upload.')
        document = CloudDocument(*row[:3])
        competing = CloudRevision(document, *row[8:10]) if row[8] is not None else None
        return SyncJob(operation, CloudRevision(document, *row[3:5]), row[5], bool(row[6]), row[7],
                       competing, row[10], row[11])

    def _seal(self, local, baseline, original, expected=None):
        if (not isinstance(baseline, CloudRevision) or type(original) is not bytes
                or not 0 < len(original) <= MAX_PROJECT_BYTES
                or sha256(original).hexdigest() != baseline.digest):
            raise ValueError('The retained copy does not match the recorded cloud baseline.')
        path = self.workspace.project_path(Path(local))
        if path.parent != self.workspace.path:
            raise ValueError('Cloud sync needs an independent project with no linked package.')
        data, stamp = _read_local(path, MAX_PROJECT_BYTES, expected[0] if expected is not None else None)
        digest = sha256(data).hexdigest()
        if expected is not None and digest != expected[1]:
            raise ValueError(_STALE)
        if digest == baseline.digest:
            raise ValueError('The saved project already matches the recorded cloud revision.')
        difference = _compare_graphs(_independent_graph(data), _independent_graph(original))
        return path, stamp, data, digest, difference

    @staticmethod
    def _insert(db, operation, baseline, digest, data, checkout_token=None):
        size, = db.execute('SELECT COALESCE(SUM(length(data)), 0) FROM job WHERE data IS NOT NULL').fetchone()
        if size + len(data) > _MAX_QUEUED_BYTES:
            raise ValueError('Finish queued offline uploads before retaining another saved project.')
        document = baseline.document
        db.execute('''INSERT INTO job(operation, provider, project, item,
                                      baseline_version, baseline_digest, digest, data, checkout_token)
                      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                   (operation, document.provider, document.project, document.item, baseline.version,
                    baseline.digest, digest, data, checkout_token))

    @staticmethod
    def _verify_checkout(db, checkout_token, path, baseline):
        fields = db.execute('''SELECT name, provider, project, item, version, digest, last_operation FROM checkout WHERE token=?''',
                            (checkout_token,)).fetchone()
        doc = baseline.document
        if fields is None or fields[:6] != (path.name, doc.provider, doc.project, doc.item, baseline.version, baseline.digest):
            raise ValueError(_STALE)
        if db.execute('''SELECT 1 FROM job WHERE checkout_token=? AND saved_version IS NOT NULL
                         AND rowid > COALESCE((SELECT rowid FROM job WHERE operation=?), 0)''',
                      (checkout_token, fields[6])).fetchone():
            raise ValueError('Record the acknowledged cloud version before queuing another edit.')

    def stage(self, local, baseline, original, *, current=lambda: True, expected=None, checkout_token=None):
        """Seal one saved independent project against the bytes read at offline checkout."""
        if not current():
            raise ValueError(_STALE)
        path, stamp, data, digest, _ = self._seal(local, baseline, original, expected)
        document = baseline.document
        destination = document.provider, document.project, document.item
        operation = uuid4().hex
        with _reviewed_file(path, stamp), self._transaction() as db:
            if not current():
                raise ValueError(_STALE)
            if checkout_token is not None:
                self._verify_checkout(db, checkout_token, path, baseline)
            existing = db.execute('''SELECT operation FROM job
                WHERE provider=? AND project=? AND item=? AND saved_version IS NULL AND successor IS NULL''', destination).fetchone()
            if existing is not None:
                pending = self._load(db, existing[0])
                if pending.checkout_token != checkout_token:
                    raise ValueError('This cloud document has an upload owned by another checkout.')
                if pending.baseline == baseline and pending.digest == digest:
                    return pending
                if pending.attempted:
                    raise ValueError(_BUSY)
                if pending.baseline != baseline:
                    raise ValueError('Queue the new cloud baseline only after reviewing the pending revision.')
                db.execute('UPDATE job SET successor=? WHERE successor=?', (operation, pending.operation))
                db.execute('DELETE FROM job WHERE operation=?', (pending.operation,))
            self._insert(db, operation, baseline, digest, data, checkout_token)
            return self._load(db, operation)

    def review_conflict(self, operation, local, actual, remote_data, *, current=lambda: True):
        """Review a saved resolution against the exact recorded competing tip."""
        if not current():
            raise ValueError(_STALE)
        job = self.job(operation)
        if job.conflict is None or job.conflict != actual or job.successor is not None or job.saved is not None:
            raise ValueError('Select the recorded competing cloud revision before resolving the upload.')
        path, stamp, _, digest, difference = self._seal(local, actual, remote_data)
        with _reviewed_file(path, stamp):
            if not current() or self.job(operation) != job:
                raise ValueError(_STALE)
        return ConflictReview(self.workspace, operation, actual, path, stamp, digest, difference)

    def resolve(self, review, *, current=lambda: True):
        """Explicitly queue reviewed bytes with a new operation; never publish here."""
        if not isinstance(review, ConflictReview) or review.workspace != self.workspace or not current():
            raise ValueError(_STALE)
        data, _ = _read_local(self.workspace.project_path(review.local), MAX_PROJECT_BYTES, review.local_stamp)
        if sha256(data).hexdigest() != review.digest:
            raise ValueError(_STALE)
        with _reviewed_file(review.local, review.local_stamp), self._transaction() as db:
            prior = self._load(db, review.operation)
            if (not current() or prior.saved is not None or prior.successor is not None
                    or prior.conflict != review.remote):
                raise ValueError(_STALE)
            if prior.checkout_token is not None:
                saved_name = db.execute('SELECT name FROM checkout WHERE token=?',
                                        (prior.checkout_token,)).fetchone()
                if review.local.parent != self.workspace.path or saved_name != (review.local.name,):
                    raise ValueError('Review the resolution saved in the selected checkout.')
            operation = uuid4().hex
            db.execute('UPDATE job SET successor=? WHERE operation=?', (operation, review.operation))
            self._insert(db, operation, review.remote, review.digest, data, prior.checkout_token)
            return self._load(db, operation)

    def retained_bytes(self, operation):
        """Read an unconfirmed sealed version without opening or saving the active document."""
        with self._transaction() as db:
            job = self._load(db, operation)
            data, = db.execute('SELECT data FROM job WHERE operation=?', (operation,)).fetchone()
            if type(data) is not bytes or sha256(data).hexdigest() != job.digest:
                raise ValueError('There is no verified retained copy for this upload.')
            return data

    def job(self, operation):
        with self._transaction() as db:
            return self._load(db, operation)

    def push(self, operation, transport: OfflineSyncTransport, *, current=lambda: True):
        """Try the exact sealed upload, or return the already recorded cloud receipt."""
        with self._transaction() as db:
            job = self._load(db, operation)
            if job.saved is not None:
                return SyncReceipt(operation, job.saved)
            if job.successor is not None:
                raise ValueError('This upload has a separately reviewed successor.')
            if job.conflict is not None:
                raise SyncConflict('Review the competing cloud revision before retrying.',
                                   operation=operation, actual=job.conflict)
            if not current():
                raise ValueError(_STALE)
            data, = db.execute('SELECT data FROM job WHERE operation=?', (operation,)).fetchone()
            if type(data) is not bytes or sha256(data).hexdigest() != job.digest:
                raise ValueError('The stored offline upload bytes changed. No cloud write was made.')
            db.execute('UPDATE job SET attempted=1 WHERE operation=?', (operation,))
        if not current() or not self.workspace.folder.unchanged():
            raise ValueError(_STALE)
        try:
            receipt = transport.commit(job.baseline, operation, data, job.digest)
        except SyncConflict as error:
            actual = error.actual
            if (error.operation == operation and isinstance(actual, CloudRevision)
                    and actual.document == job.baseline.document and actual.version != job.baseline.version):
                with self._transaction() as db:
                    stored = self._load(db, operation)
                    if stored.saved is None and stored.successor is None and stored.conflict is None:
                        db.execute('UPDATE job SET conflict_version=?, conflict_digest=? WHERE operation=?',
                                   (actual.version, actual.digest, operation))
            raise
        if (not isinstance(receipt, SyncReceipt) or receipt.operation != operation
                or not isinstance(receipt.revision, CloudRevision) or receipt.revision.document != job.baseline.document
                or receipt.revision.digest != job.digest or receipt.revision.version == job.baseline.version):
            raise ValueError(_BAD_RECEIPT)
        with self._transaction() as db:
            stored = self._load(db, operation)
            if (stored.conflict is not None or stored.successor is not None
                    or (stored.saved is not None and stored.saved != receipt.revision)):
                raise ValueError(_BAD_RECEIPT)
            db.execute('UPDATE job SET saved_version=?, data=NULL WHERE operation=?',
                       (receipt.revision.version, operation))
        return receipt
