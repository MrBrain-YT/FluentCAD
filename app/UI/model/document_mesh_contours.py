"""Triangulate bounded planar cut loops without creating or shifting seam vertices."""
import numpy as np
from vtkmodules.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray, vtk_to_numpy
from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData
from vtkmodules.vtkFiltersGeneral import vtkContourTriangulator


_BAD_SEAM = 'Fill needs simple cut contours without crossings or touching loops.'
_MAX_EDGES = 2048
_MAX_LOOPS = 24


def _cross(a, b):
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


def _closed_loop_count(edges):
    successor = {int(left): int(right) for left, right in edges}
    if len(successor) != len(edges) or set(successor) != set(successor.values()):
        raise ValueError(_BAD_SEAM)
    unseen = set(successor)
    loop_count = 0
    while unseen:
        start = next(iter(unseen))
        current = start
        vertices = 0
        while current in unseen:
            unseen.remove(current)
            vertices += 1
            current = successor[current]
        if current != start or vertices < 3:
            raise ValueError(_BAD_SEAM)
        loop_count += 1
        if loop_count > _MAX_LOOPS:
            raise ValueError('The cut has too many contours to fill.')
    return loop_count


def _reject_intersections(points, edges, cancelled):
    a, b = points[edges].transpose(1, 0, 2)
    lo, hi = np.minimum(a, b), np.maximum(a, b)
    epsilon = 128 * np.finfo(float).eps
    direction = b - a
    successor = {int(left): i for i, (left, _right) in enumerate(edges)}
    adjacent = direction[[successor[int(right)] for _left, right in edges]]
    if ((np.abs(_cross(direction, adjacent)) <= epsilon)
            & (np.einsum('ij,ij->i', direction, adjacent) < -epsilon)).any():
        raise ValueError(_BAD_SEAM)
    for i, (start, end) in enumerate(edges):
        if i % 64 == 0 and cancelled is not None and cancelled():
            return False
        rest = edges[i + 1:]
        candidates = ((rest != start) & (rest != end)).all(axis=1)
        candidates &= ((lo[i] - epsilon <= hi[i + 1:]) & (lo[i + 1:] - epsilon <= hi[i])).all(axis=1)
        if not candidates.any():
            continue
        c, d = a[i + 1:][candidates], b[i + 1:][candidates]
        ab, cd = b[i] - a[i], d - c
        s, t = _cross(ab, c - a[i]), _cross(ab, d - a[i])
        u, v = _cross(cd, a[i] - c), _cross(cd, b[i] - c)
        first = ((s <= epsilon) & (t >= -epsilon)) | ((t <= epsilon) & (s >= -epsilon))
        second = ((u <= epsilon) & (v >= -epsilon)) | ((v <= epsilon) & (u >= -epsilon))
        if (first & second).any():
            raise ValueError(_BAD_SEAM)
    return True


def triangulate_cut_loops(points, directed_edges, axis, *, cancelled=None):
    if not 3 <= len(directed_edges) <= _MAX_EDGES:
        raise ValueError('The cut has too many contour edges to fill.')
    # The cap must run opposite the clipped side along each existing edge.
    edges = directed_edges[:, ::-1]
    vertex_ids, ids = np.unique(edges.ravel(), return_inverse=True)
    ids = ids.reshape(-1, 2)
    _closed_loop_count(ids)
    plane = points[vertex_ids][:, [(axis + 1) % 3, (axis + 2) % 3]]
    plane = plane - plane[0]
    scale = np.max(np.abs(plane))
    if scale <= 0.:
        raise ValueError(_BAD_SEAM)
    plane /= scale
    if not _reject_intersections(plane, ids, cancelled):
        return None
    signed_area = float(_cross(plane[ids[:, 0]], plane[ids[:, 1]]).sum())
    if abs(signed_area) <= 128 * np.finfo(float).eps:
        raise ValueError(_BAD_SEAM)
    vtk_points = vtkPoints()
    vtk_points.SetData(numpy_to_vtk(np.column_stack((plane, np.zeros(len(plane)))), deep=True))
    lines = vtkCellArray()
    lines.SetData(numpy_to_vtkIdTypeArray(np.arange(0, 2 * (len(ids) + 1), 2, dtype=np.int64), deep=True),
                  numpy_to_vtkIdTypeArray(ids.astype(np.int64, copy=False).ravel(), deep=True))
    section = vtkPolyData()
    section.SetPoints(vtk_points)
    section.SetLines(lines)
    vtk_triangles = vtkCellArray()
    if not vtkContourTriangulator.TriangulateContours(section, 0, len(ids), vtk_triangles,
                                                      (0., 0., float(np.sign(signed_area)))):
        raise ValueError(_BAD_SEAM)
    if cancelled is not None and cancelled():
        return None
    if (np.diff(vtk_to_numpy(vtk_triangles.GetOffsetsArray())) != 3).any():
        raise ValueError(_BAD_SEAM)
    triangles = vtk_to_numpy(vtk_triangles.GetConnectivityArray()).reshape(-1, 3).copy()
    a, b, c = plane[triangles].transpose(1, 0, 2)
    area = _cross(b - a, c - a)
    if not len(area) or (area == 0).any() or not np.isclose(np.abs(area).sum(), abs(signed_area), atol=1e-10, rtol=1e-9):
        raise ValueError(_BAD_SEAM)
    reverse = area * signed_area < 0
    triangles[reverse] = triangles[reverse, ::-1]
    return vertex_ids[triangles]
