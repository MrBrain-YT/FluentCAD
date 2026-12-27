"""Receive one reviewed shared archive into a separate resident offline workspace."""
from dataclasses import dataclass
from pathlib import Path

from UI.model.named_project_versions import _reviewed_file
from UI.model.offline_project_copy import OfflineWorkspace, _require_distinct_folders
from UI.model.portable_project import PACKAGE_SUFFIX, ImportReview, review_import, unpack_package
from UI.model.shared_project_folder import SharedProjectFolder


_STALE = 'The shared package or offline folder changed. Review the package again.'


@dataclass(frozen=True)
class SharedPackageReceipt:
    shared: SharedProjectFolder
    workspace: OfflineWorkspace
    archive: ImportReview


def review_shared_archive(shared, source):
    path = Path(source)
    if not isinstance(shared, SharedProjectFolder) or not shared.unchanged():
        raise ValueError(_STALE)
    if (path.parent != shared.path or path.name.startswith('.') or path.suffix.casefold() != PACKAGE_SUFFIX):
        raise ValueError('Choose a visible FluentCAD package directly in the shared folder.')
    review = review_import(path)
    with _reviewed_file(path, review.stamp):
        if not shared.unchanged():
            raise ValueError(_STALE)
    return review


def review_shared_package_receipt(shared, workspace, source):
    if not isinstance(shared, SharedProjectFolder) or not isinstance(workspace, OfflineWorkspace):
        raise ValueError(_STALE)
    _require_distinct_folders(shared, workspace.folder)
    if workspace.shared != shared.path or not workspace.folder.unchanged():
        raise ValueError(_STALE)
    review = review_shared_archive(shared, source)
    if not workspace.folder.unchanged():
        raise ValueError(_STALE)
    return SharedPackageReceipt(shared, workspace, review)


def receive_shared_package(receipt, current=lambda: True):
    if not isinstance(receipt, SharedPackageReceipt):
        raise ValueError(_STALE)
    shared, workspace, review = receipt.shared, receipt.workspace, receipt.archive
    _require_distinct_folders(shared, workspace.folder)

    def unchanged():
        if (not current() or workspace.shared != shared.path or review.package.parent != shared.path
                or not shared.unchanged() or not workspace.folder.unchanged()):
            return False
        try:
            with _reviewed_file(review.package, review.stamp):
                return True
        except (OSError, ValueError):
            return False

    if not unchanged():
        raise ValueError(_STALE)
    return unpack_package(review, workspace.path, unchanged)
