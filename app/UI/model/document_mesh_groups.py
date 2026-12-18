"""Generate connected face groups from manifold indexed edges and normal angles."""
import math

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from UI.model.document_mesh_shells import MAX_SHELL_SOURCE_TRIANGLES, _compact_faces


def _paired_faces(faces, point_count):
    n = len(faces)
    left = faces.T.ravel()
    right = faces[:, [1, 2, 0]].T.ravel()
    encoded = np.minimum(left, right).astype(np.int64) * point_count + np.maximum(left, right)
    order = np.argsort(encoded, kind='stable')
    starts = np.r_[0, np.flatnonzero(np.diff(encoded[order])) + 1, len(order)]
    shared = starts[:-1][np.diff(starts) == 2]
    first, second = order[shared], order[shared + 1]
    oriented = (left[first] == right[second]) & (right[first] == left[second])
    return first[oriented] % n, second[oriented] % n


def generate_face_groups(geometry, angle, *, cancelled=None):
    if not math.isfinite(angle) or not 0 <= angle <= 180:
        raise ValueError('Choose a face group angle from 0 to 180°.')
    if cancelled is not None and cancelled():
        return None
    faces = geometry.faces
    points = geometry.points
    n = len(faces)
    vertices = points[faces]
    normals = np.cross(vertices[:, 1] - vertices[:, 0], vertices[:, 2] - vertices[:, 0])
    sizes = np.linalg.norm(normals, axis=1)
    if (sizes == 0).any():
        raise ValueError('Repair degenerate triangles before generating face groups.')
    normals /= sizes[:, None]
    del vertices, sizes
    rows, cols = _paired_faces(faces, geometry.point_count)
    dots = np.einsum('ij,ij->i', normals[rows], normals[cols])
    keep = dots >= math.cos(math.radians(angle)) - 8 * np.finfo(float).eps
    rows, cols = rows[keep], cols[keep]
    if cancelled is not None and cancelled():
        return None
    adjacency = coo_matrix((np.ones(len(rows), dtype=np.uint8), (rows, cols)), shape=(n, n)).tocsr()
    _, labels = connected_components(adjacency, directed=False, return_labels=True)
    if cancelled is not None and cancelled():
        return None
    return labels.astype('<u4', copy=False).tobytes()


def combine_face_groups(mesh, selected, *, cancelled=None):
    """Combine exactly one connected cluster; reject point-only contact."""
    if not mesh.face_groups:
        raise ValueError('Generate face groups first.')
    try:
        selected = np.unique(np.asarray(list(selected), dtype=np.int64))
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError('Select two or more valid face groups.') from error
    if len(selected) < 2 or selected.min() < 0 or selected.max() >= mesh.group_count:
        raise ValueError('Select two or more valid face groups.')
    if cancelled is not None and cancelled():
        return None
    local = np.full(mesh.group_count, -1, dtype=np.int64)
    local[selected] = np.arange(len(selected))
    labels = mesh.group_labels
    rows, cols = _paired_faces(mesh.geometry.faces, mesh.geometry.point_count)
    a, b = local[labels[rows]], local[labels[cols]]
    keep = (a >= 0) & (b >= 0) & (a != b)
    graph = coo_matrix((np.ones(int(keep.sum()), dtype=np.uint8), (a[keep], b[keep])),
                       shape=(len(selected), len(selected))).tocsr()
    if connected_components(graph, directed=False, return_labels=False) != 1:
        raise ValueError('Selected groups must share edges as one connected region.')
    if cancelled is not None and cancelled():
        return None
    mapping = np.arange(mesh.group_count, dtype=np.int64)
    mapping[selected] = selected[0]
    _, compact = np.unique(mapping, return_inverse=True)
    return compact[labels].astype('<u4', copy=False).tobytes()

def _validate_group_edit(mesh, selected):
    if mesh.geometry.triangle_count > MAX_SHELL_SOURCE_TRIANGLES:
        raise ValueError('This face-group edit supports up to 50,000 triangles.')
    if not mesh.face_groups:
        raise ValueError('Generate face groups first.')
    try:
        selected = tuple(selected)
    except TypeError as error:
        raise ValueError('Select valid face groups.') from error
    if not selected or any(type(group) is not int or not 0 <= group < mesh.group_count for group in selected):
        raise ValueError('Select valid face groups.')
    return selected


def split_face_group(mesh, group, angle, *, cancelled=None):
    """Refine the chosen group by connected edges and normal angle, leaving other labels intact."""
    _validate_group_edit(mesh, (group,))
    if cancelled is not None and cancelled():
        return None
    mask = mesh.group_labels == group
    geometry, _ = _compact_faces(mesh, mask)
    changes = generate_face_groups(geometry, angle, cancelled=cancelled)
    if changes is None:
        return None
    local = np.frombuffer(changes, dtype='<u4')
    if int(local.max()) == 0:
        raise ValueError('The selected group does not split at this angle.')
    labels = mesh.group_labels.copy()
    labels[mask] = np.where(local == 0, group, local + mesh.group_count - 1)
    return labels.astype('<u4', copy=False).tobytes()


def copy_mesh_group_region(mesh, selected, *, exclude=False, cancelled=None):
    """Extract or omit whole selected groups without editing the source or its coordinates."""
    selected = _validate_group_edit(mesh, selected)
    if cancelled is not None and cancelled():
        return None
    mask = np.isin(mesh.group_labels, selected)
    if mask.all():
        raise ValueError('Select fewer than all face groups.')
    result = _compact_faces(mesh, ~mask if exclude else mask)
    return None if cancelled is not None and cancelled() else result
