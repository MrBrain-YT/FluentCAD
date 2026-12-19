"""Adaptive conforming resampling of indexed triangles at a physical edge length."""
import math

import numpy as np

from UI.model.document_mesh import MAX_POINTS, TriangleGeometry
from UI.model.mesh_diagnostics import diagnose_mesh


MAX_REMESH_TRIANGLES = 50_000
_MAX_PASSES = 16
MAX_SUBDIVISION_LEVEL = 3
_EDGE_ORDER = np.array([[0, 1], [1, 2], [2, 0]])


def _normal(points, triangles):
    a, b, c = points[triangles].transpose(1, 0, 2)
    return np.cross(b - a, c - a)


def _bad(report):
    return (report.non_manifold_edges or report.inconsistent_edges or report.duplicate_faces
            or report.degenerate_faces or report.coincident_vertices)


def _split_triangles(points, triangles, mids):
    """Triangulate the 8 possible edge masks without moving any original vertex."""
    n = len(triangles)
    masks = (mids >= 0) @ np.array([1, 2, 4])
    rows = np.empty((n, 4, 3), dtype=np.int64)
    counts = np.count_nonzero(mids >= 0, axis=1) + 1
    rows[:, 0] = triangles
    for head in range(3):
        head_mask = 1 << head
        following_mask = 1 << ((head + 1) % 3)
        order = (head + np.arange(3)) % 3
        for two in (False, True):
            chosen = masks == (head_mask | following_mask if two else head_mask)
            if not chosen.any():
                continue
            a, b, c = triangles[chosen][:, order].T
            ab, bc, _ = mids[chosen][:, order].T
            if not two:
                rows[chosen, 0] = np.column_stack((a, ab, c))
                rows[chosen, 1] = np.column_stack((ab, b, c))
                continue
            # The shared corner is forced. Use the shorter of the two
            # remaining legal diagonals, avoiding narrow triangles where possible.
            first = points[a] - points[bc]
            second = points[ab] - points[c]
            diagonal = np.einsum('ij,ij->i', first, first) <= np.einsum('ij,ij->i', second, second)
            rows[chosen, 0] = np.column_stack((ab, b, bc))
            rows[chosen, 1] = np.column_stack((a, ab, np.where(diagonal, bc, c)))
            rows[chosen, 2] = np.column_stack((np.where(diagonal, a, ab), bc, c))
    full = masks == 7
    a, b, c = triangles[full].T
    ab, bc, ca = mids[full].T
    rows[full] = np.stack((np.column_stack((a, ab, ca)), np.column_stack((ab, b, bc)),
                           np.column_stack((ca, bc, c)), np.column_stack((ab, bc, ca))), axis=1)
    return rows[np.arange(4) < counts[:, None]], np.repeat(np.arange(n), counts)


def remesh_edge_length_copy(source, limit, *, group=None, cancelled=None):
    """Refine long edges, including exact stitches into neighboring face groups.

    This supported mode reduces local edge lengths, not triangle count.
    Parent facets and face groups are preserved, with no smoothing or welding.
    """
    if type(limit) not in (int, float) or not math.isfinite(limit) or not 1.e-6 <= limit <= 1.e9:
        raise ValueError('Enter a positive maximum edge length within the supported range.')
    return _refine_mesh(source, limit=limit, group=group, cancelled=cancelled)


def subdivide_mesh_copy(source, levels, *, cancelled=None):
    if type(levels) is not int or not 1 <= levels <= MAX_SUBDIVISION_LEVEL:
        raise ValueError('Choose between one and three subdivision levels.')
    if source.geometry.triangle_count * 4**levels > MAX_REMESH_TRIANGLES:
        raise ValueError('The subdivided mesh may not contain more than 50,000 triangles.')
    return _refine_mesh(source, levels=levels, cancelled=cancelled)


def _refine_mesh(source, *, limit=None, levels=None, group=None, cancelled=None):
    geometry = source.geometry
    if levels is None and geometry.triangle_count >= MAX_REMESH_TRIANGLES:
        raise ValueError('Adaptive Remesh supports fewer than 50,000 source triangles.')
    if group is not None and (type(group) is not int or not 0 <= group < source.group_count):
        raise ValueError('Choose a valid face group to remesh.')
    if cancelled is not None and cancelled():
        return None
    report = diagnose_mesh(geometry)
    if _bad(report):
        raise ValueError('Repair invalid faces, edges, or coincident vertices before remeshing.')
    points, triangles = geometry.points, geometry.faces.astype(np.int64)
    labels = source.group_labels if source.face_groups else None
    boundary = report.boundary_edges
    for iteration in range(levels if levels is not None else _MAX_PASSES + 1):
        if cancelled is not None and cancelled():
            return None
        n = len(triangles)
        directed = triangles[:, _EDGE_ORDER]
        stride = len(points)
        keys = directed.min(axis=2) * stride + directed.max(axis=2)
        if levels is not None:
            marked = np.unique(keys)
        else:
            sizes = np.linalg.norm(points[directed[:, :, 1]] - points[directed[:, :, 0]], axis=2)
            selected = np.ones(n, dtype=bool) if group is None else labels == group
            marked = np.unique(keys[(sizes > limit * (1. + 1.e-12)) & selected[:, None]])
            if not len(marked):
                if not iteration:
                    raise ValueError('The selected mesh already meets this maximum edge length.')
                break
            if iteration == _MAX_PASSES:
                raise ValueError('The target edge length exceeds the supported refinement depth.')
        ids = np.searchsorted(marked, keys)
        split = marked[np.minimum(ids, len(marked) - 1)] == keys
        count = n + np.count_nonzero(split)
        if count > MAX_REMESH_TRIANGLES or stride + len(marked) > MAX_POINTS:
            raise ValueError('Mesh refinement would exceed the supported mesh limits.'
                             if levels is not None else 'Adaptive Remesh would exceed the supported mesh limits.')
        # A marked edge appears once on the outer boundary and twice inside.
        boundary += 2 * len(marked) - np.count_nonzero(split)
        base, end = points[marked // stride], points[marked % stride]
        midpoint_points = base + (end - base) / 2.
        expanded = np.concatenate((points, midpoint_points))
        output, origins = _split_triangles(expanded, triangles, np.where(split, ids + stride, -1))
        old_normal = _normal(points, triangles)
        new_normal = _normal(expanded, output)
        old_area = np.linalg.norm(old_normal, axis=1)
        new_area = np.linalg.norm(new_normal, axis=1)
        if (np.any(np.einsum('ij,ij->i', old_normal[origins], new_normal) <= 0.)
                or not np.allclose(np.bincount(origins, weights=new_area, minlength=n), old_area,
                                   rtol=1.e-8, atol=1.e-18)):
            raise ValueError('Remesh could not preserve the original facet geometry.')
        points, triangles = expanded, output
        if labels is not None:
            labels = labels[origins]
    if cancelled is not None and cancelled():
        return None
    result = TriangleGeometry(points.astype('<f8', copy=False).tobytes(), triangles.astype('<u4', copy=False).tobytes())
    after = diagnose_mesh(result)
    if (_bad(after) or after.boundary_edges != boundary or after.minimum != report.minimum
            or after.maximum != report.maximum or not math.isclose(after.area_mm2, report.area_mm2, rel_tol=1.e-8)):
        raise ValueError('The refined mesh did not preserve the original surface and seams.')
    groups = labels.astype('<u4', copy=False).tobytes() if labels is not None else b''
    return result, groups
