"""Conservative exact cleanup that creates a separate immutable mesh geometry."""

from dataclasses import dataclass

import numpy as np

from UI.model.document_mesh import TriangleGeometry


def _group_start(ordered):
    return np.r_[True, np.any(ordered[:-1] != ordered[1:], axis=1)]


@dataclass(frozen=True)
class MeshCleanup:
    geometry: TriangleGeometry | None
    welded_vertices: int
    degenerate_triangles: int
    duplicate_triangles: int
    unused_vertices: int

    @property
    def changed(self):
        return any((self.welded_vertices, self.degenerate_triangles,
                    self.duplicate_triangles, self.unused_vertices))


def clean_mesh_copy(source):
    """Weld exactly equal XYZ, drop invalid/repeated faces, compact vertices.

    Never use a tolerance or change the retained face winding. Duplicate
    triangles are keyed by their unordered vertex indices. The first source
    triangle wins so a reversed duplicate cannot flip another triangle.
    """
    points, faces = source.points, source.faces
    order = np.lexsort(points.T[::-1])
    ordered = points[order]
    first = _group_start(ordered)
    point_map = np.empty(len(points), dtype='<u4')
    point_map[order] = np.cumsum(first, dtype=np.uint32) - 1
    welded = ordered[first]
    welded_count = len(points) - len(welded)
    faces = point_map[faces]
    del order, ordered, point_map, first

    anchor = welded[faces[:, 0]]
    a, b = welded[faces[:, 1]] - anchor, welded[faces[:, 2]] - anchor
    del anchor
    valid = np.any(np.cross(a, b) != 0., axis=1)
    del a, b
    degenerate_count = len(faces) - int(np.count_nonzero(valid))
    faces = faces[valid]
    if not len(faces):
        return MeshCleanup(None, welded_count, degenerate_count, 0, len(welded))

    canonical = np.sort(faces, axis=1)
    order = np.lexsort(canonical.T[::-1])  # Stable inside equal groups.
    first = _group_start(canonical[order])
    keep = np.empty(len(faces), dtype=bool)
    keep[order] = first
    duplicate_count = len(faces) - int(np.count_nonzero(keep))
    faces = faces[keep]
    del canonical, order, first, keep

    used = np.zeros(len(welded), dtype=bool)
    used[faces] = True
    unused_count = len(welded) - int(np.count_nonzero(used))
    if not any((welded_count, degenerate_count, duplicate_count, unused_count)):
        return MeshCleanup(source, 0, 0, 0, 0)
    compact_map = np.cumsum(used, dtype=np.uint32) - 1
    geometry = TriangleGeometry(welded[used].astype('<f8', copy=False).tobytes(),
                                compact_map[faces].astype('<u4', copy=False).tobytes())
    return MeshCleanup(geometry, welded_count, degenerate_count, duplicate_count, unused_count)
