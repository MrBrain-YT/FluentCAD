"""Retain one verified cloud baseline and create an independent editable FCAD file."""
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import sqlite3
from stat import S_ISREG
from tempfile import TemporaryDirectory
from uuid import uuid4

from UI.model.named_project_versions import _reviewed_file
from UI.model.offline_project_copy import OfflineWorkspace, _resident_source
from UI.model.offline_shared_revision import GraphDifference, _compare_graphs, _independent_graph
from UI.model.offline_sync_queue import CloudDocument, CloudRevision, OfflineSyncQueue, SyncJob, SyncReceipt, _QUEUE_NAME
from UI.model.portable_project import MAX_PROJECT_BYTES, _read_local, _safe_basename
from UI.model.reference_revision_store import RevisionRecord
from UI.model.shared_project_folder import MAX_LIST


_STALE = 'The offline checkout changed. Review the saved edit again.'
_MISSING = 'This local file has no registered cloud checkout.'
_MAX_BASELINES = 4 * MAX_PROJECT_BYTES


@dataclass(frozen=True, slots=True)
class Checkout:
    token: str
    local: Path
    baseline: CloudRevision


@dataclass(frozen=True, slots=True)
class CheckoutReview:
    workspace: OfflineWorkspace
    checkout: Checkout
    local_stamp: tuple
    digest: str
    difference: GraphDifference


@dataclass(frozen=True, slots=True)
class CheckoutStatus:
    checkout: Checkout
    state: str
    job: SyncJob | None = None


class CloudOfflineCheckouts:
    def __init__(self, workspace):
        self.queue = OfflineSyncQueue(workspace)
        self.workspace = workspace

    @staticmethod
    def _create_table(db):
        db.execute('''CREATE TABLE IF NOT EXISTS checkout (
            token TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL, lookup TEXT NOT NULL UNIQUE,
            provider TEXT NOT NULL, project TEXT NOT NULL, item TEXT NOT NULL,
            version TEXT NOT NULL, digest TEXT NOT NULL, original BLOB NOT NULL, last_operation TEXT
        )''')
        if 'last_operation' not in {record[1] for record in db.execute('PRAGMA table_info(checkout)')}:
            db.execute('ALTER TABLE checkout ADD COLUMN last_operation TEXT')

    def _local_target(self, name):
        _safe_basename(name)
        return self.workspace.save_target(self.workspace.path / name)

    def _unused_name(self, target):
        for count, item in enumerate(self.workspace.path.iterdir()):
            if count >= MAX_LIST:
                raise ValueError('The selected folder exceeds the 5,000-entry project list limit.')
            if item.name.casefold() == target.name.casefold():
                raise FileExistsError('An offline project with that name already exists.')

    def retain(self, record, name, *, current=lambda: True):
        """Keep exact downloaded bytes without replacing existing projects or cloud files."""
        if (not isinstance(record, RevisionRecord) or not isinstance(record.revision, CloudRevision)
                or type(record.data) is not bytes or not 0 < len(record.data) <= MAX_PROJECT_BYTES
                or sha256(record.data).hexdigest() != record.revision.digest):
            raise ValueError('The downloaded file does not match the reviewed cloud revision.')
        if not current():
            raise ValueError(_STALE)
        _independent_graph(record.data)  # Reject linked packages and invalid history for this first slice.
        target = self._local_target(name)
        key = target.name.casefold()
        identity = uuid4().hex
        baseline = record.revision
        with TemporaryDirectory(prefix='.fcad-checkout-', dir=self.workspace.path) as work:
            staged = Path(work) / 'version'
            with staged.open('xb') as handle:
                handle.write(record.data)
                handle.flush()
                os.fsync(handle.fileno())
            with self.queue._transaction() as db:
                self._create_table(db)
                if db.execute('SELECT 1 FROM checkout WHERE lookup=?', (key,)).fetchone():
                    raise FileExistsError('That local checkout name is already bound to a cloud document.')
                size, = db.execute('SELECT COALESCE(SUM(length(original)), 0) FROM checkout').fetchone()
                if size + len(record.data) > _MAX_BASELINES:
                    raise ValueError('The offline checkout baseline limit is reached.')
                if not current() or not self.workspace.folder.unchanged():
                    raise ValueError(_STALE)
                self._unused_name(target)
                doc = baseline.document
                db.execute('''INSERT INTO checkout(token, name, lookup, provider, project, item, version,
                                                    digest, original) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                           (identity, target.name, key, doc.provider, doc.project, doc.item,
                            baseline.version, baseline.digest, record.data))
                # Atomic no-replacement file publication. If the process crashes before the DB
                # transaction commits, the editable file can remain, but has no sync capability.
                os.link(staged, target, follow_symlinks=False)
        return Checkout(identity, target, baseline)

    def _bound(self, local):
        path = self.workspace.project_path(Path(local))
        if path.parent != self.workspace.path:
            raise ValueError(_MISSING)
        with self.queue._transaction() as db:
            self._create_table(db)
            row = db.execute('''SELECT token, provider, project, item, version, digest, original
                                FROM checkout WHERE lookup=? AND name=?''',
                             (path.name.casefold(), path.name)).fetchone()
            if row is None:
                raise ValueError(_MISSING)
        baseline = CloudRevision(CloudDocument(*row[1:4]), *row[4:6])
        original = row[6]
        if type(original) is not bytes or sha256(original).hexdigest() != baseline.digest:
            raise ValueError('The retained cloud baseline bytes changed.')
        return Checkout(row[0], path, baseline), original

    def status(self, local):
        """Inspect only metadata for a saved checkout, without creating an offline database."""
        path = self.workspace.project_path(Path(local))
        if path.parent != self.workspace.path or not self.workspace.folder.unchanged():
            return None
        queue_file = self.workspace.path / _QUEUE_NAME
        try:
            entry = queue_file.lstat()
        except FileNotFoundError:
            return None
        _resident_source(queue_file, entry)
        if not S_ISREG(entry.st_mode) or entry.st_nlink != 1 or queue_file.resolve(strict=True) != queue_file:
            raise ValueError(_STALE)
        with closing(sqlite3.connect(queue_file.as_uri() + '?mode=ro', uri=True, timeout=.25)) as db:
            db.execute('BEGIN')
            columns = {record[1] for record in db.execute('PRAGMA table_info(checkout)')}
            if not columns:
                return None
            last = 'last_operation' if 'last_operation' in columns else 'NULL'
            row = db.execute(f'''SELECT token, provider, project, item, version, digest, {last}
                                FROM checkout WHERE lookup=? AND name=?''',
                             (path.name.casefold(), path.name)).fetchone()
            if row is None:
                return None
            baseline = CloudRevision(CloudDocument(*row[1:4]), *row[4:6])
            checkout = Checkout(row[0], path, baseline)
            if 'checkout_token' not in {record[1] for record in db.execute('PRAGMA table_info(job)')}:
                return CheckoutStatus(checkout, 'idle')
            pending = db.execute('''SELECT operation, checkout_token FROM job
                                    WHERE provider=? AND project=? AND item=? AND successor IS NULL AND
                                    (saved_version IS NULL OR (checkout_token=? AND
                                     rowid>COALESCE((SELECT rowid FROM job WHERE operation=?), 0)))
                                    ORDER BY saved_version IS NULL, rowid DESC LIMIT 1''',
                                 (*row[1:4], checkout.token, row[6])).fetchone()
            if pending is None:
                return CheckoutStatus(checkout, 'synced' if row[6] is not None else 'idle')
            if pending[1] != checkout.token:
                return CheckoutStatus(checkout, 'other')
            job = self.queue._load(db, pending[0])
            state = ('acknowledge' if job.saved is not None else 'conflict' if job.conflict is not None
                     else 'uncertain' if job.attempted else 'ready')
            return CheckoutStatus(checkout, state, job)

    def review(self, local, *, current=lambda: True):
        """Preview a saved edit using the offline checkout origin, never the current remote head."""
        if not current():
            raise ValueError(_STALE)
        checkout, original = self._bound(local)
        data, stamp = _read_local(checkout.local, MAX_PROJECT_BYTES)
        digest = sha256(data).hexdigest()
        if digest == checkout.baseline.digest:
            raise ValueError('The saved project already matches the recorded cloud revision.')
        difference = _compare_graphs(_independent_graph(data), _independent_graph(original))
        with _reviewed_file(checkout.local, stamp):
            if not current() or not self.workspace.folder.unchanged():
                raise ValueError(_STALE)
        return CheckoutReview(self.workspace, checkout, stamp, digest, difference)

    def prepare_upload(self, review, *, current=lambda: True):
        """Seal the reviewed saved file into the queue; this never contacts a service."""
        if not isinstance(review, CheckoutReview) or review.workspace != self.workspace or not current():
            raise ValueError(_STALE)
        checkout, original = self._bound(review.checkout.local)
        if checkout != review.checkout:
            raise ValueError(_STALE)
        return self.queue.stage(checkout.local, checkout.baseline, original, current=current,
                                expected=(review.local_stamp, review.digest), checkout_token=checkout.token)

    def checkout(self, local):
        """Return the persisted cloud origin of a selected local file."""
        return self._bound(local)[0]

    def acknowledge(self, checkout, receipt, record, *, current=lambda: True):
        """Advance only to the exact acknowledged bytes, leaving newer local saves untouched."""
        if (not isinstance(checkout, Checkout) or not isinstance(receipt, SyncReceipt)
                or not isinstance(record, RevisionRecord) or not isinstance(receipt.revision, CloudRevision)
                or record.revision != receipt.revision or type(record.data) is not bytes
                or not 0 < len(record.data) <= MAX_PROJECT_BYTES
                or sha256(record.data).hexdigest() != receipt.revision.digest
                or receipt.revision.document != checkout.baseline.document or not current()):
            raise ValueError('The exact acknowledged cloud version is required to advance this checkout.')
        path = self.workspace.project_path(checkout.local)
        if path != checkout.local or path.parent != self.workspace.path:
            raise ValueError(_STALE)
        received = receipt.revision
        with self.queue._transaction() as db:
            self._create_table(db)
            tip = self.queue._load(db, receipt.operation)
            if tip.saved != received or tip.checkout_token != checkout.token or not current():
                raise ValueError('This receipt is not a recorded upload for the selected checkout.')
            state = db.execute('SELECT name, version, digest, last_operation FROM checkout WHERE token=?',
                               (checkout.token,)).fetchone()
            if state == (path.name, received.version, received.digest, receipt.operation):
                return Checkout(checkout.token, path, received)
            if state is None or state[:3] != (path.name, checkout.baseline.version, checkout.baseline.digest):
                raise ValueError(_STALE)
            first = tip
            seen = set()
            while first.baseline != checkout.baseline:
                if first.operation in seen or len(seen) >= 512:
                    raise ValueError('The uploaded version has no reviewed path from this checkout.')
                seen.add(first.operation)
                rows = db.execute('SELECT operation FROM job WHERE checkout_token=? AND successor=? LIMIT 2',
                                  (checkout.token, first.operation)).fetchall()
                if len(rows) != 1:
                    raise ValueError('The uploaded version has no reviewed path from this checkout.')
                first = self.queue._load(db, rows[0][0])
            total, = db.execute('SELECT COALESCE(SUM(length(original)), 0) FROM checkout WHERE token<>?',
                                (checkout.token,)).fetchone()
            if total + len(record.data) > _MAX_BASELINES:
                raise ValueError('The offline checkout baseline limit is reached.')
            db.execute('''UPDATE checkout SET version=?, digest=?, original=?, last_operation=?
                          WHERE token=?''', (received.version, received.digest, record.data, receipt.operation,
                                             checkout.token))
        return Checkout(checkout.token, path, received)

    def changed_since_acknowledgement(self, checkout):
        current, _ = self._bound(checkout.local)
        if current != checkout:
            raise ValueError(_STALE)
        data, _ = _read_local(checkout.local, MAX_PROJECT_BYTES)
        return sha256(data).hexdigest() != checkout.baseline.digest

    def send_reviewed(self, selected, transport):
        """Use only the original sealed operation and immutable destination selected by the caller."""
        if (not isinstance(selected, CheckoutStatus) or selected.job is None
                or selected.state not in ('ready', 'uncertain', 'acknowledge')
                or getattr(transport, 'document', None) != selected.checkout.baseline.document
                or self.status(selected.checkout.local) != selected):
            raise ValueError(_STALE)
        if selected.state == 'acknowledge':
            # Recovery fetches the acknowledged historical revision, never writes again.
            receipt = SyncReceipt(selected.job.operation, selected.job.saved)
        else:
            receipt = self.queue.push(selected.job.operation, transport)
        returned = transport.read_version(receipt.revision.version)
        return self.acknowledge(selected.checkout, receipt, returned)
