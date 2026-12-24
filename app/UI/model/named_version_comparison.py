"""Read-only comparison of local versions' stored model records."""
from dataclasses import dataclass
from pathlib import Path

from UI.model.named_project_versions import (
    ProjectVersion, _directory, _reviewed_file, _version_name, project_revision,
)


_METADATA_LIMIT = 12 * 1024 * 1024
_SHAPE_LIMIT = 24 * 1024 * 1024
_MAX_ITEMS = 1000


@dataclass(frozen=True)
class VersionStep:
    identity: str
    position: int
    name: str
    operation: str
    state: dict


@dataclass(frozen=True)
class VersionStepDifference:
    state: str
    old: VersionStep | None
    current: VersionStep | None


@dataclass(frozen=True)
class VersionComparison:
    steps: tuple[VersionStepDifference, ...] | None
    order_changed: bool | None
    parameter_count: int | None
    shape: str
    display_changed: bool
    mesh_records_changed: bool
    references_changed: bool
    materials_changed: bool | None


def _graph_metadata(data):
    if data is None:
        return None, None, None
    if not isinstance(data, dict) or data.get('version') != 1:
        raise ValueError('The version has invalid Timeline metadata.')
    rows, params, annotations = data.get('features'), data.get('parameters'), data.get('parameter_annotations', {})
    if not isinstance(rows, list) or len(rows) > _MAX_ITEMS or any(
            not isinstance(value, dict) or len(value) > _MAX_ITEMS for value in (params, annotations)):
        raise ValueError('The version has invalid Timeline metadata.')
    steps = {}
    for position, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError('The version has invalid Timeline metadata.')
        identity, name, operation = row.get('id'), row.get('name'), row.get('kind')
        if (not all(isinstance(value, str) and value for value in (identity, name, operation))
                or identity in steps or not isinstance(row.get('parameters'), dict)):
            raise ValueError('The version has invalid Timeline metadata.')
        steps[identity] = VersionStep(identity, position, name, operation, row)
    keys = params.keys() | annotations.keys()
    return steps, {key: (params.get(key), annotations.get(key)) for key in keys}, data.get('body_materials', {})


def _change_rows(old, current):
    if old is None or current is None:
        return None, None
    common = old.keys() & current.keys()
    reordered = tuple(key for key in old if key in common) != tuple(key for key in current if key in common)
    changes = []
    for key, step in old.items():
        new = current.get(key)
        if new is None:
            changes.append(VersionStepDifference('removed', step, None))
        elif step.state != new.state:
            changes.append(VersionStepDifference('edited', step, new))
    changes.extend(VersionStepDifference('added', None, step) for key, step in current.items() if key not in old)
    return tuple(changes), reordered


def _stored_shape_state(old, current):
    old_manifest, old_read, old_archive = old
    now_manifest, now_read, now_archive = current
    def shape_info(manifest, archive):
        exists = manifest.get('has_current', True)
        if type(exists) is not bool or exists != ('current.brep' in archive.namelist()):
            raise ValueError('Invalid current geometry in model snapshot.')
        return archive.getinfo('current.brep') if exists else None

    before, after = shape_info(old_manifest, old_archive), shape_info(now_manifest, now_archive)
    if before is None or after is None:
        return 'absent' if before is after else 'different'
    if before.file_size != after.file_size:
        return 'different'
    if before.file_size > _SHAPE_LIMIT:
        return 'not_compared'
    return 'same' if old_read('current.brep') == now_read('current.brep') else 'different'


def compare_named_version(project, version, expected):
    """Compare the reviewed local paths without evaluating or loading a Timeline."""
    from UI.model.snapshot import _snapshot_archive

    project = Path(project)
    if (not isinstance(version, ProjectVersion) or project_revision(project) != expected
            or _directory(project) != version.path.parent or _version_name(version.name) + '.fcad' != version.path.name):
        raise ValueError('The project or version changed; reopen Named Versions.')
    with _reviewed_file(project, expected) as now, _reviewed_file(version.path, version.stamp) as past:
        with _snapshot_archive(past, manifest_limit=_METADATA_LIMIT) as old, _snapshot_archive(
                now, manifest_limit=_METADATA_LIMIT) as current:
            if old[0].get('sketch_draft') is not None or current[0].get('sketch_draft') is not None:
                raise ValueError('Save and finish the project before using Named Versions.')
            old_graph, old_params, old_materials = _graph_metadata(old[0].get('feature_graph'))
            graph, params, materials = _graph_metadata(current[0].get('feature_graph'))
            rows, reordered = _change_rows(old_graph, graph)
            parameters = None if old_params is None or params is None else sum(
                old_params.get(name) != params.get(name) for name in old_params.keys() | params.keys())
            shape = _stored_shape_state(old, current)
            display = any(old[0].get(key) != current[0].get(key) for key in ('view', 'visibility', 'units'))
            refs = any(old[0].get(key) != current[0].get(key) for key in ('planes', 'canvas_image'))
            # Compare embedded mesh directory metadata, not visible mesh placement
            # alone. This is a stored-record indication, not geometric equality.
            def mesh_records(snapshot):
                manifest, _, archive = snapshot
                payloads = {info.filename: (info.file_size, info.CRC) for info in archive.infolist()
                            if info.filename.startswith(('meshes/', 'mesh-groups/'))}
                return manifest.get('meshes', []), payloads

            mesh_change = mesh_records(old) != mesh_records(current)
            materials_changed = None if old_graph is None or graph is None else old_materials != materials
    return VersionComparison(rows, reordered, parameters, shape, display, mesh_change, refs, materials_changed)
