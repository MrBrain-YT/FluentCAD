"""Close planar mesh boundaries with consistently wound faces."""
import numpy as np

from UI.model.document_mesh import TriangleGeometry
from UI.model.document_mesh_contours import triangulate_cut_loops
from UI.model.mesh_diagnostics import diagnose_mesh


_UNSUPPORTED = 'Fill needs one simple convex cut loop.'


def _directed_boundary(faces, stride):
    edges = np.concatenate((faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]))
    keys = np.minimum(edges[:, 0], edges[:, 1]).astype(np.int64) * stride + np.maximum(edges[:, 0], edges[:, 1])
    order = np.argsort(keys)
    changes = np.r_[True, np.diff(keys[order]) != 0, True]
    boundary = changes[:-1] & changes[1:]
    return edges[order[boundary]]


def _one_loop(boundary):
    if len(boundary) < 3:
        raise ValueError(_UNSUPPORTED)
    successor = {int(left): int(right) for left, right in boundary}
    if len(successor) != len(boundary) or len(set(successor.values())) != len(boundary):
        raise ValueError(_UNSUPPORTED)
    start = min(successor)
    loop = [start]
    for _ in range(len(boundary) - 1):
        next_vertex = successor.get(loop[-1])
        if next_vertex is None or next_vertex == start:
            raise ValueError(_UNSUPPORTED)
        loop.append(next_vertex)
    if successor.get(loop[-1]) != start:
        raise ValueError(_UNSUPPORTED)
    return np.asarray(loop, dtype=np.int64)


def _cross(a, b):
    return a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]


def close_planar_cut(geometry, axis, offset, *, indexed_only=False, cancelled=None):
    """Preserve every indexed seam edge, including collinear subdivisions."""
    if cancelled is not None and cancelled():
        return None
    points = geometry.points
    faces = geometry.faces
    edges = _directed_boundary(faces, len(points))
    if not len(edges) or np.any(points[edges, axis] != offset):
        raise ValueError('Only edges on the cut plane can be filled.')
    cap_points, cap = points, None
    if not indexed_only:
        try:
            cap_points, cap = _convex_cap(points, edges, axis, offset)
        except ValueError:
            pass
    if cap is None:
        cap = triangulate_cut_loops(points, edges, axis, cancelled=cancelled)
        if cap is None:
            return None
    if cancelled is not None and cancelled():
        return None
    result = TriangleGeometry(cap_points.astype('<f8', copy=False).tobytes(),
                              np.vstack((faces, cap)).astype('<u4', copy=False).tobytes())
    if diagnose_mesh(result).issues:
        raise ValueError('The filled cut could not be verified as closed.')
    return result


def _convex_cap(points, edges, axis, offset):
    loop = _one_loop(edges)
    plane = np.delete(points[loop], axis, axis=1)
    center = plane[0] + (plane - plane[0]).mean(axis=0)
    radial = plane - center
    following = np.roll(radial, -1, axis=0)
    cross = _cross(radial, following)
    if not ((cross > 0).all() or (cross < 0).all()):
        raise ValueError(_UNSUPPORTED)
    turns = np.arctan2(cross, np.einsum('ij,ij->i', radial, following))
    if not np.isclose(abs(turns.sum()), 2 * np.pi, rtol=0, atol=1e-8):
        raise ValueError(_UNSUPPORTED)
    edges_2d = following - radial
    oriented = _cross(edges_2d, np.roll(edges_2d, -1, axis=0)) * np.sign(cross[0])
    longest_squared = float(np.max(np.einsum('ij,ij->i', edges_2d, edges_2d)))
    if (oriented < -64 * np.finfo(float).eps * longest_squared).any():
        raise ValueError(_UNSUPPORTED)
    center3 = np.insert(center, axis, offset)
    new_index = len(points)
    # Reverse the existing directed edge at the seam.
    cap = np.column_stack((np.roll(loop, -1), loop, np.full(len(loop), new_index)))
    return np.vstack((points, center3)), cap
