"""Conforming planar export meshes for certified straight-edged right prisms."""
from dataclasses import dataclass
from functools import lru_cache
from itertools import combinations
from math import ceil, cos, floor, isfinite, isqrt, sqrt

import build123d as cad
import numpy as np

from UI.model.mesh_export_quality import _encode_points, _measure
from UI.model.mesh_rectangular_quality import UnsupportedRectangularMesh
from UI.model.mesh_prism_outline import cap_constraints, review_concave_outline
from UI.model.mesh_prism_native_cap import (
    MAX_MULTIPLE_CAP_CORNERS, MULTIPLE_BORE_COUNTS, improve_native_cap, native_cap_quality,
    native_ring_candidate, review_multiple_rings, review_unequal_ring,
)
from UI.model.mesh_prism_ring import review_ring_cap, ring_cap_triangulation, ring_side_pairs


@dataclass(frozen=True)
class ConvexPrism:
    base: np.ndarray
    rise: np.ndarray
    lengths: tuple
    double_area: float
    height: float
    concave_tolerance: float | None = None
    ring_size: int | None = None
    native_cap: tuple = ()
    hole_sizes: tuple[int, ...] = ()


def _side_pairs(count, ring_size=None, hole_sizes=()):
    if hole_sizes:
        result = [(i,(i+1)%ring_size) for i in range(ring_size)]
        offset = ring_size
        for size in hole_sizes:
            result.extend((offset+i, offset+(i-1)%size) for i in range(size))
            offset += size
        return tuple(result)
    if ring_size is not None:
        return ring_side_pairs(ring_size, count-ring_size)
    return tuple((i, (i+1)%count) for i in range(count))


def _vertices(shape):
    return np.asarray([tuple(vertex.center()) for vertex in shape.vertices()], dtype=np.float64)


def _unique_indices(points, corners, tolerance):
    indices = []
    for point in points:
        matches = np.flatnonzero(np.linalg.norm(corners - point, axis=1) <= tolerance)
        if len(matches) != 1:
            raise UnsupportedRectangularMesh('A prism vertex does not match exactly one reviewed corner.')
        indices.append(int(matches[0]))
    if len(set(indices)) != len(indices):
        raise UnsupportedRectangularMesh('The triangular prism has collapsed or duplicate corners.')
    return frozenset(indices)


def _order_convex_cap(points, normal, tolerance):
    origin = min(points, key=lambda point: tuple(point))
    center = origin + (points - origin).mean(axis=0)
    radial = origin - center
    radius = np.linalg.norm(radial)
    if radius <= tolerance:
        raise UnsupportedRectangularMesh('The prism cap does not have a usable ordering frame.')
    x = radial / radius
    y = np.cross(normal, x)
    angles = np.arctan2((points - center) @ y, (points - center) @ x)
    ordered = points[np.argsort(angles, kind='stable')]
    first = next(i for i, point in enumerate(ordered) if np.array_equal(point, origin))
    ordered = np.roll(ordered, -first, axis=0)
    sides = np.roll(ordered, -1, axis=0) - ordered
    for i, side in enumerate(sides):
        inward = np.cross(normal, side)
        distances = (ordered - ordered[i]) @ inward
        others = [j for j in range(len(ordered)) if j not in (i, (i+1) % len(ordered))]
        if not np.all(distances[others] > tolerance * np.linalg.norm(side)):
            raise UnsupportedRectangularMesh('Only strictly convex planar prism caps are supported.')
    return ordered


def _review_frame(solid, corners, edges, records, low, high, tolerance, *, concave=False, ring=False, unequal=False, multiple=False, concave_bores=False):
    low_face, raw = low
    high_face, opposite = high
    axis = -np.asarray(tuple(low_face.normal_at()), dtype=np.float64)
    if np.dot(axis, np.asarray(tuple(high_face.normal_at()))) < 1. - 1.e-10:
        raise UnsupportedRectangularMesh('The cap planes are not parallel and outward.')
    height = float((opposite[0] - raw[0]) @ axis)
    if not isfinite(height) or height <= 1.e-6:
        raise UnsupportedRectangularMesh('The cap planes are too close to refine reliably.')
    rise = height * axis
    def indices(edge, points):
        return tuple(_unique_indices(_vertices(edge), points, tolerance))

    ring_size = None
    hole_sizes = ()
    if multiple:
        base, ring_size, hole_sizes = review_multiple_rings(low_face, high_face, axis, rise, tolerance,
                                                            _order_convex_cap, _unique_indices, concave=concave,
                                                            concave_bores=concave_bores)
    elif ring:
        support = review_unequal_ring if unequal else review_ring_cap
        base, ring_size = support(low_face, high_face, axis, rise, tolerance, _order_convex_cap, _unique_indices)
    else:
        base = (review_concave_outline(low_face, raw, axis, tolerance, indices) if concave
                else _order_convex_cap(raw, axis, tolerance))
    n = len(base)
    pairs = _side_pairs(n, ring_size, hole_sizes)
    outline = np.asarray([base[b] - base[a] for a, b in pairs])
    lengths = tuple(float(value) for value in np.linalg.norm(outline, axis=1))
    if not all(isfinite(value) and value > 1.e-6 for value in lengths):
        raise UnsupportedRectangularMesh('A cap edge is too small to refine reliably.')
    shifted = base - base[0]
    double_area = float(sum(np.cross(shifted[a], shifted[b]) @ axis for a, b in pairs))
    if not isfinite(double_area) or double_area <= 1.e-10:
        raise UnsupportedRectangularMesh('The prism cap is degenerate.')
    expected = np.concatenate((base, base + rise))
    if (_unique_indices(opposite, expected, tolerance) != frozenset(range(n, 2*n))
            or len(_unique_indices(corners, expected, tolerance)) != 2*n):
        raise UnsupportedRectangularMesh('The caps do not form a perpendicular translation.')

    expected_edges = {frozenset(pair) for a, b in pairs for pair in ((a, b), (a+n, b+n), (a, a+n))}
    actual_edges = {_unique_indices(_vertices(edge), expected, tolerance) for edge in edges}
    if expected_edges != actual_edges:
        raise UnsupportedRectangularMesh('The prism has an unexpected native edge graph.')
    expected_faces = {
        frozenset(range(n)): (double_area / 2., -axis),
        frozenset(range(n, 2*n)): (double_area / 2., axis),
    }
    for (a, b), side, length in zip(pairs, outline, lengths, strict=True):
        outward = np.cross(side, axis) / length
        expected_faces[frozenset({a, b, a+n, b+n})] = (length * height, outward)
    for face, points in records:
        key = _unique_indices(points, expected, tolerance)
        area, outward = expected_faces.pop(key, (0., None))
        if (outward is None or len(face.edges()) != len(key)
                or not np.isclose(face.area, area, rtol=1.e-9, atol=1.e-9)
                or np.dot(np.asarray(tuple(face.normal_at())), outward) < 1. - 1.e-10):
            raise UnsupportedRectangularMesh('The prism has a missing or mismatched planar face.')
    if expected_faces or not np.isclose(solid.volume, double_area * height / 2., rtol=1.e-9, atol=1.e-9):
        raise UnsupportedRectangularMesh('The source is not an exact filled prism.')
    cap = (native_ring_candidate(low_face, base, ring_size, axis, tolerance, hole_sizes=hole_sizes)
           if unequal or multiple else ())
    prism = ConvexPrism(base, rise, lengths, double_area, height, tolerance if concave else None, ring_size, cap, hole_sizes)
    if cap:
        _verify_cap_partition(prism, cap, axis)
    return prism


def _review_prism(solid, *, concave=False, ring=False, unequal=False, multiple=False, concave_bores=False):
    faces, edges = tuple(solid.faces()), tuple(solid.edges())
    corners = _vertices(solid)
    n = len(faces) - 2
    minimum, maximum = (9, MAX_MULTIPLE_CAP_CORNERS) if multiple else ((6, 24) if ring else (3, 12))
    if (not minimum <= n <= maximum or len(edges) != 3*n or corners.shape != (2*n, 3) or not solid.is_valid
            or not np.all(np.isfinite(corners))
            or any(edge.geom_type != cad.GeomType.LINE for edge in edges)
            or any(face.geom_type != cad.GeomType.PLANE for face in faces)
            or sum(bool(face.inner_wires()) for face in faces) != (2 if ring or multiple else 0)):
        raise UnsupportedRectangularMesh('The solid does not have the reviewed closed straight-edged prism topology.')
    scale = float(np.max(np.abs(corners)))
    tolerance = max(1.e-8, float(np.spacing(scale)) * 8.)
    if tolerance > 1.e-6:
        raise UnsupportedRectangularMesh('The prism position is too large to certify its topology.')
    records = [(face, _vertices(face)) for face in faces]
    possible = sorted((rec for rec in records if len(rec[1]) == len(rec[0].edges()) == n
                       and (len(rec[0].inner_wires()) in MULTIPLE_BORE_COUNTS if multiple else len(rec[0].inner_wires()) == int(ring))),
                      key=lambda record: tuple(min(map(tuple, record[1]))))
    # Quadrilateral prisms can have several pairs of opposite faces with
    # matching arity. Only accept a pair proved by the full native edge graph.
    for low, high in combinations(possible, 2):
        try:
            return _review_frame(solid, corners, edges, records, low, high, tolerance, concave=concave, ring=ring, unequal=unequal, multiple=multiple,
                                 concave_bores=concave_bores)
        except UnsupportedRectangularMesh:
            continue
    form = ('concave multi-bore' if concave else 'convex multi-bore') if multiple else ('polygonal ring' if ring else ('simple concave' if concave else 'strictly convex'))
    raise UnsupportedRectangularMesh(f'No pair of native caps establishes a {form} right prism.')


def _cap_triangulation(prism, max_aspect):
    points = prism.base
    axis = prism.rise / prism.height
    if prism.native_cap:
        try:
            return native_cap_quality(points, prism.native_cap, axis, max_aspect)
        except UnsupportedRectangularMesh:
            tolerance = max(1.e-8, float(np.spacing(np.max(np.abs(points)))) * 8.)
            triangles = improve_native_cap(points, prism.ring_size, prism.native_cap, axis, tolerance, max_aspect,
                                           hole_sizes=prism.hole_sizes)
            _verify_cap_partition(prism, triangles, axis)
            return native_cap_quality(points, triangles, axis, max_aspect)
    if prism.ring_size is not None:
        longest, triangles = ring_cap_triangulation(points, prism.ring_size, axis, max_aspect)
        _verify_cap_partition(prism, triangles, axis)
        return longest, triangles
    constraints = (cap_constraints(points, axis, prism.concave_tolerance)
                   if prism.concave_tolerance is not None else None)

    @lru_cache(maxsize=None)
    def interval(first, last):
        if last == first + 1:
            return 0., 0., ()
        if constraints is not None and not constraints(first, last):
            return None
        best = None
        for split in range(first+1, last):
            a, b, c = points[[first, split, last]]
            cross = np.cross(b - a, c - a)
            twice_area = float(np.linalg.norm(cross))
            if constraints is not None and float(cross @ axis) <= prism.concave_tolerance * np.linalg.norm(b-a):
                continue
            sides = (b-a, c-b, a-c)
            longest_squared = max(float(vector @ vector) for vector in sides)
            if twice_area <= 0. or longest_squared / twice_area > max_aspect:
                continue
            left, right = interval(first, split), interval(split, last)
            if left is None or right is None:
                continue
            choice = (max(left[0], right[0], sqrt(longest_squared)),
                      max(left[1], right[1], longest_squared / twice_area),
                      ((first, split, last), *left[2], *right[2]))
            if best is None or choice < best:
                best = choice
        return best

    solution = interval(0, len(points)-1)
    if solution is None or len(solution[2]) != len(points)-2:
        raise UnsupportedRectangularMesh('The cap cannot meet the aspect limit without a different lattice.')
    if constraints is not None:
        _verify_cap_partition(prism, solution[2], axis)
    return solution[0], solution[2]


def _verify_cap_partition(prism, facets, axis):
    owners = {}
    for index, facet in enumerate(facets):
        for edge in zip(facet, (*facet[1:], facet[0]), strict=True):
            if edge in owners:
                raise UnsupportedRectangularMesh('The cap triangulation does not conserve its exact boundary.')
            owners[edge] = index
    n = len(prism.base)
    outline = set(_side_pairs(n, prism.ring_size, prism.hole_sizes))
    boundary = {(a, b) for a, b in owners if (b, a) not in owners}
    if boundary != outline:
        raise UnsupportedRectangularMesh('The cap triangulation does not conserve its exact boundary.')

    # Require one edge-connected surface with the native loop count.
    # This is checked on the small cap, not on the potentially large lattice.
    holes = len(prism.hole_sizes) or int(prism.ring_size is not None)
    used = {vertex for edge in owners for vertex in edge}
    edge_count = (len(owners) + len(boundary)) // 2
    if used != set(range(n)) or len(used) - edge_count + len(facets) != 1 - holes:
        raise UnsupportedRectangularMesh('The cap triangulation does not conserve its native bore topology.')
    next_faces = [set() for _ in facets]
    for (a, b), index in owners.items():
        opposite = owners.get((b, a))
        if opposite is not None:
            next_faces[index].add(opposite)
    visited, pending = set(), [0]
    while pending:
        index = pending.pop()
        if index not in visited:
            visited.add(index)
            pending.extend(next_faces[index] - visited)
    if len(visited) != len(facets):
        raise UnsupportedRectangularMesh('The cap triangulation is not edge-connected.')
    a, b, c = prism.base[np.asarray(facets)].transpose(1, 0, 2)
    areas = np.cross(b - a, c - a) @ axis
    if np.any(areas <= 0.) or not np.isclose(areas.sum(), prism.double_area, rtol=1.e-9, atol=1.e-9):
        raise UnsupportedRectangularMesh('The cap triangulation does not conserve its oriented area.')


def _cap_facets_count(corners, ring, hole_count=0):
    return corners + 2 * (hole_count or int(ring)) - 2


def _triangle_count(n, k, corners=3, *, ring=False, hole_count=0):
    return 2*_cap_facets_count(corners,ring,hole_count)*n*n + 2*corners*n*k


def _grid_counts(prism, max_edge, max_aspect, budget, cap=None):
    longest, shortest = max(prism.lengths), min(prism.lengths)
    corners = len(prism.base)
    cap_edge, _ = _cap_triangulation(prism, max_aspect) if cap is None else cap
    if max_aspect < 2.:
        raise UnsupportedRectangularMesh('The right-triangle side lattice cannot meet the aspect limit.')
    stretch = (max_aspect + sqrt((max_aspect - 2.) * (max_aspect + 2.))) / 2.
    if longest / shortest > stretch**2:
        raise UnsupportedRectangularMesh('The side lengths need incompatible lattice spacings.')
    first = max(1, ceil(cap_edge / max_edge)) if max_edge is not None else 1
    best = None
    ring = prism.ring_size is not None
    holes = len(prism.hole_sizes)
    denominator = 2*_cap_facets_count(corners,ring,holes)
    for intervals in range(first, isqrt(max(0, budget)//denominator)+1):
        if best is not None and _triangle_count(intervals, 1, corners, ring=ring, hole_count=holes) >= best[0]:
            break
        smallest_height = longest / (intervals * stretch)
        largest_height = shortest * stretch / intervals
        if max_edge is not None:
            span = longest / intervals
            if span >= max_edge:
                continue
            largest_height = min(largest_height, sqrt((max_edge - span) * (max_edge + span)))
        lower = max(1, ceil(prism.height / largest_height))
        upper = min(floor(prism.height / smallest_height),
                    (budget - denominator*intervals**2)//(2*corners*intervals))
        if lower <= upper:
            candidate = _triangle_count(intervals, lower, corners, ring=ring, hole_count=holes), intervals, lower
            if best is None or candidate < best:
                best = candidate
    if best is None:
        raise UnsupportedRectangularMesh('No prism grid satisfies the aspect, edge and triangle budget.')
    return best[1:]


def _grid(prism, n, k, cap_facets=None):
    points, facets, owners, vertices = [], [], [], {}
    corner_count = len(prism.base)
    if cap_facets is None:
        _, cap_facets = _cap_triangulation(prism, float('inf'))
    basis = prism.base - prism.base[0]

    def vertex(weights, layer):
        # Sparse integer barycentric weights encode a point identically on
        # both sides of any cap diagonal or along a cap/side boundary.
        coords = tuple(sorted((i, weight) for i, weight in weights if weight))
        key = coords, layer
        if key not in vertices:
            point = sum((basis[i] * (weight / n) for i, weight in coords), np.zeros(3))
            vertices[key] = len(points)
            points.append(prism.base[0] + point + (layer / k) * prism.rise)
        return vertices[key]

    for a, b, c in cap_facets:
        def cap_vertex(u, v, layer):
            return vertex(((a, n-u-v), (b, u), (c, v)), layer)

        for u in range(n):
            for v in range(n - u):
                cells = [((u, v), (u+1, v), (u, v+1))]
                if u + v + 1 < n:
                    cells.append(((u+1, v), (u+1, v+1), (u, v+1)))
                for cell in cells:
                    facets.append(tuple(cap_vertex(s, t, 0) for s, t in reversed(cell)))
                    facets.append(tuple(cap_vertex(s, t, k) for s, t in cell))
                    owners.extend((0, 1))

    for side, (a, b) in enumerate(_side_pairs(corner_count, prism.ring_size, prism.hole_sizes)):

        def side_vertex(station, layer):
            return vertex(((a, n-station), (b, station)), layer)

        for station in range(n):
            for layer in range(k):
                p, q = side_vertex(station, layer), side_vertex(station+1, layer)
                r, s = side_vertex(station+1, layer+1), side_vertex(station, layer+1)
                facets.extend(((p, q, r), (p, r, s)))
                owners.extend((side+2, side+2))
    return np.asarray(points), np.asarray(facets, dtype=np.int64), np.asarray(owners, dtype=np.int8)


def _review_output(prism, points, facets, owners, format_name, max_edge, max_aspect, deviation, angle):
    encoded = _encode_points(points, format_name)
    displacement = float(np.linalg.norm(encoded.astype(np.float64) - points, axis=1).max())
    if displacement > deviation:
        raise UnsupportedRectangularMesh('The output format cannot hold the prism within the requested surface deviation.')
    if len(np.unique(encoded, axis=0)) != len(encoded):
        raise UnsupportedRectangularMesh('The prism grid collapses distinct vertices at the output precision.')
    edges, aspects = _measure(encoded, facets)
    if (max_edge is not None and float(edges.max()) > max_edge) or float(aspects.max()) > max_aspect:
        raise UnsupportedRectangularMesh('The quantized prism mesh exceeds the requested edge or aspect limit.')
    lift = prism.rise / prism.height
    outline = np.asarray([prism.base[b] - prism.base[a] for a, b in _side_pairs(len(prism.base), prism.ring_size, prism.hole_sizes)])
    normals = np.vstack((-lift, lift, np.cross(outline, lift) / np.asarray(prism.lengths)[:, None]))
    a, b, c = encoded[facets].astype(np.float64).transpose(1, 0, 2)
    crosses = np.cross(b - a, c - a)
    if np.any(np.einsum('ij,ij->i', crosses, normals[owners])
              < max(1.e-10, cos(angle)) * np.linalg.norm(crosses, axis=1)):
        raise UnsupportedRectangularMesh('The encoded prism mesh changes a face orientation beyond the requested tolerance.')
    origin = prism.base[0]
    volume = float(np.einsum('ij,ij->', a - origin, np.cross(b - origin, c - origin)) / 6.)
    exact_volume = prism.double_area * prism.height / 2.
    area = prism.double_area + prism.height * sum(prism.lengths)
    if volume <= 0. or abs(volume - exact_volume) > max(1.e-8, exact_volume * 1.e-9, 2. * area * displacement):
        raise UnsupportedRectangularMesh('The output mesh no longer encloses the reviewed prism volume.')
    return encoded, facets


def convex_prism_quality_grid(solid, format_name, max_edge, max_aspect, budget, deviation, angle):
    return _prism_quality_grid(_review_prism(solid), format_name, max_edge, max_aspect, budget, deviation, angle)


def concave_prism_quality_grid(solid, format_name, max_edge, max_aspect, budget, deviation, angle):
    return _prism_quality_grid(_review_prism(solid, concave=True), format_name, max_edge, max_aspect,
                               budget, deviation, angle)


def ring_prism_quality_grid(solid, format_name, max_edge, max_aspect, budget, deviation, angle):
    routes = ({}, {'unequal': True}, {'multiple': True},
              {'multiple': True, 'concave': True}, {'multiple': True, 'concave_bores': True})
    for route in routes:
        try:
            prism = _review_prism(solid, ring=True, **route)
        except UnsupportedRectangularMesh:
            continue
        return _prism_quality_grid(prism, format_name, max_edge, max_aspect, budget, deviation, angle)
    raise UnsupportedRectangularMesh('No certified native polygonal ring topology fits the solid.')


def _prism_quality_grid(prism, format_name, max_edge, max_aspect, budget, deviation, angle):
    cap = _cap_triangulation(prism, max_aspect)
    intervals, layers = _grid_counts(prism, max_edge, max_aspect, budget, cap)
    points, facets, owners = _grid(prism, intervals, layers, cap[1])
    if len(facets) != _triangle_count(intervals, layers, len(prism.base), ring=prism.ring_size is not None,
                                      hole_count=len(prism.hole_sizes)):
        raise UnsupportedRectangularMesh('The prism lattice failed its facet budget witness.')
    try:
        return _review_output(prism, points, facets, owners, format_name, max_edge, max_aspect, deviation, angle)
    except UnsupportedRectangularMesh:
        raise
    except ValueError as error:
        raise UnsupportedRectangularMesh(str(error)) from error
