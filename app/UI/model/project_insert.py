"""Insert a read-only snapshot of another project's committed solid geometry."""

from pathlib import Path

from UI.model.feature_graph import Feature
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import _snapshot_archive, _snapshot_current
from UI.model.solid_operations import combine_solid, import_step_body


def inserted_solids(paths):
    result = None
    for path in paths:
        with _snapshot_archive(path) as (manifest, read, archive):
            solid = _snapshot_current(manifest, read, archive)
        if solid is None:
            raise ValueError(f'{Path(path).name} has no saved solid bodies.')
        result = combine_solid(solid, 'new_body', result)
    if result is None:
        raise ValueError('Choose a project with saved solid bodies.')
    return result


def import_saved_projects(manager, paths):
    imported = inserted_solids(paths)
    if len(paths) == 1:
        title = f'Insert: {Path(paths[0]).stem}'[:128]
    else:
        title = f'Insert {len(paths)} projects'
    return append_frozen_solids(manager, imported, title)


def insert_step(manager, path, title):
    """Validate the final STEP result once, preserving both history modes."""
    if manager.parametric_graph is not None:
        return append_frozen_solids(manager, import_step_body(path), title)
    previous = manager.current_part
    result = import_step_body(path, previous)
    manager.commit_result(result, title)
    return len(result.solids()) - (len(previous.solids()) if previous is not None else 0)


def append_frozen_solids(manager, imported, title):
    """Append independent exact bodies in either document history mode."""
    graph = manager.parametric_graph
    if graph is None:
        result = combine_solid(imported, 'new_body', manager.current_part)
        manager.commit_result(result, title)
    else:
        feature = Feature.create(title, 'frozen_body', {'brep': encode_body(imported), 'imported_project': True},
                                 graph.latest_solid_id)
        candidate = graph.inserting(len(graph.features), [feature])
        manager.install_parametric_graph(candidate)
    return len(imported.solids())
