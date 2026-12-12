"""Generate connected face groups from manifold indexed edges and normal angles."""
import math

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components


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
    left = faces.T.ravel()
    right = faces[:, [1, 2, 0]].T.ravel()
    encoded = np.minimum(left, right).astype(np.int64) * geometry.point_count + np.maximum(left, right)
    order = np.argsort(encoded, kind='stable')
    starts = np.r_[0, np.flatnonzero(np.diff(encoded[order])) + 1, len(order)]
    shared = starts[:-1][np.diff(starts) == 2]
    first, second = order[shared], order[shared + 1]
    oriented = (left[first] == right[second]) & (right[first] == left[second])
    rows, cols = first[oriented] % n, second[oriented] % n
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
