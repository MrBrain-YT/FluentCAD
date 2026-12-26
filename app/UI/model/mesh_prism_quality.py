"""Conforming planar export mesh for a certified convex right prism."""
from dataclasses import dataclass
from functools import lru_cache
from itertools import combinations
from math import ceil, cos, floor, isfinite, isqrt, sqrt

import build123d as cad
import numpy as np

from UI.model.mesh_export_quality import _encode_points, _measure
from UI.model.mesh_rectangular_quality import UnsupportedRectangularMesh


@dataclass(frozen=True)
class ConvexPrism:
    base: np.ndarray
    rise: np.ndarray
    lengths: tuple
    double_area: float
    height: float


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


def _review_frame(solid, corners, edges, records, low, high, tolerance):
    low_face, raw = low
    high_face, opposite = high
    axis = -np.asarray(tuple(low_face.normal_at()), dtype=np.float64)
    if np.dot(axis, np.asarray(tuple(high_face.normal_at()))) < 1. - 1.e-10:
        raise UnsupportedRectangularMesh('The cap planes are not parallel and outward.')
    height = float((opposite[0] - raw[0]) @ axis)
    if not isfinite(height) or height <= 1.e-6:
        raise UnsupportedRectangularMesh('The cap planes are too close to refine reliably.')
    rise = height * axis
    base = _order_convex_cap(raw, axis, tolerance)
    n = len(base)
    outline = np.roll(base, -1, axis=0) - base
    lengths = tuple(float(value) for value in np.linalg.norm(outline, axis=1))
    if not all(isfinite(value) and value > 1.e-6 for value in lengths):
        raise UnsupportedRectangularMesh('A cap edge is too small to refine reliably.')
    shifted = base - base[0]
    double_area = float(np.sum(np.cross(shifted, np.roll(shifted, -1, axis=0)), axis=0) @ axis)
    if not isfinite(double_area) or double_area <= 1.e-10:
        raise UnsupportedRectangularMesh('The prism cap is degenerate.')
    expected = np.concatenate((base, base + rise))
    if (_unique_indices(opposite, expected, tolerance) != frozenset(range(n, 2*n))
            or len(_unique_indices(corners, expected, tolerance)) != 2*n):
        raise UnsupportedRectangularMesh('The caps do not form a perpendicular translation.')

    pairs = tuple((index, (index+1) % n) for index in range(n))
    expected_edges = {frozenset(pair) for a, b in pairs for pair in ((a, b), (a+n, b+n), (a, a+n))}
    actual_edges = {_unique_indices(_vertices(edge), expected, tolerance) for edge in edges}
    if expected_edges != actual_edges:
        raise UnsupportedRectangularMesh('The prism has an unexpected native edge graph.')
    expected_faces = {
        frozenset(range(n)): (double_area / 2., -axis),
        frozenset(range(n, 2*n)): (double_area / 2., axis),
    }
    for (a, b), length in zip(pairs, lengths, strict=True):
        outward = np.cross(outline[a], axis) / length
        expected_faces[frozenset({a, b, a+n, b+n})] = (length * height, outward)
    for face, points in records:
        key = _unique_indices(points, expected, tolerance)
        area, outward = expected_faces.pop(key, (0., None))
        if (outward is None or len(face.edges()) != len(key)
                or not np.isclose(face.area, area, rtol=1.e-9, atol=1.e-9)
                or np.dot(np.asarray(tuple(face.normal_at())), outward) < 1. - 1.e-10):
            raise UnsupportedRectangularMesh('The prism has a missing or mismatched planar face.')
    if expected_faces or not np.isclose(solid.volume, double_area * height / 2., rtol=1.e-9, atol=1.e-9):
        raise UnsupportedRectangularMesh('The source is not an exact filled convex prism.')
    return ConvexPrism(base, rise, lengths, double_area, height)


def _review_prism(solid):
    faces, edges = tuple(solid.faces()), tuple(solid.edges())
    corners = _vertices(solid)
    n = len(faces) - 2
    if (not 3 <= n <= 12 or len(edges) != 3*n or corners.shape != (2*n, 3) or not solid.is_valid
            or not np.all(np.isfinite(corners))
            or any(edge.geom_type != cad.GeomType.LINE for edge in edges)
            or any(face.geom_type != cad.GeomType.PLANE or face.inner_wires() for face in faces)):
        raise UnsupportedRectangularMesh('Only closed straight-edged prisms with up to twelve cap vertices are supported.')
    scale = float(np.max(np.abs(corners)))
    tolerance = max(1.e-8, float(np.spacing(scale)) * 8.)
    if tolerance > 1.e-6:
        raise UnsupportedRectangularMesh('The prism position is too large to certify its topology.')
    records = [(face, _vertices(face)) for face in faces]
    possible = sorted((rec for rec in records if len(rec[1]) == len(rec[0].edges()) == n),
                      key=lambda record: tuple(min(map(tuple, record[1]))))
    # Quadrilateral prisms can have several pairs of opposite faces with
    # matching arity. Only accept a pair proved by the full native edge graph.
    for low, high in combinations(possible, 2):
        try:
            return _review_frame(solid, corners, edges, records, low, high, tolerance)
        except UnsupportedRectangularMesh:
            continue
    raise UnsupportedRectangularMesh('No pair of native caps establishes a strictly convex right prism.')


def _cap_triangulation(prism, max_aspect):
    points = prism.base

    @lru_cache(maxsize=None)
    def interval(first, last):
        if last == first + 1:
            return 0., 0., ()
        best = None
        for split in range(first+1, last):
            a, b, c = points[[first, split, last]]
            twice_area = float(np.linalg.norm(np.cross(b - a, c - a)))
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
        raise UnsupportedRectangularMesh('The convex cap cannot meet the aspect limit without a different lattice.')
    return solution[0], solution[2]


def _triangle_count(n, k, corners=3):
    return 2*(corners - 2)*n*n + 2*corners*n*k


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
    denominator = 2*(corners - 2)
    for intervals in range(first, isqrt(max(0, budget)//denominator)+1):
        if best is not None and _triangle_count(intervals, 1, corners) >= best[0]:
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
            candidate = _triangle_count(intervals, lower, corners), intervals, lower
            if best is None or candidate < best:
                best = candidate
    if best is None:
        raise UnsupportedRectangularMesh('No convex prism grid satisfies the aspect, edge and triangle budget.')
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

    for a in range(corner_count):
        b = (a+1) % corner_count

        def side_vertex(station, layer):
            return vertex(((a, n-station), (b, station)), layer)

        for station in range(n):
            for layer in range(k):
                p, q = side_vertex(station, layer), side_vertex(station+1, layer)
                r, s = side_vertex(station+1, layer+1), side_vertex(station, layer+1)
                facets.extend(((p, q, r), (p, r, s)))
                owners.extend((a+2, a+2))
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
    outline = np.roll(prism.base, -1, axis=0) - prism.base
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
    prism = _review_prism(solid)
    cap = _cap_triangulation(prism, max_aspect)
    intervals, layers = _grid_counts(prism, max_edge, max_aspect, budget, cap)
    points, facets, owners = _grid(prism, intervals, layers, cap[1])
    if len(facets) != _triangle_count(intervals, layers, len(prism.base)):
        raise UnsupportedRectangularMesh('The convex prism lattice failed its facet budget witness.')
    try:
        return _review_output(prism, points, facets, owners, format_name, max_edge, max_aspect, deviation, angle)
    except UnsupportedRectangularMesh:
        raise
    except ValueError as error:
        raise UnsupportedRectangularMesh(str(error)) from error
