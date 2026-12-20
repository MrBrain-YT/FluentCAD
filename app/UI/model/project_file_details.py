"""Small, read-only descriptions of saved native project files."""

from dataclasses import dataclass
from pathlib import Path
import os

from UI.model.named_project_versions import _identity, _reviewed_file
from UI.model.snapshot import _snapshot_archive
from UI.model.document_units import validate_units


@dataclass(frozen=True)
class ProjectFileDetails:
    path: Path
    revision: tuple
    archive_format: int
    saved_units: str
    document_kind: str
    has_solid: bool
    sketch_draft: bool
    features: int
    suppressed: int
    meshes: int
    canvas: bool
    local_versions: int | None

    @property
    def size(self):
        return self.revision[2]

    @property
    def modified_ns(self):
        return self.revision[3]


def project_file_details(path, *, include_versions=True):
    """Read the archive manifest only. Do not rebuild parts, resolve links or modify the file."""
    path = Path(path)
    if path.suffix.casefold() != '.fcad':
        raise ValueError('Select a FluentCAD project file.')
    with _reviewed_file(path) as handle:
        stamp = _identity(os.fstat(handle.fileno()))
        if not 0 < stamp[2] <= 512 * 1024 * 1024:
            raise ValueError('The project file is empty or too large.')
        with _snapshot_archive(handle, manifest_limit=32 * 1024 * 1024) as (manifest, _, archive):
            graph = manifest.get('feature_graph')
            steps = graph.get('features', []) if isinstance(graph, dict) else []
            meshes = manifest.get('meshes', [])
            if (not isinstance(steps, list) or not isinstance(meshes, list)
                    or any(not isinstance(step, dict) for step in steps)
                    or any(not isinstance(mesh, dict) for mesh in meshes)):
                raise ValueError('The saved project metadata is not valid.')
            drawing_kinds = {'drawing_base_view', 'drawing_flat_pattern'}
            drawing = any(step.get('kind') in drawing_kinds and not step.get('suppressed') for step in steps)
            kind = 'Drawing' if drawing else 'Parametric Design' if isinstance(graph, dict) else 'Model Snapshot'
            try:
                archive.getinfo('current.brep')
            except KeyError:
                has_solid = False
            else:
                has_solid = True
            context = (manifest['version'], validate_units(manifest.get('units', 'mm')), kind,
                       has_solid, manifest.get('sketch_draft') is not None, len(steps),
                       sum(step.get('suppressed') is True for step in steps),
                       len(meshes), manifest.get('canvas_image') is not None)
    if include_versions:
        from UI.model.named_project_versions import list_named_versions
        count = len(list_named_versions(path))
        with _reviewed_file(path, stamp):
            pass
    else:
        count = None
    return ProjectFileDetails(path, stamp, *context, count)
