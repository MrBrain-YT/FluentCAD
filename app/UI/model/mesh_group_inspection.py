"""Read-only, indexed topology and measurements for triangle face groups."""

import csv
from dataclasses import dataclass
import io

import numpy as np

from UI.model.document_units import LENGTH_UNITS

# The scene can retain larger meshes. An inspection is opt-in and has its own
# memory budget: sorting three indexed edges per triangle uses temporary arrays.
MAX_INSPECTION_TRIANGLES = 200_000
MAX_OUTLINE_EDGES = 20_000


@dataclass(frozen=True, slots=True)
class GroupInspection:
    """Columns are in mesh group-id order; lengths and areas are mm and mm²."""
    triangle_count: np.ndarray
    area: np.ndarray
    open_length: np.ndarray
    shared_length: np.ndarray
    nonmanifold_edges: np.ndarray
    winding_edges: np.ndarray
    edge_points: np.ndarray
    edge_flags: np.ndarray
    offsets: np.ndarray

    def outline(self, group):
        """Return exact indexed segments for a single row, or None if too large."""
        if not 0 <= group < len(self.triangle_count):
            raise ValueError('Invalid mesh face group.')
        start, stop = map(int, self.offsets[group:group + 2])
        if stop - start > MAX_OUTLINE_EDGES:
            return None
        return self.edge_points[start:stop], self.edge_flags[start:stop]


OPEN, INTERFACE, NONMANIFOLD, WINDING = 1, 2, 4, 8


def inspect_face_groups(mesh):
    """Attribute each edge once per incident group, without geometric welding.

    Shared length counts a group boundary against another group, even on
    nonmanifold edges. Open length counts only edges with a single triangle.
    A winding problem is two triangles traversing their common edge in the
    same direction; vertices which merely coincide in space are not joined.
    """
    faces = mesh.geometry.faces
    if not mesh.face_groups or len(faces) > MAX_INSPECTION_TRIANGLES:
        raise ValueError('Inspect a grouped mesh with up to 200,000 triangles.')
    points = mesh.geometry.points
    labels = mesh.group_labels
    groups = mesh.group_count
    triangle_count = np.bincount(labels, minlength=groups)
    a, b, c = (points[faces[:, i]] for i in range(3))
    area = np.bincount(labels, weights=.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1),
                       minlength=groups)
    del a, b, c

    first = faces.T.ravel()
    second = faces[:, (1, 2, 0)].T.ravel()
    span = np.uint64(mesh.geometry.point_count)
    keys = np.minimum(first, second).astype(np.uint64) * span + np.maximum(first, second)
    keys, edge_ids, incidences = np.unique(keys, return_inverse=True, return_counts=True)
    forward = np.bincount(edge_ids, weights=(first < second), minlength=len(keys))
    bad_winding = (incidences == 2) & (forward != 1)
    del first, second, forward

    # Within the supported budgets the combined key is well below 2**64.
    # Sort in group order so no per-group scan over the entire mesh is needed.
    pair = np.unique(np.tile(labels, 3).astype(np.uint64) * len(keys) + edge_ids.astype(np.uint64))
    group_ids = (pair // len(keys)).astype(np.intp)
    edge_ids = (pair % len(keys)).astype(np.intp)
    group_incidence = np.bincount(edge_ids, minlength=len(keys))
    flags = ((incidences == 1).astype(np.uint8) * OPEN
             | (group_incidence > 1).astype(np.uint8) * INTERFACE
             | (incidences > 2).astype(np.uint8) * NONMANIFOLD
             | bad_winding.astype(np.uint8) * WINDING)
    kept = flags[edge_ids] != 0
    group_ids, edge_ids = group_ids[kept], edge_ids[kept]
    outline_flags = flags[edge_ids]
    endpoints = np.column_stack((keys[edge_ids] // span, keys[edge_ids] % span)).astype(np.uint32)
    lengths = np.linalg.norm(points[endpoints[:, 1]] - points[endpoints[:, 0]], axis=1)

    def summarize(flag, weights=None):
        match = (outline_flags & flag) != 0
        return np.bincount(group_ids[match], weights=None if weights is None else weights[match],
                           minlength=groups)

    offsets = np.r_[0, np.cumsum(np.bincount(group_ids, minlength=groups))]
    columns = (triangle_count, area, summarize(OPEN, lengths), summarize(INTERFACE, lengths),
               summarize(NONMANIFOLD), summarize(WINDING), endpoints, outline_flags, offsets)
    for value in columns:
        value.flags.writeable = False
    return GroupInspection(*columns)


def group_inspection_csv(report, units):
    """Stable group order, invariant decimal notation, headings include units."""
    factor = LENGTH_UNITS[units]
    output = io.StringIO()
    writer = csv.writer(output, lineterminator='\n')
    writer.writerow(('group', 'triangles', f'area_{units}2', f'open_rim_{units}', f'shared_rim_{units}',
                     'nonmanifold_edges', 'inconsistent_winding_edges'))
    for group, counts in enumerate(zip(report.triangle_count, report.area, report.open_length,
                                        report.shared_length, report.nonmanifold_edges,
                                        report.winding_edges, strict=True), 1):
        count, area, open_rim, shared, nonmanifold, winding = counts
        writer.writerow((group, count, format(area / factor**2, '.12g'), format(open_rim / factor, '.12g'),
                         format(shared / factor, '.12g'), nonmanifold, winding))
    return output.getvalue()
