"""Read-only three-way review of resident FluentCAD histories."""
from collections import defaultdict
from contextlib import ExitStack
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from UI.model.feature_graph import feature_dependencies
from UI.model.named_project_versions import ProjectVersion, _reviewed_file, list_named_versions, project_revision
from UI.model.offline_numeric_influence import NumericInfluence, numeric_influences
from UI.model.offline_project_copy import OfflineExport, OfflineWorkspace, _require_distinct_folders
from UI.model.offline_shared_revision import _STALE, _UNRELATED
from UI.model.portable_project import MAX_PROJECT_BYTES, PINNED_FEATURE_KINDS, Pin, _read_local, _references, _safe_basename
from UI.model.snapshot import load_snapshot
from UI.model.shared_project_folder import SharedProjectFolder


@dataclass(frozen=True, slots=True)
class RevisionChange:
    identity: str
    label: str
    offline: str
    shared: str
    same_result: bool


@dataclass(frozen=True, slots=True)
class LinkedRevisionChange:
    """Compare recorded pins by Timeline identity, never by stored paths or filename alone."""

    identity: str
    label: str
    base_pin: Pin | None
    offline_pin: Pin | None
    shared_pin: Pin | None

    @property
    def offline(self):
        return _change(self.base_pin if self.base_pin is not None else _MISSING,
                       self.offline_pin if self.offline_pin is not None else _MISSING)

    @property
    def shared(self):
        return _change(self.base_pin if self.base_pin is not None else _MISSING,
                       self.shared_pin if self.shared_pin is not None else _MISSING)

    @property
    def same_result(self):
        return self.offline_pin == self.shared_pin


@dataclass(frozen=True, slots=True)
class RevisionComparison:
    features: tuple[RevisionChange, ...]
    parameters: tuple[RevisionChange, ...]
    graph_settings: tuple[RevisionChange, ...]
    offline_reordered: bool
    shared_reordered: bool
    order_conflict: bool
    offline_dependency_overlap: tuple[str, ...]
    shared_dependency_overlap: tuple[str, ...]
    offline_numeric_influence: tuple[NumericInfluence, ...] = ()
    shared_numeric_influence: tuple[NumericInfluence, ...] = ()
    linked_revisions: tuple[LinkedRevisionChange, ...] = ()
    offline_link_overlap: tuple[str, ...] = ()
    shared_link_overlap: tuple[str, ...] = ()

    @property
    def diverged(self):
        return tuple(row for rows in (self.features,self.parameters,self.graph_settings) for row in rows
                     if row.offline!='unchanged' and row.shared!='unchanged' and not row.same_result)


@dataclass(frozen=True, slots=True)
class OfflineRevisionReview:
    workspace: OfflineWorkspace
    folder: SharedProjectFolder
    offline: Path
    shared: Path
    base: ProjectVersion
    offline_stamp: tuple
    shared_stamp: tuple
    comparison: RevisionComparison
    offline_bundle: OfflineExport | None = None

    def require_current(self, current=lambda: True):
        with ExitStack() as stack:
            for path,stamp in ((self.offline,self.offline_stamp),(self.shared,self.shared_stamp),
                               (self.base.path,self.base.stamp)):
                stack.enter_context(_reviewed_file(path,stamp))
            if (not current() or self.workspace.shared!=self.folder.path
                    or not self.workspace.folder.unchanged() or not self.folder.unchanged()
                    or self.base not in list_named_versions(self.shared)
                    or self.offline_bundle is not None and not self.workspace._unchanged_export(self.offline_bundle)):
                raise ValueError(_STALE)
        return self.comparison


_MISSING=object()


def _change(before,after):
    if before==after:
        return 'unchanged'
    if before is _MISSING:
        return 'added'
    if after is _MISSING:
        return 'removed'
    return 'changed'


def _rows(base,local,remote,label):
    result=[]
    for key in dict.fromkeys((*base,*local,*remote)):
        a,b,c=(table.get(key,_MISSING) for table in (base,local,remote))
        x,y=_change(a,b),_change(a,c)
        if x!='unchanged' or y!='unchanged':
            result.append(RevisionChange(key,label(key,a,b,c),x,y,b==c))
    return tuple(result)


def _reordered(base, branch):
    common=base.keys() & branch.keys()
    return [k for k in base if k in common]!=[k for k in branch if k in common]


def _overlap(current, base, own, other):
    """Propagate changed ancestors through explicit graph dependencies."""
    successors=defaultdict(set)
    for table in (base,current):
        for key,step in table.items():
            for parent in feature_dependencies(step):
                if parent in base or parent in current:
                    successors[parent].add(key)
    stack=list(other)
    affected=set()
    while stack:
        for key in successors.get(stack.pop(),()):
            if key not in affected:
                affected.add(key)
                stack.append(key)
    return tuple(k for k in current if k in affected and k in own and k not in other)


def _linked_revision_changes(base, offline, shared):
    def pinned(table, identity):
        step = table.get(identity)
        if step is None or step.kind not in PINNED_FEATURE_KINDS:
            return None
        return Pin(step.parameters['basename'], step.parameters['revision'])

    changes = []
    for identity in dict.fromkeys((*base, *offline, *shared)):
        a, b, c = (pinned(table, identity) for table in (base, offline, shared))
        if a == b == c:
            continue
        step = next(table[identity] for table in (offline, shared, base) if identity in table)
        changes.append(LinkedRevisionChange(identity, step.name, a, b, c))
    return tuple(changes)


def _saved_graph(data):
    # Validate declared pins/unfinished sketch boundaries even for Shared and
    # Base. Replay uses only the embedded graph cache, never any stored path.
    pins = _references(data)
    graph = load_snapshot(BytesIO(data), include_feature_graph=True)[-1]
    if graph is None or not graph.features:
        raise ValueError(_UNRELATED)
    return graph, pins


def compare_revision_graphs(base,offline,shared):
    """Compare only graph data, not appearance, camera, or imported meshes."""
    graphs=base,offline,shared
    if (any(not graph.features for graph in graphs)
            or len({(g.features[0].kind,g.features[0].id) for g in graphs})!=1):
        raise ValueError(_UNRELATED)
    a,b,c=({step.id:step for step in graph.features} for graph in graphs)
    def feature_label(_, starting, local, remote):
        if local is not _MISSING and local != starting and remote == starting:
            return local.name
        return next(value.name for value in (remote, local, starting) if value is not _MISSING)

    features = _rows(a, b, c, feature_label)
    metadata=[graph.to_data() for graph in graphs]
    parameters=_rows(*(record['parameters'] for record in metadata),lambda key,*_:key)

    def settings(record):
        return {key:value for key,value in record.items() if key not in ('version','features','parameters')}

    graph_settings=_rows(*(settings(record) for record in metadata),lambda key,*_:key)
    common=a.keys() & b.keys() & c.keys()
    original,local_order,remote_order=([key for key in table if key in common] for table in (a,b,c))
    own={row.identity for row in features if row.offline!='unchanged'}
    other={row.identity for row in features if row.shared!='unchanged'}
    links = _linked_revision_changes(a,b,c)
    local_pin_changes = {row.identity for row in links if row.offline != 'unchanged' and not row.same_result}
    shared_pin_changes = {row.identity for row in links if row.shared != 'unchanged' and not row.same_result}
    return RevisionComparison(features,parameters,graph_settings,_reordered(a,b),_reordered(a,c),
                              local_order!=original and remote_order!=original and local_order!=remote_order,
                              _overlap(b,a,own,other),_overlap(c,a,other,own),
                              numeric_influences(base,offline,shared,own),
                              numeric_influences(base,shared,offline,other), links,
                              _overlap(b,a,own,shared_pin_changes), _overlap(c,a,other,local_pin_changes))


def review_offline_revision_comparison(workspace, offline, folder, shared, base, *, current=lambda: True):
    """Read a selected named baseline of the shared project, never publish."""
    if not isinstance(workspace,OfflineWorkspace) or not isinstance(folder,SharedProjectFolder):
        raise ValueError(_STALE)
    _require_distinct_folders(workspace.folder,folder)
    offline,shared=Path(offline),Path(shared)
    _safe_basename(shared.name)
    if (workspace.shared!=folder.path or not folder.unchanged() or not current()
            or shared.parent!=folder.path or shared.name.startswith('.')
            or not isinstance(base,ProjectVersion) or base not in list_named_versions(shared)):
        raise ValueError('Choose a named starting version of the selected shared project.')
    offline=workspace.project_path(offline)
    offline_stamp,shared_stamp=project_revision(offline),project_revision(shared)
    if base.stamp[2]+offline_stamp[2]+shared_stamp[2]>MAX_PROJECT_BYTES:
        raise ValueError('The three reviewed project files are too large to compare together.')

    bundle = None
    if OfflineWorkspace.package_candidate(workspace.path, offline):
        local_data, bundle = workspace._checked_project(offline, require_bundle=True)
        if bundle.revision.stamp != offline_stamp:
            raise ValueError(_STALE)
    else:
        local_data = _read_local(offline, MAX_PROJECT_BYTES, offline_stamp)[0]
    local_graph, local_pins = _saved_graph(local_data)
    if local_pins and bundle is None:
        raise ValueError('Compare linked offline edits from a verified local project package.')
    base_graph, _ = _saved_graph(_read_local(base.path, MAX_PROJECT_BYTES, base.stamp)[0])
    shared_graph, _ = _saved_graph(_read_local(shared, MAX_PROJECT_BYTES, shared_stamp)[0])
    comparison = compare_revision_graphs(base_graph, local_graph, shared_graph)
    review = OfflineRevisionReview(workspace,folder,offline,shared,base,offline_stamp,shared_stamp,comparison,bundle)
    review.require_current(current)
    return review
