"""Rigidly align a planar indexed mesh group to a document coordinate plane."""
from math import isfinite

import numpy as np

from UI.model.document_mesh import TriangleGeometry


MAX_ALIGN_TRIANGLES = 50_000
_ALIGNMENT_PLANES = {'XY': (0., 0., 1.), 'XZ': (0., 1., 0.), 'YZ': (1., 0., 0.)}


def _aim_normal(points, origin, normal, target):
    """Apply the shortest proper rotation; choose a deterministic half-turn if opposite."""
    cosine = float(np.clip(np.dot(normal, target), -1., 1.))
    axis = np.cross(normal, target)
    sine = np.linalg.norm(axis)
    local = points - origin
    if sine <= 1.e-14:
        if cosine > 0.:
            return points.copy()
        reference = np.eye(3)[np.argmin(np.abs(normal))]
        axis = np.cross(normal, reference)
        axis /= np.linalg.norm(axis)
        return 2. * (local @ axis)[:, None] * axis - local + origin
    axis /= sine
    return (local * cosine + np.cross(axis, local) * sine
            + (local @ axis)[:, None] * axis * (1. - cosine) + origin)


def align_mesh_group_copy(source, group, plane, offset_mm, *, flip=False, cancelled=None):
    """Keep the group's in-plane centroid, indices and winding while positioning the entire mesh."""
    if type(plane) is not str or plane not in _ALIGNMENT_PLANES or type(flip) is not bool:
        raise ValueError('Choose the XY, XZ or YZ plane.')
    if type(offset_mm) not in (int, float) or not isfinite(offset_mm) or abs(offset_mm) > 1.e6:
        raise ValueError('Enter an alignment offset within the supported range.')
    if type(group) is not int or not 0 <= group < source.group_count:
        raise ValueError('Choose one existing face group.')
    geometry = source.geometry
    if geometry.triangle_count > MAX_ALIGN_TRIANGLES:
        raise ValueError('Align Mesh supports up to 50,000 triangles.')
    if cancelled is not None and cancelled():
        return None

    triangles = geometry.points[geometry.faces[source.group_labels == group]]
    a, b, c = triangles.transpose(1, 0, 2)
    normals = np.cross(b - a, c - a)
    sizes = np.linalg.norm(normals, axis=1)
    if np.any(sizes <= 0.) or not np.isfinite(sizes).all():
        raise ValueError('The selected mesh group contains a degenerate triangle.')
    witness = int(sizes.argmax())
    normal = normals[witness] / sizes[witness]
    on_plane = triangles - a[witness]
    extent = float(np.max(np.linalg.norm(on_plane, axis=2)))
    tolerance = max(1.e-8, extent * 1.e-9)
    if (np.max(np.abs(on_plane @ normal)) > tolerance
            or np.any(normals @ normal < sizes * (1. - 1.e-8))):
        raise ValueError('Choose a planar face group with consistent normals.')
    # An area-weighted centroid avoids changes caused by uneven tessellation density.
    origin = a[witness] + np.average(on_plane.mean(axis=1), weights=sizes, axis=0)
    direction = np.asarray(_ALIGNMENT_PLANES[plane])
    target = -direction if flip else direction
    if cancelled is not None and cancelled():
        return None
    aligned = _aim_normal(geometry.points, origin, normal, target)
    aligned += (offset_mm - np.dot(origin, direction)) * direction
    if np.array_equal(aligned, geometry.points):
        raise ValueError('The selected group is already aligned.')
    if cancelled is not None and cancelled():
        return None
    return TriangleGeometry(aligned.astype('<f8', copy=False).tobytes(), geometry.indices), source.face_groups
