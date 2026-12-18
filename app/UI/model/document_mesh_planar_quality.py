"""Planar face-group refinement and exact interior diagonal quality optimization."""
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from UI.model.document_mesh import TriangleGeometry
from UI.model.document_mesh_cap import _directed_boundary
from UI.model.document_mesh_groups import _paired_faces
from UI.model.document_mesh_remesh import remesh_edge_length_copy
from UI.model.mesh_diagnostics import diagnose_mesh
from UI.model.mesh_export_quality import _improve_planar_diagonals, _measure


def _planar_group(source, group, cancelled):
    if type(group) is not int or not 0 <= group < source.group_count:
        raise ValueError('Choose an existing planar face group.')
    if source.geometry.triangle_count > 25_000:
        raise ValueError('Planar group editing supports up to 25,000 source triangles.')
    geometry = source.geometry
    report = diagnose_mesh(geometry)
    if any((report.inconsistent_edges, report.non_manifold_edges, report.duplicate_faces,
            report.degenerate_faces, report.coincident_vertices)):
        raise ValueError('Repair invalid edges, winding, or faces before editing planar groups.')
    mask = source.group_labels == group
    patch = geometry.faces[mask]
    count = len(patch)
    if not count:
        raise ValueError('Choose an existing planar face group.')
    if cancelled is not None and cancelled():
        return None
    left, right = _paired_faces(patch, geometry.point_count)
    links = coo_matrix((np.ones(len(left)), (left, right)), shape=(count, count)).tocsr()
    if connected_components(links, directed=False, return_labels=False) != 1:
        raise ValueError('Choose one connected planar face group.')
    points = geometry.points
    base = points[patch[0]]
    normal = np.cross(base[1] - base[0], base[2] - base[0])
    normal /= np.linalg.norm(normal)
    region = points[np.unique(patch)] - base[0]
    tolerance = max(1e-8, float(np.max(np.ptp(region, axis=0))) * 1e-10)
    if np.max(np.abs(region @ normal)) > tolerance:
        raise ValueError('Choose one connected planar face group.')
    return mask


def optimize_planar_group_copy(source, group, *, cancelled=None):
    if cancelled is not None and cancelled():
        return None
    mask = _planar_group(source, group, cancelled)
    if mask is None:
        return None
    geometry = source.geometry
    original = geometry.faces
    points = geometry.points
    _, aspects = _measure(points, original)
    after = _improve_planar_diagonals(points, original, aspects, 0., None, eligible=mask, cancelled=cancelled)
    if after is None or cancelled is not None and cancelled():
        return None
    if np.array_equal(after, original):
        raise ValueError('No interior diagonal improves this planar face group.')
    # The helper preserves pair footprint and rejects an existing replacement
    # edge anywhere in the mesh. Verify the resulting indexed group seam too.
    before_rim = {tuple(edge) for edge in _directed_boundary(original[mask], len(points))}
    after_rim = {tuple(edge) for edge in _directed_boundary(after[mask], len(points))}
    if before_rim != after_rim or not np.array_equal(after[~mask], original[~mask]):
        raise ValueError('Planar optimization could not preserve the exact group seams.')
    return TriangleGeometry(geometry.coordinates, after.astype('<u4', copy=False).tobytes()), source.face_groups


def refine_planar_group_copy(source, group, maximum, *, cancelled=None):
    if cancelled is not None and cancelled():
        return None
    if _planar_group(source, group, cancelled) is None:
        return None
    return remesh_edge_length_copy(source, maximum, group=group, cancelled=cancelled)
