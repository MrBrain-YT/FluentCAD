"""Clip indexed triangles by a world coordinate plane, optionally closing a convex cut."""
import itertools
import math

import numpy as np

from UI.model.document_mesh import TriangleGeometry
from UI.model.document_mesh_cap import close_convex_cut
from UI.model.mesh_diagnostics import diagnose_mesh


_PLANE_AXIS = {'YZ': 0, 'XZ': 1, 'XY': 2}
_STATES = tuple(itertools.product((-1, 0, 1), repeat=3))


def _edge_id(left, right, stride):
    return np.minimum(left, right).astype(np.int64) * stride + np.maximum(left, right)


def _shared_cut_edges(faces, states, points, axis, offset):
    """One exact intersection per source edge, reused by both outputs."""
    stride = len(points)
    crosses = []
    for edge in range(3):
        end = (edge + 1) % 3
        hits = states[:, edge] * states[:, end] == -1
        crosses.append(_edge_id(faces[hits, edge], faces[hits, end], stride))
    edge_ids = np.unique(np.concatenate(crosses))
    starts = points[edge_ids // stride]
    ends = points[edge_ids % stride]
    along = (offset - starts[:, axis]) / (ends[:, axis] - starts[:, axis])
    cut_points = starts + (ends - starts) * along[:, None]
    cut_points[:, axis] = offset
    return edge_ids, np.concatenate((points, cut_points))


def _clip_side(faces, codes, edge_ids, points, original_count, sign, cancelled):
    pieces = []
    order = np.argsort(codes, kind='stable')
    limits = np.searchsorted(codes[order], np.arange(28))
    for code, states in enumerate(_STATES):
        if cancelled is not None and cancelled():
            return None
        subset = faces[order[limits[code]:limits[code + 1]]]
        if not len(subset):
            continue
        polygon = []
        for vertex, state in enumerate(states):
            end = (vertex + 1) % 3
            if state * sign >= 0:
                polygon.append(subset[:, vertex])
            if state * states[end] == -1:
                encoded = _edge_id(subset[:, vertex], subset[:, end], original_count)
                polygon.append(original_count + np.searchsorted(edge_ids, encoded))
        # Clip against one plane, so triangles become at most quads.
        for index in range(1, len(polygon) - 1):
            pieces.append(np.column_stack((polygon[0], polygon[index], polygon[index + 1])))
    if not pieces:
        raise ValueError('The plane did not create two nonempty mesh sides.')
    triangles = np.concatenate(pieces)
    vertices, remapped = np.unique(triangles.ravel(), return_inverse=True)
    geometry = TriangleGeometry(points[vertices].astype('<f8', copy=False).tobytes(),
                                remapped.astype('<u4', copy=False).tobytes())
    after = diagnose_mesh(geometry)
    if after.non_manifold_edges or after.inconsistent_edges or after.degenerate_faces or after.duplicate_faces:
        raise ValueError('The cut produced invalid geometry. No mesh was added.')
    return geometry


def cut_mesh_copy(geometry, plane, offset, mode='split', *, fill=False, cancelled=None):
    """Return one or both independent sides; original geometry is immutable."""
    if plane not in _PLANE_AXIS or mode not in ('positive', 'negative', 'split'):
        raise ValueError('Choose a supported plane and cut mode.')
    axis = _PLANE_AXIS[plane]
    offset = float(offset)
    points = geometry.points
    faces = geometry.faces
    if not math.isfinite(offset):
        raise ValueError('Use a plane that crosses the mesh.')
    tolerance = max(1e-10, 64 * np.spacing(max(abs(offset), np.max(np.abs(points[:, axis])), 1.)))
    distance = points[:, axis] - offset
    if distance.min() >= -tolerance or distance.max() <= tolerance:
        raise ValueError('Use a plane that crosses the mesh.')
    on_plane = np.abs(distance) <= tolerance
    side = np.sign(distance).astype(np.int8)
    side[on_plane] = 0
    states = side[faces]
    codes = (1 + states[:, 0]) * 9 + (1 + states[:, 1]) * 3 + (1 + states[:, 2])
    if (codes == 13).any():
        raise ValueError('The plane is on a triangle face. Move it slightly and try again.')
    if cancelled is not None and cancelled():
        return None
    original = diagnose_mesh(geometry)
    if (original.non_manifold_edges or original.inconsistent_edges or original.duplicate_faces
            or original.degenerate_faces or original.coincident_vertices):
        raise ValueError('Repair the mesh before cutting it.')
    if fill and original.boundary_edges:
        raise ValueError('Fill needs a closed source mesh.')
    if cancelled is not None and cancelled():
        return None
    # Snap shared vertices, not one coordinate per triangle.
    snapped = points.copy()
    snapped[on_plane, axis] = offset
    edge_ids, output_points = _shared_cut_edges(faces, states, snapped, axis, offset)
    wanted = (1, -1) if mode == 'split' else ((1,) if mode == 'positive' else (-1,))
    outputs = []
    for sign in wanted:
        result = _clip_side(faces, codes, edge_ids, output_points, len(points), sign, cancelled)
        if result is None:
            return None
        if fill:
            result = close_convex_cut(result, axis, offset, cancelled=cancelled)
            if result is None:
                return None
        outputs.append((sign, result))
    return tuple(outputs)
