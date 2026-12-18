"""Signed enclosed volume of indexed triangulation in a stable local frame."""
import math

import numpy as np


def _signed_volume(points, faces, origin):
    shifted = np.asarray(points, dtype=float) - np.asarray(origin, dtype=float)
    vertices = shifted[np.asarray(faces)]
    pieces = np.einsum('ij,ij->i', vertices[:, 0], np.cross(vertices[:, 1], vertices[:, 2]))
    if not np.isfinite(pieces).all():
        raise ValueError('The signed mesh volume is not finite.')
    return math.fsum(map(float, pieces)) / 6.


def _prism_cap_proof(source, group, cancelled):
    """Prove a complete outward cap, matching lateral walls and native volume."""
    from UI.model.document_mesh_cap import _directed_boundary, _one_loop
    from UI.model.document_mesh_contours import _cross, _reject_intersections
    from UI.model.mesh_diagnostics import diagnose_mesh

    def stop():
        return cancelled is not None and cancelled()

    unsupported = 'Choose a complete planar cap of a straight closed convex prism.'
    if type(group) is not int or not 0 <= group < source.group_count:
        raise ValueError(unsupported)
    if stop():
        return None
    original = source.geometry
    if original.triangle_count > 25_000 or diagnose_mesh(original).issues:
        raise ValueError(unsupported)
    points, faces = original.points, original.faces
    cap = faces[source.group_labels == group]
    if not len(cap) or not np.array_equal(np.unique(faces), np.arange(len(points))):
        raise ValueError(unsupported)
    anchor = points[cap[0, 0]]
    span = np.max(np.ptp(points, axis=0))
    tolerance = max(1e-8, float(span) * 1e-10)
    ab, ac = points[cap[0, 1:]] - anchor
    normal = np.cross(ab, ac)
    if np.linalg.norm(normal) <= tolerance * max(np.linalg.norm(ab), np.linalg.norm(ac)):
        raise ValueError(unsupported)
    normal /= np.linalg.norm(normal)
    u = ab / np.linalg.norm(ab)
    v = np.cross(normal, u)
    offsets = (points - anchor) @ normal
    top = np.abs(offsets) <= tolerance
    height = -float(np.min(offsets))
    bottom = np.abs(offsets + height) <= tolerance
    if height <= 8*tolerance or not (top | bottom).all() or not top[cap].all():
        raise ValueError(unsupported)
    is_top = top[faces].all(axis=1)
    is_bottom = bottom[faces].all(axis=1)
    if (not np.array_equal(is_top, source.group_labels == group) or not is_bottom.any()):
        raise ValueError(unsupported)
    base = faces[is_bottom]
    cap_rim = _one_loop(_directed_boundary(cap, len(points)))
    base_rim = _one_loop(_directed_boundary(base, len(points)))
    if not 3 <= len(cap_rim) <= 128 or len(base_rim) != len(cap_rim):
        raise ValueError(unsupported)

    planar = np.column_stack(((points - anchor) @ u, (points - anchor) @ v))
    rim = planar[cap_rim]
    width = np.max(np.ptp(rim, axis=0))
    if width <= tolerance:
        raise ValueError(unsupported)
    indices = np.arange(len(rim))
    pairs = np.column_stack((indices, np.roll(indices, -1)))
    if not _reject_intersections(rim / width, pairs, cancelled):
        return None
    edges = np.roll(rim, -1, axis=0) - rim
    if (_cross(edges, np.roll(edges, -1, axis=0)) <= tolerance * np.linalg.norm(edges, axis=1)).any():
        raise ValueError(unsupported)
    matches = np.linalg.norm(rim[:, None, :] - planar[base_rim][None, :, :], axis=2) <= tolerance
    if not ((matches.sum(axis=0) == 1).all() and (matches.sum(axis=1) == 1).all()):
        raise ValueError(unsupported)
    paired = base_rim[matches.argmax(axis=1)]
    walls = [set((int(a), int(b), int(paired[i]), int(paired[(i + 1) % len(paired)])))
             for i, (a, b) in enumerate(zip(cap_rim, np.roll(cap_rim, -1), strict=True))]
    wall_lookup = {}
    for i, corners in enumerate(walls):
        for vertex in corners:
            wall_lookup.setdefault(vertex, set()).add(i)

    counts = np.zeros(len(walls), dtype=np.int64)
    areas = np.zeros(len(walls))
    for j, face in enumerate(faces[~(is_top | is_bottom)]):
        if j % 32 == 0 and stop():
            return None
        a, b, c = map(int, face)
        subjects = wall_lookup.get(a, set()) & wall_lookup.get(b, set()) & wall_lookup.get(c, set())
        if len(subjects) != 1:
            raise ValueError(unsupported)
        i, = subjects
        counts[i] += 1
        areas[i] += np.linalg.norm(np.cross(points[b] - points[a], points[c] - points[a])) / 2.
    if not (counts == 2).all() or not np.allclose(areas, height * np.linalg.norm(edges, axis=1), rtol=1e-9, atol=tolerance**2):
        raise ValueError(unsupported)
    twice_area = float(_cross(rim, np.roll(rim, -1, axis=0)).sum())
    for portion, sign in ((cap, 1), (base, -1)):
        a, b, c = planar[portion].transpose(1, 0, 2)
        areas2 = sign * _cross(b-a, c-a)
        if (areas2 <= 0.).any() or not np.isclose(areas2.sum(), twice_area, rtol=1e-9, atol=tolerance**2):
            raise ValueError(unsupported)
    source_volume = _signed_volume(points, faces, anchor)
    if not math.isclose(source_volume, twice_area * height / 2., rel_tol=1e-9, abs_tol=tolerance**3):
        raise ValueError(unsupported)
    if stop():
        return None
    return top, is_top, cap_rim, normal, anchor, height, twice_area, tolerance, source_volume


def translate_prism_cap_copy(source, group, distance, *, cancelled=None):
    """Move a complete convex cap of a straight indexed prism along its normal."""
    from UI.model.document_mesh import TriangleGeometry
    from UI.model.mesh_diagnostics import diagnose_mesh

    if type(distance) not in (int, float) or not -1e6 <= distance <= 1e6 or distance == 0.:
        raise ValueError('Enter a nonzero prism cap offset within 1,000,000 mm.')
    proof = _prism_cap_proof(source, group, cancelled)
    if proof is None:
        return None
    top, _, _, normal, anchor, height, twice_area, tolerance, _ = proof
    if height + distance <= 8*tolerance:
        raise ValueError('The offset would collapse or invert the prism.')
    original = source.geometry
    faces = original.faces
    points = original.points
    vertices = points.copy()
    vertices[top] += distance * normal
    result = TriangleGeometry(vertices.astype('<f8', copy=False).tobytes(), original.indices)
    if diagnose_mesh(result).issues or not math.isclose(_signed_volume(vertices, faces, anchor),
                                                         twice_area * (height + distance) / 2.,
                                                         rel_tol=1e-9, abs_tol=tolerance**3):
        raise ValueError('The prism cap offset did not preserve a valid closed mesh.')
    return None if cancelled is not None and cancelled() else (result, source.face_groups)


def combine_prism_caps_copy(first, cap_first, second, cap_second, *, cancelled=None):
    """Join two straight closed prisms at opposed caps with exactly matching rims."""
    from UI.model.document_mesh import TriangleGeometry
    from UI.model.mesh_diagnostics import diagnose_mesh

    if first.identity == second.identity:
        raise ValueError('Choose two different prism meshes.')
    error = 'Choose opposing prism caps with exactly matching complete rims.'
    left = _prism_cap_proof(first, cap_first, cancelled)
    if left is None:
        return None
    right = _prism_cap_proof(second, cap_second, cancelled)
    if right is None:
        return None
    _, top_left, rim_left, normal_left, anchor, _, _, tol_left, volume_left = left
    _, top_right, rim_right, normal_right, _, _, _, tol_right, volume_right = right
    points_left, points_right = first.geometry.points, second.geometry.points
    seam_map = {tuple(points_left[i]): int(i) for i in rim_left}
    right_keys = [tuple(points_right[i]) for i in rim_right]
    if (set(right_keys) != seam_map.keys() or len(right_keys) != len(seam_map)
            or np.dot(normal_left, normal_right) > -1. + 1e-10):
        raise ValueError(error)
    mapping = np.arange(len(points_right), dtype=np.int64) + len(points_left)
    mapping[rim_right] = [seam_map[key] for key in right_keys]
    # Check reversed order along every indexed rim edge, not just point-set equality.
    a = {tuple(pair) for pair in zip(rim_left, np.roll(rim_left, -1), strict=True)}
    reverse = mapping[rim_right][::-1]
    b = {tuple(pair) for pair in zip(reverse, np.roll(reverse, -1), strict=True)}
    if a != b:
        raise ValueError(error)
    # Both proof witnesses bound the interiors between their parallel caps.
    # Require the two retained non-seam layers strictly on opposite sides.
    tol = max(tol_left, tol_right)
    on_left = (points_left - anchor) @ normal_left
    on_right = (points_right - anchor) @ normal_left
    if not (np.any(on_left < -tol) and np.any(on_right > tol)
            and np.max(on_left) <= tol and np.min(on_right) >= -tol):
        raise ValueError(error)
    joined = np.vstack((first.geometry.faces[~top_left], mapping[second.geometry.faces[~top_right]]))
    points = np.vstack((points_left, points_right))
    vertices, remapped = np.unique(joined, return_inverse=True)
    geometry = TriangleGeometry(points[vertices].astype('<f8', copy=False).tobytes(),
                                remapped.astype('<u4', copy=False).tobytes())
    volume = _signed_volume(geometry.points, geometry.faces, anchor)
    if diagnose_mesh(geometry).issues or not math.isclose(volume, volume_left + volume_right,
                                                         rel_tol=1e-9, abs_tol=tol**3):
        raise ValueError('The prism union did not form one valid closed mesh.')
    # The canonical output relabels surviving groups densely, but never merges
    # a group from the first source with a group from the second source.
    split_labels = np.r_[first.group_labels[~top_left],
                         second.group_labels[~top_right] + first.group_count]
    _, compact = np.unique(split_labels, return_inverse=True)
    if cancelled is not None and cancelled():
        return None
    return geometry, compact.astype('<u4', copy=False).tobytes()
