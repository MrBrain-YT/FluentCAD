"""Lossless copy operations on indexed mesh shells and face groups."""
import numpy as np

from UI.model.document_mesh import MAX_MESHES, TriangleGeometry
from UI.model.mesh_diagnostics import diagnose_mesh


MAX_SHELL_SOURCE_TRIANGLES = 50_000


def reverse_mesh_copy(source, *, cancelled=None):
    if cancelled is not None and cancelled():
        return None
    geometry = source.geometry
    faces = geometry.faces[:, (0, 2, 1)]
    return TriangleGeometry(geometry.coordinates, faces.astype('<u4', copy=False).tobytes()), source.face_groups


def _edge_incidence(geometry):
    # Joining requires a shared indexed edge, not just geometric proximity or a shared vertex.
    faces = geometry.faces
    stride = geometry.point_count
    first = faces.reshape(-1).astype(np.int64)
    following = faces[:, (1, 2, 0)].reshape(-1).astype(np.int64)
    keys = np.minimum(first, following)*stride + np.maximum(first, following)
    order = np.argsort(keys, kind='stable')
    ordered = keys[order]
    breaks = np.r_[0, np.flatnonzero(ordered[:-1] != ordered[1:]) + 1, len(order)]
    return order, first > following, breaks[:-1], np.diff(breaks)


def _shell_labels(geometry, cancelled):
    n = geometry.triangle_count
    order, _, starts, counts = _edge_incidence(geometry)
    if np.any(counts > 2):
        raise ValueError('Repair non-manifold edges before separating shells.')
    pairs = starts[counts == 2]
    graph = np.arange(n, dtype=np.int64)
    rank = np.zeros(n, dtype=np.uint8)

    def root(index):
        while graph[index] != index:
            graph[index] = graph[graph[index]]
            index = graph[index]
        return index

    for i, (a, b) in enumerate(zip(order[pairs] // 3, order[pairs + 1] // 3, strict=True)):
        if i % 1024 == 0 and cancelled is not None and cancelled():
            return None
        a, b = root(a), root(b)
        if a != b:
            if rank[a] < rank[b]:
                a, b = b, a
            graph[b] = a
            if rank[a] == rank[b]:
                rank[a] += 1
    roots = np.fromiter((root(i) for i in range(n)), dtype=np.int64, count=n)
    _, locations, inverse = np.unique(roots, return_index=True, return_inverse=True)
    by_first = np.empty(len(locations), dtype=np.int64)
    by_first[np.argsort(locations)] = np.arange(len(locations))
    return by_first[inverse]


def separate_mesh_copy(source, *, scope='shells', limit=MAX_MESHES, cancelled=None):
    if scope not in ('shells', 'groups'):
        raise ValueError('Choose separation by connected shells or by face groups.')
    if type(limit) is not int or not 1 <= limit <= MAX_MESHES:
        raise ValueError('The document mesh limit has been reached.')
    if source.geometry.triangle_count > MAX_SHELL_SOURCE_TRIANGLES:
        raise ValueError('Mesh separation supports up to 50,000 source triangles.')
    if cancelled is not None and cancelled():
        return None
    geometry = source.geometry
    report = diagnose_mesh(geometry)
    if report.degenerate_faces or report.duplicate_faces:
        raise ValueError('Repair degenerate or duplicate faces before separating the mesh.')
    if scope == 'groups' and not source.face_groups:
        raise ValueError('Generate at least two face groups first.')
    labels = _shell_labels(geometry, cancelled) if scope == 'shells' else source.group_labels
    if labels is None:
        return None
    count = int(labels.max()) + 1
    if count < 2:
        raise ValueError('The mesh has only one connected shell or face group in this mode.')
    if count > limit:
        raise ValueError('Separating this mesh would exceed the document mesh limit.')
    output = []
    for group in range(count):
        if cancelled is not None and cancelled():
            return None
        output.append(_compact_faces(source, labels == group))
    return tuple(output)


def _compact_faces(source, mask):
    selected = source.geometry.faces[mask]
    used, new_faces = np.unique(selected.reshape(-1), return_inverse=True)
    copy = TriangleGeometry(source.geometry.points[used].astype('<f8', copy=False).tobytes(),
                            new_faces.astype('<u4', copy=False).tobytes())
    if not source.face_groups:
        return copy, b''
    _, local_labels = np.unique(source.group_labels[mask], return_inverse=True)
    return copy, local_labels.astype('<u4', copy=False).tobytes()


def remove_small_shells_copy(source, percent, *, cancelled=None, allow_unchanged=False):
    """Remove whole disconnected islands below a relative surface area, not isolated facets."""
    if type(percent) not in (int, float) or not .001 <= percent <= 99.:
        raise ValueError('Enter an area threshold between 0.001% and 99%.')
    geometry = source.geometry
    if geometry.triangle_count > MAX_SHELL_SOURCE_TRIANGLES:
        raise ValueError('Small shell removal supports up to 50,000 source triangles.')
    if cancelled is not None and cancelled():
        return None
    report = diagnose_mesh(geometry)
    if report.degenerate_faces or report.duplicate_faces or report.non_manifold_edges:
        raise ValueError('Repair invalid faces or edges before removing small shells.')
    labels = _shell_labels(geometry, cancelled)
    if labels is None:
        return None
    count = int(labels.max()) + 1
    if count < 2:
        if allow_unchanged:
            return source.geometry, source.face_groups, 0
        raise ValueError('The mesh has no separate shell to remove.')
    a, b, c = geometry.points[geometry.faces].transpose(1, 0, 2)
    doubled_area = np.linalg.norm(np.cross(b - a, c - a), axis=1)
    areas = np.bincount(labels, weights=doubled_area, minlength=count)
    keep = areas >= areas.max() * (percent / 100.)
    removed = int(np.count_nonzero(~keep))
    if not removed:
        if allow_unchanged:
            return source.geometry, source.face_groups, 0
        raise ValueError('No shell is smaller than the selected area threshold.')
    if cancelled is not None and cancelled():
        return None
    geometry, groups = _compact_faces(source, keep[labels])
    return geometry, groups, removed



MAX_ORIENT_SHELLS = 64


def orient_closed_shells_copy(source, *, cancelled=None, allow_unchanged=False):
    """Make neighboring edges consistent and orient isolated closed shells outward.

    Reject touching or overlapping shell bounds: positive volume on every
    shell would incorrectly flip a potential inner cavity, and this tool
    does not infer a solid's nesting semantics.
    """
    geometry = source.geometry
    if geometry.triangle_count > MAX_SHELL_SOURCE_TRIANGLES:
        raise ValueError('Closed shell orientation supports up to 50,000 source triangles.')
    if cancelled is not None and cancelled():
        return None
    report = diagnose_mesh(geometry)
    if (report.boundary_edges or report.non_manifold_edges or report.duplicate_faces
            or report.degenerate_faces or report.coincident_vertices):
        raise ValueError('Orient Closed Mesh Shells needs closed, manifold shells without duplicate or degenerate geometry.')
    points, faces = geometry.points, geometry.faces
    order, backwards, starts, counts = _edge_incidence(geometry)
    if not np.all(counts == 2):
        raise ValueError('Every edge must belong to exactly two triangles.')
    left, right = order[starts], order[starts + 1]
    different = backwards[left] == backwards[right]
    adjacency = [[] for _ in faces]
    for a, b, delta in zip(left // 3, right // 3, different, strict=True):
        adjacency[a].append((b, delta))
        adjacency[b].append((a, delta))
    flipped = np.full(len(faces), -1, dtype=np.int8)
    bounds = []
    visited = 0
    for seed in range(len(faces)):
        if flipped[seed] >= 0:
            continue
        if len(bounds) >= MAX_ORIENT_SHELLS:
            raise ValueError('Orient Closed Mesh Shells supports up to 64 disjoint shells.')
        flipped[seed] = 0
        stack = [seed]
        component = []
        while stack:
            face = stack.pop()
            component.append(face)
            visited += 1
            if visited % 512 == 0 and cancelled is not None and cancelled():
                return None
            for neighbor, delta in adjacency[face]:
                value = flipped[face] ^ delta
                if flipped[neighbor] < 0:
                    flipped[neighbor] = value
                    stack.append(neighbor)
                elif flipped[neighbor] != value:
                    raise ValueError('The shell has contradictory face orientation.')
        ids = np.asarray(component, dtype=np.int64)
        vertices = points[faces[ids]]
        lo, hi = vertices.min(axis=(0, 1)), vertices.max(axis=(0, 1))
        if any(np.all(np.minimum(hi, old_hi) >= np.maximum(lo, old_lo)) for old_lo, old_hi in bounds):
            raise ValueError('Shell bounds touch or overlap. Orient these shells separately.')
        bounds.append((lo, hi))
        local = vertices - (lo + hi) / 2.
        a, b, c = local.transpose(1, 0, 2)
        det = np.einsum('ij,ij->i', a, np.cross(b, c))
        signed = float(np.sum(np.where(flipped[ids], -det, det)))
        magnitude = float(np.sum(np.abs(det)))
        if not np.isfinite(signed) or abs(signed) <= max(1.e-24, magnitude * 1.e-12):
            raise ValueError('A shell has no reliable enclosed volume to orient.')
        if signed < 0:
            flipped[ids] ^= 1
    if cancelled is not None and cancelled():
        return None
    changed = np.flatnonzero(flipped)
    if not len(changed):
        if allow_unchanged:
            return source.geometry, source.face_groups
        raise ValueError('All closed shells already have consistent outward normals.')
    result = faces.copy()
    result[changed] = faces[changed][:, (0, 2, 1)]
    return TriangleGeometry(geometry.coordinates, result.astype('<u4', copy=False).tobytes()), source.face_groups
