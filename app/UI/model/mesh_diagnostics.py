"""Read-only geometric and indexed-edge checks for document triangle meshes."""
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class MeshDiagnostics:
    vertices: int
    triangles: int
    minimum: tuple[float, float, float]
    maximum: tuple[float, float, float]
    area_mm2: float
    boundary_edges: int
    non_manifold_edges: int
    inconsistent_edges: int
    duplicate_faces: int
    degenerate_faces: int
    coincident_vertices: int

    @property
    def dimensions(self):
        return tuple(high - low for low, high in zip(self.minimum, self.maximum))

    @property
    def issues(self):
        return any((self.boundary_edges, self.non_manifold_edges, self.inconsistent_edges,
                    self.duplicate_faces, self.degenerate_faces, self.coincident_vertices))


def _edge_counts(faces, points_count):
    # 1.5 million edges at the import cap. Group in a compact integer array;
    # a Python dictionary of tuples would use far more memory.
    records = np.empty((3, len(faces)), dtype=np.uint64)
    for axis, output in enumerate(records):
        left, right = faces[:, axis], faces[:, (axis + 1) % 3]
        np.multiply(np.minimum(left, right), points_count, out=output, dtype=np.uint64)
        output += np.maximum(left, right)
        output <<= 1
        output += left > right
    records = records.reshape(-1)
    records.sort()
    identities = records >> 1
    group_start = np.r_[0, np.flatnonzero(identities[:-1] != identities[1:]) + 1]
    counts = np.diff(np.r_[group_start, len(records)])
    pairs = group_start[counts == 2]
    return (int(np.count_nonzero(counts == 1)), int(np.count_nonzero(counts > 2)),
            int(np.count_nonzero(records[pairs] == records[pairs + 1])))


def _duplicate_rows(rows):
    # Lexicographic sorting columns directly avoids NumPy's structured-array
    # comparisons, which are much slower for large three-column meshes.
    ordered = rows[np.lexsort(rows.T[::-1])]
    return int(np.count_nonzero(np.all(ordered[:-1] == ordered[1:], axis=1)))


def diagnose_mesh(geometry):
    """Inspect the mesh as indexed; never weld seams or change triangle winding."""
    points, faces = geometry.points, geometry.faces
    start = points[faces[:, 0]]
    a, b = points[faces[:, 1]] - start, points[faces[:, 2]] - start
    del start
    twice_area = np.linalg.norm(np.cross(a, b), axis=1)
    del a, b
    area = .5 * float(twice_area.sum())
    degenerate = len(faces) - np.count_nonzero(twice_area)
    del twice_area
    boundary, non_manifold, inconsistent = _edge_counts(faces, len(points))
    duplicates = _duplicate_rows(np.sort(faces, axis=1))
    coincident = _duplicate_rows(points)
    return MeshDiagnostics(len(points), len(faces), tuple(map(float, points.min(axis=0))),
                           tuple(map(float, points.max(axis=0))), area, boundary, non_manifold,
                           inconsistent, int(duplicates), int(degenerate), int(coincident))
