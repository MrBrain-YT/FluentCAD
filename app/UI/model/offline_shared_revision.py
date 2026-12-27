"""Publish a separately named offline revision; never merge or replace another file."""
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from UI.model.named_project_versions import _reviewed_file
from UI.model.offline_project_copy import OfflineWorkspace, _require_distinct_folders
from UI.model.portable_project import MAX_PROJECT_BYTES, _read_local, _references, _safe_basename
from UI.model.shared_project_folder import SharedImport, SharedProjectFolder, publish_shared_copy
from UI.model.snapshot import load_snapshot


_STALE = 'The offline project, shared revision or workspace changed. Review the new copy again.'
_UNRELATED = 'Choose a shared project with the same starting feature as the offline project.'


@dataclass(frozen=True)
class GraphDifference:
    added: int
    changed: int
    absent: int


@dataclass(frozen=True)
class OfflineSharedRevision:
    workspace: OfflineWorkspace
    upload: SharedImport
    shared_baseline: Path
    baseline_stamp: tuple
    baseline_digest: str
    difference: GraphDifference


def _independent_graph(data):
    if _references(data):
        raise ValueError('A project with linked sources must be exported as an offline package.')
    graph = load_snapshot(BytesIO(data), include_feature_graph=True)[-1]
    if graph is None or not graph.features:
        raise ValueError(_UNRELATED)
    return graph


def _compare_graphs(local, baseline):
    first_local, first_shared = local.features[0], baseline.features[0]
    if (first_local.id, first_local.kind) != (first_shared.id, first_shared.kind):
        raise ValueError(_UNRELATED)
    local_by_id = {step.id: step for step in local.features}
    shared_by_id = {step.id: step for step in baseline.features}
    new, old = local_by_id.keys(), shared_by_id.keys()
    return GraphDifference(len(new-old), sum(local_by_id[k] != shared_by_id[k] for k in new & old), len(old-new))


def review_offline_shared_revision(workspace, local, shared, baseline):
    if not isinstance(workspace, OfflineWorkspace) or not isinstance(shared, SharedProjectFolder):
        raise ValueError(_STALE)
    _require_distinct_folders(workspace.folder, shared)
    if workspace.shared != shared.path or not shared.unchanged():
        raise ValueError(_STALE)
    source = Path(local)
    if source.parent != workspace.path:
        raise ValueError('A project with linked sources must be exported as an offline package.')
    source = workspace.project_path(source)
    reference = Path(baseline)
    _safe_basename(reference.name)
    if reference.parent != shared.path or reference.name.startswith('.'):
        raise ValueError('Choose a visible project directly in the shared folder.')

    local_data, local_stamp = _read_local(source, MAX_PROJECT_BYTES)
    shared_data, shared_stamp = _read_local(reference, MAX_PROJECT_BYTES)
    digest, prior = sha256(local_data).hexdigest(), sha256(shared_data).hexdigest()
    if digest == prior:
        raise ValueError('The offline project and selected shared project already match.')
    difference = _compare_graphs(_independent_graph(local_data),_independent_graph(shared_data))

    with _reviewed_file(source,local_stamp), _reviewed_file(reference,shared_stamp):
        if not shared.unchanged() or not workspace.folder.unchanged():
            raise ValueError(_STALE)
    upload = SharedImport(source, local_stamp, digest, shared)
    return OfflineSharedRevision(workspace, upload, reference, shared_stamp, prior, difference)


def publish_offline_shared_revision(review, name, current=lambda: True):
    if not isinstance(review, OfflineSharedRevision):
        raise ValueError(_STALE)
    workspace, shared = review.workspace, review.upload.destination
    _require_distinct_folders(workspace.folder, shared)

    def unchanged():
        if not current() or not workspace.folder.unchanged() or not shared.unchanged():
            return False
        with _reviewed_file(review.shared_baseline,review.baseline_stamp):
            return workspace.shared == shared.path

    if not unchanged():
        raise ValueError(_STALE)
    original, _ = _read_local(review.shared_baseline, MAX_PROJECT_BYTES, review.baseline_stamp)
    if sha256(original).hexdigest() != review.baseline_digest:
        raise ValueError(_STALE)
    return publish_shared_copy(review.upload, name, unchanged)
