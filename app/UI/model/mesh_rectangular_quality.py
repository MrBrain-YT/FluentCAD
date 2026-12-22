"""Conforming exact planar grid for reviewed orthogonal rectangular solids.

The ordinary native tessellation is still authoritative for all other solids.
A box can be remeshed without approximating a curved face or moving a crease:
the three shared integer edge subdivisions identify all six boundary grids.
The candidate is useful for elongated planar stock where edge flips and
uniform triangle splitting cannot remove high aspect ratio.
"""
from itertools import product
from math import ceil, floor, isfinite, sqrt

import build123d as cad
import numpy as np


class UnsupportedRectangularMesh(ValueError):
    """The source or requested aspect bound is outside the reviewed recipe."""


def _corners_of_face(face, corner_indices):
    vertices = tuple(face.vertices())
    if len(vertices) != 4 or len(face.edges()) != 4:
        raise UnsupportedRectangularMesh('A rectangular face needs four straight boundary edges.')
    result = set()
    for vertex in vertices:
        point = np.asarray(tuple(vertex.center()), dtype=float)
        candidates = [i for i, corner in corner_indices.items() if np.linalg.norm(point - corner) <= 1.e-7]
        if len(candidates) != 1:
            raise UnsupportedRectangularMesh('A face does not use a unique rectangular corner.')
        result.add(candidates[0])
    if len(result) != 4:
        raise UnsupportedRectangularMesh('The rectangular face has duplicate corners.')
    return frozenset(result)


def _review_box(solid):
    """Recover a right-handed frame from actual topological edges, not bounds."""
    vertices, edges, faces = tuple(solid.vertices()), tuple(solid.edges()), tuple(solid.faces())
    if (len(vertices), len(edges), len(faces)) != (8, 12, 6) or not solid.is_valid:
        raise UnsupportedRectangularMesh('Only a closed six-face orthogonal rectangular solid is supported.')
    if any(edge.geom_type != cad.GeomType.LINE for edge in edges) or any(
            face.geom_type != cad.GeomType.PLANE for face in faces):
        raise UnsupportedRectangularMesh('The rectangular quality grid requires planar faces and straight edges.')
    points = np.asarray([tuple(vertex.center()) for vertex in vertices], dtype=float)
    if not np.all(np.isfinite(points)):
        raise UnsupportedRectangularMesh('The source has nonfinite coordinates.')
    # Deterministic base corner, regardless of enumeration of native vertices.
    origin = min(points, key=lambda point: tuple(point))
    incident = []
    for edge in edges:
        ends = tuple(np.asarray(tuple(vertex.center()), dtype=float) for vertex in edge.vertices())
        if len(ends) != 2:
            raise UnsupportedRectangularMesh('A box edge needs two endpoints.')
        match = [i for i, point in enumerate(ends) if np.linalg.norm(point - origin) <= 1.e-8]
        if len(match) == 1:
            incident.append(ends[1-match[0]] - origin)
        elif match:
            raise UnsupportedRectangularMesh('The rectangular solid has a collapsed edge.')
    if len(incident) != 3:
        raise UnsupportedRectangularMesh('The source corner does not have three independent edges.')
    incident.sort(key=lambda vector: tuple(vector))
    frame = np.asarray(incident, dtype=float)
    lengths = np.linalg.norm(frame, axis=1)
    if np.any(lengths <= 1.e-6):
        raise UnsupportedRectangularMesh('A rectangular side is too small to refine reliably.')
    axes = frame / lengths[:, None]
    if not np.allclose(axes @ axes.T, np.eye(3), rtol=0., atol=1.e-10):
        raise UnsupportedRectangularMesh('The rectangular frame is not orthogonal.')
    if np.linalg.det(axes) < 0:
        frame[[1, 2]] = frame[[2, 1]]
        lengths[[1, 2]] = lengths[[2, 1]]
        axes[[1, 2]] = axes[[2, 1]]
    corners = {index: origin + np.asarray(index) @ frame for index in product((0, 1), repeat=3)}
    if any(sum(np.linalg.norm(point - corner) <= 1.e-7 for point in points) != 1
           for corner in corners.values()):
        raise UnsupportedRectangularMesh('The native vertices do not form the reviewed rectangular frame.')
    expected_edges = {frozenset((a, b)) for a in corners for b in corners
                      if sum(x != y for x, y in zip(a, b, strict=True)) == 1}
    actual_edges = set()
    for edge in edges:
        indices = []
        for vertex in edge.vertices():
            point = np.asarray(tuple(vertex.center()))
            matches = [index for index, corner in corners.items() if np.linalg.norm(point - corner) <= 1.e-7]
            if len(matches) != 1:
                raise UnsupportedRectangularMesh('The native edge does not match the reviewed box frame.')
            indices.append(matches[0])
        actual_edges.add(frozenset(indices))
    if actual_edges != expected_edges:
        raise UnsupportedRectangularMesh('The native box has a different boundary edge graph.')
    expected_faces = {}
    for axis in range(3):
        others = [i for i in range(3) if i != axis]
        area = lengths[others[0]] * lengths[others[1]]
        for side in (0, 1):
            key = frozenset(index for index in corners if index[axis] == side)
            expected_faces[key] = (area, axes[axis] * (1 if side else -1))
    found = set()
    for face in faces:
        key = _corners_of_face(face, corners)
        if key not in expected_faces or key in found or face.inner_wires():
            raise UnsupportedRectangularMesh('The box has a missing or nonrectangular face.')
        area, normal = expected_faces[key]
        if (not np.isclose(face.area, area, rtol=1.e-9, atol=1.e-9)
                or np.dot(np.asarray(tuple(face.normal_at())), normal) < 1. - 1.e-10):
            raise UnsupportedRectangularMesh('The native face area or orientation does not match the box.')
        found.add(key)
    volume = float(np.prod(lengths))
    if not isfinite(volume) or not np.isclose(solid.volume, volume, rtol=1.e-9, atol=1.e-9):
        raise UnsupportedRectangularMesh('The source is not an exact filled rectangular solid.')
    return origin, frame, lengths


def _triangle_count(counts):
    a, b, c = map(int, counts)
    return 4 * (a*b + b*c + c*a)


def _grid_measure(lengths, counts):
    steps = lengths / counts
    pairs = ((0, 1), (1, 2), (2, 0))
    diameter = max(sqrt(steps[a]**2 + steps[b]**2) for a, b in pairs)
    aspect = max(steps[a]/steps[b] + steps[b]/steps[a] for a, b in pairs)
    return diameter, aspect


def _counts(lengths, max_edge, max_aspect, budget):
    """Review integral grids, choosing the fewest facets satisfying both bounds.

    The output-coordinate encoding is checked separately. For any rectangular
    cell the right-triangle aspect is r+1/r, so this recipe cannot establish
    aspect below two. We do not silently relax the requested bound.
    """
    if max_aspect < 2.:
        raise UnsupportedRectangularMesh('A right-triangle rectangular grid cannot meet aspect below two.')
    smallest = float(min(lengths))
    if not isfinite(smallest):
        raise UnsupportedRectangularMesh('The rectangular size is not representable.')
    target = smallest
    if max_edge is not None:
        target = min(target, max_edge / sqrt(2.))
    # Search scale factors using each axis as the integer anchor. Rounded
    # subdivision counts of the other directions are tried on both sides.
    # Bound the candidates and reject before allocating a large grid.
    best = None
    for axis in range(3):
        start = max(1, ceil(float(lengths[axis]) / target))
        if start > budget:
            continue
        for anchor in range(start, min(start + 96, budget + 1)):
            spacing = lengths[axis] / anchor
            options = []
            for other in range(3):
                if other == axis:
                    options.append((anchor,))
                else:
                    value = float(lengths[other] / spacing)
                    options.append(tuple(sorted({max(1, floor(value)), max(1, ceil(value))})))
            for counts in product(*options):
                total = _triangle_count(counts)
                if total > budget or best is not None and total >= best[0]:
                    continue
                diameter, aspect = _grid_measure(lengths, np.asarray(counts))
                if (aspect <= max_aspect and (max_edge is None or diameter <= max_edge)):
                    best = total, counts
            if best is not None and anchor > best[0]:
                break
    if best is None:
        raise UnsupportedRectangularMesh('No rectangular quality grid fits the requested bounds and export budget.')
    return best[1]


def _grid(origin, frame, counts):
    """Share each boundary vertex by exact integer address, orient outward."""
    points, triangles, index_by_address = [], [], {}
    counts = tuple(map(int, counts))

    def vertex(address):
        address = tuple(address)
        if address not in index_by_address:
            index_by_address[address] = len(points)
            fraction = np.asarray(address, dtype=float) / counts
            points.append(origin + fraction @ frame)
        return index_by_address[address]

    for axis in range(3):
        # Cyclic order has positive normal in a right-handed frame.
        u, v = (axis + 1) % 3, (axis + 2) % 3
        for side in (0, counts[axis]):
            for i in range(counts[u]):
                for j in range(counts[v]):
                    corners = []
                    for du, dv in ((0, 0), (1, 0), (1, 1), (0, 1)):
                        address = [0, 0, 0]
                        address[axis], address[u], address[v] = side, i+du, j+dv
                        corners.append(vertex(address))
                    if side == 0:
                        corners.reverse()
                    a, b, c, d = corners
                    triangles.extend(((a, b, c), (a, c, d)))
    if len(triangles) != _triangle_count(counts):
        raise UnsupportedRectangularMesh('The conforming rectangular grid is incomplete.')
    return np.asarray(points, dtype=np.float64), np.asarray(triangles, dtype=np.int64)


def rectangular_quality_grid(solid, format_name, max_edge, max_aspect, budget):
    from UI.model.mesh_export_quality import _encode_points, _measure

    origin, frame, lengths = _review_box(solid)
    counts = _counts(lengths, max_edge, max_aspect, budget)
    points, facets = _grid(origin, frame, counts)
    encoded = _encode_points(points, format_name)
    if len(np.unique(encoded, axis=0)) != len(points):
        raise UnsupportedRectangularMesh('The rectangular quality grid collapses at output precision.')
    try:
        edges, aspects = _measure(encoded, facets)
    except ValueError as exc:
        raise UnsupportedRectangularMesh('The rectangular quality grid degenerates at output precision.') from exc
    if (float(aspects.max()) > max_aspect
            or max_edge is not None and float(edges.max()) > max_edge):
        raise UnsupportedRectangularMesh('The rectangular quality grid cannot meet encoded bounds.')
    # Independently check all triangles have positively oriented boundary
    # normals and signed enclosed volume, using translated coordinates to
    # avoid cancellation for far-from-origin stock.
    local = encoded.astype(np.float64) - origin
    a, b, c = local[facets].transpose(1, 0, 2)
    normals = np.cross(b-a, c-a)
    volume = np.einsum('ij,ij->i', a, np.cross(b, c)).sum() / 6.
    expected = float(np.prod(lengths))
    # Output rounding, not the native geometry, determines the allowed error.
    # Strictly reject large quantization distortions.
    if not np.isclose(volume, expected, rtol=2.e-5, atol=1.e-8):
        raise UnsupportedRectangularMesh('The rectangular quality grid changes volume at output precision.')
    norm_lengths = np.linalg.norm(normals, axis=1)
    if not np.all(np.isfinite(norm_lengths)) or np.any(norm_lengths <= 0):
        raise UnsupportedRectangularMesh('The rectangular quality grid contains an invalid normal.')
    unit_normals = normals / norm_lengths[:, None]
    axes = frame / lengths[:, None]
    stations = local @ axes.T
    next_triangle = 0
    coordinate_scale = max(float(np.max(np.abs(encoded))), 1.)
    coordinate_tolerance = (4. * np.finfo(np.float32).eps * coordinate_scale
                            if format_name == 'stl-binary' else
                            2.e-7 if format_name == '3mf' else 1.e-9)
    for axis in range(3):
        u, v = (axis + 1) % 3, (axis + 2) % 3
        quantity = 2 * counts[u] * counts[v]
        for side in (0, 1):
            section = slice(next_triangle, next_triangle + quantity)
            face_vertices = facets[section]
            if (np.max(np.abs(stations[face_vertices, axis] - lengths[axis] * side)) > coordinate_tolerance
                    or np.min(unit_normals[section] @ (axes[axis] * (1 if side else -1))) < 1. - 2.e-5
                    or not np.isclose(norm_lengths[section].sum() / 2., lengths[u] * lengths[v],
                                      rtol=2.e-5, atol=1.e-8)):
                raise UnsupportedRectangularMesh('The encoded grid does not preserve the oriented native face.')
            next_triangle += quantity
    if next_triangle != len(facets):
        raise UnsupportedRectangularMesh('The rectangular quality grid is missing a native face.')
    return encoded, facets
