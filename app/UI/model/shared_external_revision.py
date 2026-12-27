"""Immutable evidence captured when a shared-folder external import is reviewed."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from unicodedata import category

from UI.model.named_project_versions import _reviewed_file
from UI.model.portable_project import _read_local
from UI.model.shared_project_folder import SharedProjectFolder, save_shared_snapshot


@dataclass(frozen=True)
class SharedExternalReview:
    source: Path
    stamp: tuple
    digest: str
    folder: SharedProjectFolder


def capture_shared_external(source, folder, *, suffixes, maximum, invalid, stale):
    path = Path(source)
    if (not path.is_absolute() or path.name.startswith('.') or path.suffix.casefold() not in suffixes
            or any(category(c).startswith('C') for c in path.name)):
        raise ValueError(invalid)
    if not isinstance(folder, SharedProjectFolder) or not folder.unchanged():
        raise ValueError(stale)
    raw, stamp = _read_local(path, maximum)
    return SharedExternalReview(path, stamp, sha256(raw).hexdigest(), folder), raw


def confirm_shared_external(review, stale):
    with _reviewed_file(review.source, review.stamp):
        if not review.folder.unchanged():
            raise ValueError(stale)


def publish_reviewed_external(review, name, write, current, *, maximum, stale):
    if not current() or not review.folder.unchanged():
        raise ValueError(stale)
    raw, _ = _read_local(review.source, maximum, review.stamp)
    if sha256(raw).hexdigest() != review.digest:
        raise ValueError(stale)

    def unchanged():
        if not current():
            return False
        confirm_shared_external(review, stale)
        return True

    return save_shared_snapshot(review.folder, name, write, unchanged)
