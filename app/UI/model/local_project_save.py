"""Stage normal document saves without clobbering another local revision."""

from dataclasses import dataclass
import os
from pathlib import Path
import tempfile

from UI.model.local_versions import replace_with_history
from UI.model.named_project_versions import project_revision
from UI.model.shared_project_folder import SharedProjectFolder
from UI.model.snapshot import _snapshot_archive


_STALE = 'The project or destination changed. Open Save again.'


@dataclass(frozen=True)
class LocalSaveReview:
    path: Path
    folder: SharedProjectFolder
    previous: tuple | None

    def unchanged(self):
        if not self.folder.unchanged():
            return False
        try:
            return _existing(self.path) == self.previous
        except (OSError, ValueError, RuntimeError):
            return False


def _existing(path):
    try:
        # lstat also treats a dangling link as an occupied filename.
        path.lstat()
    except FileNotFoundError:
        return None
    return project_revision(path)


def review_local_save(path):
    path = Path(path)
    if not path.is_absolute() or path.suffix.casefold() != '.fcad':
        raise ValueError('Choose a local .fcad project destination.')
    folder = SharedProjectFolder.from_path(path.parent)
    return LocalSaveReview(path, folder, _existing(path))


def write_local_project(review, snapshot_writer, current=lambda: True):
    """Keep the original if staging or the final review no longer matches.

    A new project is published with no-replace semantics. An existing project
    is replaced atomically only after its reviewed identity is checked again.
    """
    if not current() or not review.unchanged():
        raise ValueError(_STALE)
    with tempfile.TemporaryDirectory(prefix='.fcad-save-', dir=review.folder.path) as work:
        staged = Path(work) / 'save.fcad'
        snapshot_writer(staged)
        reviewed_bytes = project_revision(staged)
        with _snapshot_archive(staged) as (_manifest, _read, _archive):
            pass

        def recheck():
            if not current() or not review.unchanged() or project_revision(staged) != reviewed_bytes:
                raise ValueError(_STALE)

        if review.previous is not None:
            if not review.unchanged():
                raise ValueError(_STALE)
            replace_with_history(review.path, review.previous, staged, reviewed_bytes, recheck)
        else:
            recheck()
            if os.name == 'nt':
                # On Windows rename fails if the destination now exists, also on
                # local filesystems without hard-link support.
                os.rename(staged, review.path)
            else:
                os.link(staged, review.path, follow_symlinks=False)
    return review.path
