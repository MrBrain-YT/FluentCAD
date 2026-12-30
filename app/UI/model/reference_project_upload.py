"""Explicit new-item upload intent for the local reference provider."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
from unicodedata import normalize
from uuid import uuid4

from UI.model.offline_shared_revision import _independent_graph
from UI.model.offline_sync_queue import CloudRevision, _identifier
from UI.model.portable_project import MAX_PROJECT_BYTES, _read_local, _safe_basename


_UPLOAD_OPERATION = re.compile(r'[0-9a-f]{32}', re.ASCII)


def upload_name_key(name):
    _safe_basename(name)
    if name.startswith('.'):
        raise ValueError('Choose a visible project filename.')
    return normalize('NFC', normalize('NFC', name).casefold())


@dataclass(frozen=True, slots=True)
class ProjectUploadScope:
    provider: str
    project: str

    def __post_init__(self):
        if not (_identifier(self.provider) and _identifier(self.project)):
            raise ValueError('Select an exact provider and destination project.')


@dataclass(frozen=True, slots=True)
class ProjectUploadReview:
    scope: ProjectUploadScope
    name: str
    source: Path
    stamp: tuple
    digest: str
    size: int


@dataclass(frozen=True, slots=True)
class ProjectUploadReceipt:
    operation: str
    scope: ProjectUploadScope
    name: str
    first_revision: CloudRevision


class ProjectUploadNameConflict(ValueError):
    """The selected name is already in use; no revision was overwritten."""


@dataclass(frozen=True, slots=True)
class SealedProjectUpload:
    review: ProjectUploadReview
    operation: str
    payload: bytes

    def send(self, transport):
        if getattr(transport, 'scope', None) != self.review.scope:
            raise ValueError('The upload is approved only for the reviewed project.')
        receipt = transport.create(self)
        if not isinstance(receipt, ProjectUploadReceipt):
            raise ValueError('The provider did not return a new-item receipt.')
        revision = receipt.first_revision
        if (receipt.operation != self.operation or receipt.scope != self.review.scope
                or receipt.name != self.review.name or not isinstance(revision, CloudRevision)
                or revision.document.provider != self.review.scope.provider
                or revision.document.project != self.review.scope.project
                or revision.digest != self.review.digest):
            raise ValueError('The provider did not confirm the reviewed new item.')
        return receipt


def review_project_upload(scope, source, name=None):
    if not isinstance(scope, ProjectUploadScope):
        raise ValueError('Select the project to receive the new file.')
    name = Path(source).name if name is None else name
    upload_name_key(name)
    _safe_basename(Path(source).name)
    data, stamp = _read_local(source, MAX_PROJECT_BYTES)
    _independent_graph(data)
    return ProjectUploadReview(scope, name, Path(source), stamp, sha256(data).hexdigest(), len(data))


def seal_project_upload(review):
    """After confirmation, pin reviewed bytes; retries never reread the local file."""
    if not isinstance(review, ProjectUploadReview):
        raise ValueError('Review the exact file and project before confirming.')
    data, _ = _read_local(review.source, MAX_PROJECT_BYTES, review.stamp)
    if len(data) != review.size or sha256(data).hexdigest() != review.digest:
        raise ValueError('The selected file changed after review.')
    return SealedProjectUpload(review, uuid4().hex, data)
