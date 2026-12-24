"""Constrained smoothing of indexed triangle meshes without topology changes."""
from math import cos, isfinite, radians

import numpy as np
from scipy.sparse import csr_matrix

from UI.model.document_mesh import TriangleGeometry
from UI.model.document_mesh_shells import _edge_incidence
from UI.model.mesh_diagnostics import diagnose_mesh


MAX_SMOOTH_TRIANGLES = 50_000


def _face_vectors(points, faces):
    a, b, c = points[faces].transpose(1, 0, 2)
    return np.cross(b - a, c - a)


def smooth_mesh_copy(source, iterations, crease_degrees, max_displacement_mm, *, group=None, face_ids=None, cancelled=None):
    """Average neighbors within a displacement cap; pin boundaries, seams and creases."""
    if type(iterations) is not int or not 1 <= iterations <= 30:
        raise ValueError('Choose between 1 and 30 smoothing passes.')
    if (type(crease_degrees) not in (int, float) or not 0 <= crease_degrees <= 180
            or type(max_displacement_mm) not in (int, float) or not isfinite(max_displacement_mm)
            or not 0 < max_displacement_mm <= 1.e6):
        raise ValueError('Enter a crease angle from 0 to 180° and a positive movement limit.')
    if group is not None and (type(group) is not int or not 0 <= group < source.group_count):
        raise ValueError('Choose an existing face group for smoothing.')
    geometry = source.geometry
    if not 3 <= geometry.triangle_count <= MAX_SMOOTH_TRIANGLES:
        raise ValueError('Smooth Mesh supports 3 to 50,000 triangles.')
    if cancelled is not None and cancelled():
        return None
    if face_ids is not None:
        count = geometry.triangle_count
        if group is not None:
            raise ValueError('Choose a face group or individual triangles, not both.')
        if (type(face_ids) is not tuple or not 0 < len(face_ids) < count
                or any(type(index) is not int or not 0 <= index < count for index in face_ids)
                or len(set(face_ids)) != len(face_ids)):
            raise ValueError('Choose distinct mesh faces, but not the entire mesh.')
        selected = np.zeros(count, dtype=bool)
        selected[np.asarray(face_ids, dtype=np.intp)] = True
    else:
        selected = source.group_labels == group if group is not None else None
    report = diagnose_mesh(geometry)
    if (report.non_manifold_edges or report.inconsistent_edges or report.duplicate_faces
            or report.degenerate_faces or report.coincident_vertices):
        raise ValueError('Repair invalid mesh edges, winding, faces or vertices before smoothing.')
    original, faces = geometry.points, geometry.faces
    vectors = _face_vectors(original, faces)
    lengths = np.linalg.norm(vectors, axis=1)
    unit = vectors / lengths[:, None]
    order, _, starts, counts = _edge_incidence(geometry)
    edges = order[starts]
    edge_ids = np.column_stack((faces[edges // 3, edges % 3], faces[edges // 3, (edges + 1) % 3]))
    fixed = counts == 1
    paired = np.flatnonzero(counts == 2)
    first, second = order[starts[paired]] // 3, order[starts[paired] + 1] // 3
    dots = np.einsum('ij,ij->i', unit[first], unit[second])
    fixed[paired] = dots < cos(radians(crease_degrees)) - 1.e-12
    if source.face_groups:
        groups = source.group_labels
        fixed[paired] |= groups[first] != groups[second]

    a, b = edge_ids.T
    adjacency = csr_matrix((np.ones(2 * len(a)), (np.r_[a, b], np.r_[b, a])),
                           shape=(len(original), len(original)))
    degree = np.diff(adjacency.indptr)
    free = degree > 0
    free[edge_ids[fixed].reshape(-1)] = False
    if selected is not None:
        # Even point-only contacts count: moving a shared pole would deform
        # a non-selected triangle if we only pinned shared indexed edges.
        free[faces[~selected].reshape(-1)] = False
    if not np.any(free):
        raise ValueError('There are no movable vertices after protecting mesh borders and creases.')

    points = original.copy()
    # Work in midpoint steps and bound travel relative to the original vertex, not the last pass.
    for _ in range(iterations):
        if cancelled is not None and cancelled():
            return None
        mean = (adjacency @ points)[free] / degree[free, None]
        step = points[free] + .5 * (mean - points[free]) - original[free]
        distances = np.linalg.norm(step, axis=1)
        clipped = distances > max_displacement_mm
        step[clipped] *= (max_displacement_mm / distances[clipped])[:, None]
        candidate = points.copy()
        candidate[free] = original[free] + step
        normals = _face_vectors(candidate, faces)
        projected = np.einsum('ij,ij->i', normals, unit)
        if not np.all(np.isfinite(projected) & (projected > lengths * 1.e-8)):
            raise ValueError('Smoothing would flip or collapse a triangle. Use fewer passes or a smaller limit.')
        if np.array_equal(candidate, points):
            break
        points = candidate
    if cancelled is not None and cancelled():
        return None
    if np.array_equal(points, original):
        raise ValueError('These smoothing settings do not move any vertices.')
    result = TriangleGeometry(points.astype('<f8', copy=False).tobytes(), geometry.indices)
    if diagnose_mesh(result).coincident_vertices:
        raise ValueError('Smoothing would create coincident vertices. Use a smaller limit.')
    return None if cancelled is not None and cancelled() else (result, source.face_groups)
