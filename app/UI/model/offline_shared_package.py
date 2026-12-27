"""Return linked offline edits as an immutable archive with their exact resident pins."""
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from UI.model.named_project_versions import _reviewed_file
from UI.model.offline_project_copy import OfflineExport, OfflineWorkspace, _require_distinct_folders
from UI.model.offline_shared_revision import GraphDifference, _STALE, _UNRELATED, _compare_graphs
from UI.model.portable_project import MAX_PROJECT_BYTES, _read_local, _references, _safe_basename, export_package
from UI.model.shared_project_folder import SharedProjectFolder, _shared_target
from UI.model.snapshot import load_snapshot


@dataclass(frozen=True)
class OfflineSharedPackage:
    export: OfflineExport
    folder: SharedProjectFolder
    baseline: Path
    stamp: tuple
    digest: str
    difference: GraphDifference


def _with_history(data):
    graph = load_snapshot(BytesIO(data), include_feature_graph=True)[-1]
    if graph is None or not graph.features:
        raise ValueError(_UNRELATED)
    return graph


def review_offline_shared_package(workspace, source, folder, baseline):
    if not isinstance(workspace, OfflineWorkspace) or not isinstance(folder, SharedProjectFolder):
        raise ValueError(_STALE)
    _require_distinct_folders(workspace.folder, folder)
    if workspace.shared != folder.path or not folder.unchanged():
        raise ValueError(_STALE)
    baseline = Path(baseline)
    _safe_basename(baseline.name)
    if baseline.parent != folder.path or baseline.name.startswith('.'):
        raise ValueError('Choose a visible project directly in the shared folder.')
    export = workspace.review_package_export(source)
    if not export.revision.pins:
        raise ValueError('Choose an offline package with saved linked revisions.')
    remote, stamp = _read_local(baseline, MAX_PROJECT_BYTES)
    project, _ = _read_local(export.revision.project, MAX_PROJECT_BYTES, export.revision.stamp)
    if remote == project:
        raise ValueError('The offline project and selected shared project already match.')
    _references(remote)
    difference = _compare_graphs(_with_history(project), _with_history(remote))
    with _reviewed_file(baseline, stamp):
        if not folder.unchanged() or not workspace._unchanged_export(export):
            raise ValueError(_STALE)
    return OfflineSharedPackage(export, folder, baseline, stamp, sha256(remote).hexdigest(), difference)


def publish_offline_shared_package(review, name, current=lambda: True):
    if not isinstance(review, OfflineSharedPackage):
        raise ValueError(_STALE)
    export, folder = review.export, review.folder
    workspace = export.workspace
    _require_distinct_folders(workspace.folder, folder)

    def unchanged():
        if not current() or workspace.shared != folder.path or not folder.unchanged():
            return False
        with _reviewed_file(review.baseline, review.stamp):
            return workspace._unchanged_export(export)

    target = _shared_target(folder, name, unchanged, package=True)
    baseline, _ = _read_local(review.baseline, MAX_PROJECT_BYTES, review.stamp)
    if sha256(baseline).hexdigest() != review.digest:
        raise ValueError(_STALE)

    def final_check():
        _shared_target(folder, name, unchanged, package=True)
        return True

    sources = {pin: (path, stamp) for pin, path, stamp in export.sources}
    return export_package(export.revision, sources, target, final_check)
