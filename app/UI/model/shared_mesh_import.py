"""Review placed mesh triangles as a new native project rather than a converted solid."""
from dataclasses import dataclass

from UI.model.document_mesh import MAX_INPUT_BYTES, MeshBody, read_mesh_data
from UI.model.shared_external_revision import (
    SharedExternalReview, capture_shared_external, confirm_shared_external, publish_reviewed_external,
)
from UI.model.snapshot import save_snapshot
from UI.model.document_units import LENGTH_UNITS


SHARED_MESH_SUFFIXES = ('.stl', '.obj', '.3mf')
_STALE = 'The mesh source or shared folder changed. Review the import again.'


@dataclass(frozen=True)
class SharedMeshReview(SharedExternalReview):
    mesh: MeshBody
    source_units: str | None


def review_shared_mesh(source, folder, *, units):
    revision, raw = capture_shared_external(
        source, folder, suffixes=SHARED_MESH_SUFFIXES, maximum=MAX_INPUT_BYTES,
        invalid='Choose a local STL, OBJ, or 3MF mesh file.', stale=_STALE)
    embedded = revision.source.suffix.casefold() == '.3mf'
    if (embedded and units is not None) or (not embedded and (not isinstance(units, str) or units not in LENGTH_UNITS)):
        raise ValueError('Use the 3MF file units or choose explicit source units for STL and OBJ.')
    mesh = read_mesh_data(raw, revision.source.name, units=units or 'mm', group_colors=embedded)
    confirm_shared_external(revision, _STALE)
    return SharedMeshReview(revision.source, revision.stamp, revision.digest, revision.folder, mesh, units)


def publish_shared_mesh(review, name, current=lambda: True):
    if not isinstance(review, SharedMeshReview):
        raise ValueError(_STALE)

    def write(staged):
        save_snapshot(staged, None, [], [], units='mm', meshes=(review.mesh,))

    return publish_reviewed_external(review, name, write, current, maximum=MAX_INPUT_BYTES, stale=_STALE)
