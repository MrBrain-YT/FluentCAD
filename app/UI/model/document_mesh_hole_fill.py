"""Close one supported planar end opening without changing its indexed rim."""
import numpy as np

from UI.model.document_mesh import TriangleGeometry
from UI.model.document_mesh_cap import _directed_boundary
from UI.model.document_mesh_contours import triangulate_cut_loops
from UI.model.mesh_diagnostics import diagnose_mesh


MAX_FILL_TRIANGLES = 25_000
_MAX_BOUNDARY_EDGES = 2048


def mesh_boundary_loops(geometry):
    if geometry.triangle_count > MAX_FILL_TRIANGLES:
        raise ValueError('Planar hole fill supports up to 25,000 source triangles.')
    report = diagnose_mesh(geometry)
    if (report.non_manifold_edges or report.inconsistent_edges or report.degenerate_faces
            or report.duplicate_faces or report.coincident_vertices):
        raise ValueError('Repair invalid edges, winding, or faces before filling mesh openings.')
    edges = _directed_boundary(geometry.faces, geometry.point_count)
    if not len(edges):
        raise ValueError('The mesh has no open boundary.')
    if len(edges) > _MAX_BOUNDARY_EDGES:
        raise ValueError('The mesh has too many boundary edges to fill.')
    successor = {int(a): int(b) for a, b in edges}
    if len(successor) != len(edges) or set(successor) != set(successor.values()):
        raise ValueError('Mesh openings must be separate, simple boundary loops.')
    remaining = set(successor)
    loops = []
    for start in sorted(successor):
        if start not in remaining:
            continue
        loop = []
        current = start
        while current in remaining:
            remaining.remove(current)
            loop.append(current)
            current = successor[current]
        if current != start or len(loop) < 3:
            raise ValueError('Mesh openings must be separate, simple boundary loops.')
        loops.append(tuple(loop))
    return tuple(loops)


def fill_planar_mesh_hole_copy(source, boundary, *, cancelled=None):
    if cancelled is not None and cancelled():
        return None
    original = source.geometry
    loops = mesh_boundary_loops(original)
    if not isinstance(boundary, tuple) or boundary not in loops:
        raise ValueError('The selected mesh opening is unavailable.')
    points = original.points
    ids = np.asarray(boundary, dtype=np.int64)
    rim = points[ids]
    centered = rim - rim[0]
    _, spreads, frame = np.linalg.svd(centered, full_matrices=False)
    scale = float(spreads[0])
    tolerance = max(1.e-8, scale * 1.e-10)
    if spreads[1] <= tolerance or np.max(np.abs(centered @ frame[2])) > tolerance:
        raise ValueError('Choose a non-degenerate planar mesh opening.')
    # This bounded tool closes exposed end rims only. Reject faces or vertices
    # crossing the plane and coplanar surrounding faces to avoid overlapping
    # an existing sheet (in-plane gaps need a distinct patching operation).
    used = np.unique(original.faces)
    elsewhere = np.setdiff1d(used, ids)
    distances = (points[elsewhere] - rim[0]) @ frame[2]
    if not len(distances) or not (np.all(distances > tolerance) or np.all(distances < -tolerance)):
        raise ValueError('Other mesh vertices must lie strictly to one side of the opening plane.')
    projected = np.column_stack(((points - rim[0]) @ frame[:2].T, np.zeros(len(points))))
    edges = np.column_stack((ids, np.roll(ids, -1)))
    cap = triangulate_cut_loops(projected, edges, 2, cancelled=cancelled)
    if cap is None or cancelled is not None and cancelled():
        return None
    triangles = np.vstack((original.faces, cap))
    result = TriangleGeometry(original.coordinates, triangles.astype('<u4', copy=False).tobytes())
    after = diagnose_mesh(result)
    if (after.boundary_edges != sum(map(len, loops)) - len(boundary) or after.non_manifold_edges
            or after.inconsistent_edges or after.degenerate_faces or after.duplicate_faces):
        raise ValueError('The new cap did not preserve the exact boundary seams.')
    groups = source.face_groups
    if groups:
        groups += np.full(len(cap), source.group_count, dtype='<u4').tobytes()
    return result, groups


def erase_fill_mesh_group_copy(source, group, *, cancelled=None):
    """Replace one connected raised or dented face group with a cap."""
    return _retriangulate_group(source, group, flatten=True, cancelled=cancelled)


def reduce_planar_mesh_group_copy(source, group, *, cancelled=None):
    """Remove redundant interior triangles from one planar indexed disk."""
    return _retriangulate_group(source, group, flatten=False, cancelled=cancelled)


def _retriangulate_group(source, group, *, flatten, cancelled):
    if type(group) is not int or not 0 <= group < source.group_count:
        raise ValueError('Choose one existing face group.')
    if source.geometry.triangle_count > MAX_FILL_TRIANGLES:
        raise ValueError('Erase and Fill supports up to 25,000 mesh triangles.')
    if cancelled is not None and cancelled():
        return None
    mask = source.group_labels == group
    if flatten and mask.all():
        raise ValueError('Select fewer than all face groups.')
    return _retriangulate_region(source, mask, group, flatten=flatten, cancelled=cancelled)


def erase_fill_mesh_faces_copy(source, face_ids, *, cancelled=None):
    """Replace only the selected indexed disk; leave source and exterior faces intact."""
    if cancelled is not None and cancelled():
        return None
    size = source.geometry.triangle_count
    if size > MAX_FILL_TRIANGLES:
        raise ValueError('Erase and Fill supports up to 25,000 mesh triangles.')
    if (type(face_ids) is not tuple or not 0 < len(face_ids) < size
            or any(type(index) is not int or not 0 <= index < size for index in face_ids)
            or len(set(face_ids)) != len(face_ids)):
        raise ValueError('Choose distinct mesh faces, but not the entire mesh.')
    mask = np.zeros(size, dtype=bool)
    mask[np.asarray(face_ids, dtype=np.intp)] = True
    group = None
    if source.face_groups:
        selected = np.unique(source.group_labels[mask])
        group = int(selected[0]) if len(selected) == 1 else source.group_count
    return _retriangulate_region(source, mask, group, flatten=True, cancelled=cancelled, explicit=True)


def _retriangulate_region(source, mask, cap_group, *, flatten, cancelled, explicit=False):
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from UI.model.document_mesh_groups import _paired_faces

    original = source.geometry
    if cancelled is not None and cancelled():
        return None
    report = diagnose_mesh(original)
    if (report.non_manifold_edges or report.inconsistent_edges or report.degenerate_faces
            or report.duplicate_faces or report.coincident_vertices):
        raise ValueError('Repair invalid edges, winding, or faces before filling mesh openings.')
    selected, retained = original.faces[mask], original.faces[~mask]
    count = len(selected)
    left, right = _paired_faces(selected, original.point_count)
    links = coo_matrix((np.ones(len(left)), (left, right)), shape=(count, count)).tocsr()
    if connected_components(links, directed=False, return_labels=False) != 1:
        raise ValueError('Select a single edge-connected mesh patch.' if explicit
                         else 'Erase and Fill needs a single connected face group.')

    from UI.model.document_mesh_cap import _one_loop

    cut = _directed_boundary(selected, original.point_count)
    if len(cut) > _MAX_BOUNDARY_EDGES:
        raise ValueError('The mesh has too many boundary edges to fill.')
    try:
        # The erased patch is bounded by the same rim as the neighboring mesh.
        _one_loop(cut)
    except ValueError as exc:
        raise ValueError('Erase and Fill needs one simple closed rim.') from exc

    original_edges = {tuple(pair) for pair in _directed_boundary(original.faces, original.point_count)}
    retained_edges = {tuple(pair) for pair in _directed_boundary(retained, original.point_count)}
    reverse_cut = {(int(b), int(a)) for a, b in cut}
    if flatten and (not reverse_cut.isdisjoint(original_edges) or retained_edges != original_edges | reverse_cut):
        raise ValueError('The selected patch must be fully surrounded by retained faces.')
    boundary = _one_loop(cut[:, ::-1])
    points = original.points
    rim = points[boundary]
    centered = rim - rim[0]
    _, spreads, frame = np.linalg.svd(centered, full_matrices=False)
    tolerance = max(1.e-8, float(spreads[0]) * 1.e-10)
    if spreads[1] <= tolerance or np.max(np.abs(centered @ frame[2])) > tolerance:
        raise ValueError('Choose a non-degenerate planar mesh opening.')
    patch_vertices = np.unique(selected)
    interior = np.setdiff1d(patch_vertices, boundary)
    if np.isin(retained, interior).any():
        raise ValueError('Patch interior vertices cannot be shared with other face groups.')
    depth = (points[interior] - rim[0]) @ frame[2]
    if flatten:
        elsewhere = np.setdiff1d(np.unique(retained), boundary)
        distances = (points[elsewhere] - rim[0]) @ frame[2]
        if not len(distances) or not (np.all(distances > tolerance) or np.all(distances < -tolerance)):
            raise ValueError('Other mesh vertices must lie strictly to one side of the opening plane.')
        if not len(depth) or not (np.all(depth > tolerance) or np.all(depth < -tolerance)):
            raise ValueError('Choose a raised or dented patch on just one side of its planar rim.')
    elif np.any(np.abs(depth) > tolerance):
        raise ValueError('Choose a planar face group to reduce.')
    if cancelled is not None and cancelled():
        return None
    flat = np.column_stack(((points - rim[0]) @ frame[:2].T, np.zeros(len(points))))
    # Boundary must be one simple loop (checked by triangulation); consistent
    # positive local degree and matching total area rule out folded/overlapping
    # projections. The same check applies to an existing planar patch.
    cap = triangulate_cut_loops(flat, cut[:, ::-1], 2, cancelled=cancelled)
    if cap is None or cancelled is not None and cancelled():
        return None
    from UI.model.document_mesh_contours import _cross

    q = flat[selected, :2]
    edges = q[:, (1, 2, 0)] - q
    area = _cross(edges[:, 0], -edges[:, 2])
    loop = flat[boundary, :2]
    signed = float(_cross(loop, np.roll(loop, -1, axis=0)).sum())
    if ((np.sign(-signed) * area <= tolerance * np.linalg.norm(edges, axis=2).max(axis=1)).any()
            or not np.isclose(area.sum(), -signed, rtol=1.e-9, atol=tolerance**2)):
        raise ValueError('The selected patch folds or does not fill its planar rim exactly once.')
    if not flatten and len(cap) >= len(selected):
        raise ValueError('The planar face group has no redundant triangles.')
    faces = np.vstack((retained, cap))
    used, remapped = np.unique(faces.reshape(-1), return_inverse=True)
    geometry = TriangleGeometry(points[used].astype('<f8', copy=False).tobytes(),
                                remapped.astype('<u4', copy=False).tobytes())
    after = diagnose_mesh(geometry)
    final_boundary = {tuple(pair) for pair in used[_directed_boundary(geometry.faces, geometry.point_count)]}
    if (final_boundary != original_edges or after.non_manifold_edges or after.inconsistent_edges
            or after.degenerate_faces or after.duplicate_faces):
        raise ValueError('The new cap did not preserve the exact boundary seams.')
    if cancelled is not None and cancelled():
        return None
    if cap_group is None:
        return geometry, b''
    labels = np.r_[source.group_labels[~mask], np.full(len(cap), cap_group, dtype='<u4')]
    if explicit:
        # Completely erased labels disappear; preserve the relative order and
        # exact partition of every surviving label, with a mixed cap last.
        _, labels = np.unique(labels, return_inverse=True)
    return geometry, labels.astype('<u4', copy=False).tobytes()
