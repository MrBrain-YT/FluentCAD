"""Use an isolated native cap mesh only as a candidate for an exact polygon ring."""

from collections import defaultdict
from itertools import combinations
from math import radians

import build123d as cad
import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy

from UI.model.mesh_prism_outline import (
    _local_cap, _on_segment, _segments_touch, _strictly_inside, review_concave_wire,
)
from UI.model.mesh_rectangular_quality import UnsupportedRectangularMesh


# This limits the pairwise boundary and triangle-edge certificates;
# admitting another bore never raises the total native corner budget.
MULTIPLE_BORE_COUNTS = range(2, 5)
MAX_MULTIPLE_CAP_CORNERS = 36


def _positions(wire):
    return np.asarray([tuple(v.center()) for v in wire.vertices()], dtype=np.float64)


def _cycles(face, axis, tolerance, order):
    hole, = face.inner_wires()
    return tuple(order(_positions(wire), axis, tolerance) for wire in (face.outer_wire(), hole))


def review_unequal_ring(low, high, axis, rise, tolerance, order, index_points):
    outer, inner = _cycles(low, axis, tolerance, order)
    if not all(3 <= len(points) <= 12 for points in (outer, inner)) or len(outer) == len(inner):
        raise UnsupportedRectangularMesh('The native cap route requires two unequal bounded convex wires.')
    base = np.concatenate((outer, inner))
    n = len(outer)
    local = _local_cap(base, axis)
    if not all(_strictly_inside(local[:n], point, 4. * tolerance) for point in local[n:]):
        raise UnsupportedRectangularMesh('The inner wire is not strictly contained in the native cap.')
    opposite = base + rise
    top_outer, top_inner = _cycles(high, axis, tolerance, order)
    if (index_points(top_outer, opposite, tolerance) != frozenset(range(n))
            or index_points(top_inner, opposite, tolerance) != frozenset(range(n, len(base)))):
        raise UnsupportedRectangularMesh('The native top and bottom have different polygonal walls.')
    return base, n


def _loop_ranges(total, outer_count, hole_sizes=()):
    holes = hole_sizes or (total - outer_count,)
    sizes = (outer_count, *holes)
    if sum(sizes) != total or not all(3 <= n <= 12 for n in sizes):
        raise UnsupportedRectangularMesh('The native cap loop partition does not match its reviewed corners.')
    ends = np.cumsum((0, *sizes))
    return tuple(range(int(a), int(b)) for a,b in zip(ends[:-1], ends[1:], strict=True))


def _loop_arrays(points, outer_count, hole_sizes):
    return tuple(points[span.start:span.stop] for span in _loop_ranges(len(points), outer_count, hole_sizes))


def _strict_loop_separation(first, second, tolerance):
    # Convex native holes may not share an edge or even touch at a corner.
    # A strictly separating supporting line must exist on one loop.
    for a, b in ((first,second),(second,first)):
        for p,q in zip(a,np.roll(a,-1,axis=0),strict=True):
            step = q-p
            outward = np.asarray((step[1],-step[0]))/np.linalg.norm(step)
            if np.all((b-p)@outward > tolerance):
                return True
    return False


def _loop_edges(loop):
    return tuple(zip(loop, np.roll(loop, -1, axis=0), strict=True))


def _boundaries_touch(first, second, tolerance):
    right = _loop_edges(second)
    return any(_segments_touch(a, b, c, d, tolerance)
               for a, b in _loop_edges(first) for c, d in right)


def _simple_loops_separate(first, second, tolerance):
    # For two proved simple cycles, without boundary intersections the
    # only other overlap is containment. It suffices to test one point
    # of each cycle after every edge pair has cleared contact.
    return (not _boundaries_touch(first, second, tolerance)
            and not _strictly_inside(first, second[0], tolerance)
            and not _strictly_inside(second, first[0], tolerance))


def _review_native_loop_clearance(base, outer_count, axis, tolerance, hole_sizes, *, concave_bores=False):
    chart = _local_cap(base, axis)
    outer, *holes = _loop_arrays(chart, outer_count, hole_sizes)
    clearance = 4.*tolerance
    if not all(_strictly_inside(outer, point, clearance) for hole in holes for point in hole):
        raise UnsupportedRectangularMesh('A native hole is not strictly within the outer cap.')
    if any(_boundaries_touch(hole, outer, clearance) for hole in holes):
        raise UnsupportedRectangularMesh('A native hole edge crosses or touches the outer cap.')
    separate = _simple_loops_separate if concave_bores else _strict_loop_separation
    if any(not separate(left, right, clearance) for left, right in combinations(holes, 2)):
        raise UnsupportedRectangularMesh('Native cap holes overlap, touch, or are too close to certify.')


def review_multiple_rings(low, high, axis, rise, tolerance, order, index_points, *,
                          concave=False, concave_bores=False):
    def edge_indices(edge, corners):
        return tuple(index_points(_positions(edge), corners, tolerance))

    def native_cycle(wire, *, reflex=False):
        points = _positions(wire)
        edges = wire.edges()
        if not 3 <= len(edges) == len(points) <= 12:
            raise UnsupportedRectangularMesh('Native cap loop has an unsupported corner/edge count.')
        if reflex:
            return review_concave_wire(wire, points, axis, tolerance, edge_indices)
        ordered = order(points, axis, tolerance)
        actual = {index_points(_positions(edge), ordered, tolerance) for edge in edges}
        expected = {frozenset({i, (i+1) % len(ordered)}) for i in range(len(ordered))}
        if actual != expected:
            raise UnsupportedRectangularMesh('A native wire is not bounded by the certified convex cycle.')
        return ordered

    def loops(face):
        holes = face.inner_wires()
        if len(holes) not in MULTIPLE_BORE_COUNTS:
            raise UnsupportedRectangularMesh('This native cap route requires two to four separate holes.')
        outer = native_cycle(face.outer_wire(), reflex=concave)
        inner = []
        reflex_count = 0
        for wire in holes:
            try:
                inner.append(native_cycle(wire))
            except UnsupportedRectangularMesh:
                if not concave_bores:
                    raise
                inner.append(native_cycle(wire, reflex=True))
                reflex_count += 1
        if concave_bores and not reflex_count:
            raise UnsupportedRectangularMesh('This route requires at least one genuinely concave bore.')
        return outer, sorted(inner, key=lambda loop: tuple(loop[0]))

    outer, inner = loops(low)
    hole_sizes = tuple(map(len, inner))
    base = np.concatenate((outer, *inner))
    n = len(outer)
    if len(base) > MAX_MULTIPLE_CAP_CORNERS:
        raise UnsupportedRectangularMesh('The native multi-bore cap exceeds its exact corner budget.')
    _review_native_loop_clearance(base, n, axis, tolerance, hole_sizes, concave_bores=concave_bores)
    top_outer, top_inner = loops(high)
    expected = base + rise
    outer_indices, *inner_indices = _loop_ranges(len(base), n, hole_sizes)
    if (index_points(top_outer, expected, tolerance) != frozenset(outer_indices)
            or {index_points(loop, expected, tolerance) for loop in top_inner}
            != {frozenset(indices) for indices in inner_indices}):
        raise UnsupportedRectangularMesh('The opposite caps do not have the same complete native hole walls.')
    return base, n, hole_sizes


def _index_candidate(points, base, tolerance):
    if (points.shape != base.shape or not np.all(np.isfinite(points))):
        raise UnsupportedRectangularMesh('The native cap candidate added or lost a reviewed vertex.')
    mapping = []
    for point in points:
        match = np.flatnonzero(np.linalg.norm(base - point, axis=1) <= tolerance)
        if len(match) != 1:
            raise UnsupportedRectangularMesh('A cap mesh node has no unique native corner.')
        mapping.append(int(match[0]))
    if len(set(mapping)) != len(base):
        raise UnsupportedRectangularMesh('Several cap mesh nodes resolve to the same corner.')
    return np.asarray(mapping)


def _verify_mesh_edges(local, triangles, tolerance):
    segments = {tuple(sorted((a, b))) for face in triangles
                for a, b in zip(face, (*face[1:], face[0]), strict=True)}
    for (a, b), (c, d) in combinations(sorted(segments), 2):
        shared = {a, b} & {c, d}
        if shared:
            vertex, = shared
            other_left, = {a, b} - shared
            other_right, = {c, d} - shared
            if (not _on_segment(local[a], local[b], local[other_right], tolerance)
                    and not _on_segment(local[c], local[d], local[other_left], tolerance)):
                continue
        elif not _segments_touch(local[a], local[b], local[c], local[d], tolerance):
            continue
        raise UnsupportedRectangularMesh('Native cap triangles have crossing or overlapping edges.')


def _prove_candidate(base, outer_count, axis, tolerance, indices, *, hole_sizes=()):
    triangles = np.asarray(indices)
    count = len(base) + 2 * max(0, len(hole_sizes) - 1)
    if (triangles.shape != (count, 3) or triangles.dtype.kind not in 'iu'
            or np.any(triangles < 0) or np.any(triangles >= len(base))
            or any(len(set(row)) != 3 for row in triangles)):
        raise UnsupportedRectangularMesh('The cap candidate has invalid triangle connectivity.')
    a, b, c = base[triangles].transpose(1, 0, 2)
    signed = np.cross(b-a, c-a) @ axis
    guard = tolerance * np.linalg.norm(b-a, axis=1)
    if np.all(signed < -guard):
        triangles = triangles[:, ::-1]
    elif not np.all(signed > guard):
        raise UnsupportedRectangularMesh('The cap candidate has no consistent outward orientation.')
    facets = tuple(sorted(tuple(int(i) for i in np.roll(row, -int(row.argmin()))) for row in triangles))
    local = _local_cap(base, axis)
    _verify_mesh_edges(local, facets, tolerance)
    outer, *holes = _loop_arrays(local, outer_count, hole_sizes)
    for row in facets:
        # The boundary-edge proof disallows crossings. A triangle's
        # interior point must also lie in the cap rather than in the bore.
        p = local[list(row)].mean(axis=0)
        if (not _strictly_inside(outer, p, tolerance)
                or any(_strictly_inside(hole, p, tolerance)
                       or any(_on_segment(a, b, p, tolerance)
                              for a, b in zip(hole, np.roll(hole, -1, axis=0), strict=True))
                       for hole in holes)):
            raise UnsupportedRectangularMesh('The native cap candidate fills part of the bore or leaves the outer wire.')
    return facets


def native_ring_candidate(face, base, outer_count, axis, tolerance, *, hole_sizes=()):
    try:
        # No shared display tessellation is read or updated on the source.
        copier = BRepBuilderAPI_Copy(face.wrapped, True, False)
        if not copier.IsDone() or copier.Shape().IsNull():
            raise UnsupportedRectangularMesh('The native cap could not be copied for export review.')
        isolated = cad.Face(copier.Shape())
        points, facets = isolated.tessellate(.04, radians(12.))
    except UnsupportedRectangularMesh:
        raise
    except (ValueError, RuntimeError) as exc:
        raise UnsupportedRectangularMesh('The isolated cap did not produce a usable native mesh.') from exc
    mapping = _index_candidate(np.asarray([tuple(point) for point in points]), base, tolerance)
    indices = np.asarray(facets)
    count = len(base) + 2 * max(0, len(hole_sizes) - 1)
    if (indices.shape != (count, 3) or indices.dtype.kind not in 'iu'
            or np.any(indices < 0) or np.any(indices >= len(base))):
        raise UnsupportedRectangularMesh('The isolated cap did not return valid mesh indices.')
    return _prove_candidate(base, outer_count, axis, tolerance, mapping[indices], hole_sizes=hole_sizes)


def _cap_measures(base, facets, axis):
    a, b, c = base[np.asarray(facets)].transpose(1, 0, 2)
    area = np.cross(b-a,c-a) @ axis
    vectors = np.stack((b-a, c-b, a-c), axis=1)
    squares = np.einsum('ijk,ijk->ij', vectors, vectors).max(axis=1)
    return area, squares


def _cap_score(base, facets, axis):
    area, squares = _cap_measures(base, facets, axis)
    if np.any(area <= 0.):
        return None
    worst_first = tuple(sorted((round(float(x), 10) for x in squares/area), reverse=True))
    return worst_first, round(float(np.sqrt(squares.max())), 10)


def _interior_flips(local, facets, tolerance):
    owners = defaultdict(list)
    for i, face in enumerate(facets):
        for a,b in zip(face, (*face[1:],face[0]), strict=True):
            owners[frozenset((a,b))].append((i,a,b))
    for shared, both in owners.items():
        if len(both) != 2:
            continue
        (i,a,b), (j,start,end) = both
        if (start,end) != (b,a):
            continue
        c, = set(facets[i]) - shared
        d, = set(facets[j]) - shared
        if c == d or frozenset((c,d)) in owners:
            continue
        # Both diagonals must properly cross inside the strict quadrilateral.
        # Neither an exterior chord nor a nearly collinear flip is a repair.
        ring = local[[a,d,b,c]]
        sides = np.roll(ring,-1,axis=0)-ring
        nxt = np.roll(sides,-1,axis=0)
        cross = sides[:,0]*nxt[:,1]-sides[:,1]*nxt[:,0]
        if np.any(cross <= tolerance * np.linalg.norm(sides,axis=1)):
            continue
        candidate = list(facets)
        candidate[i], candidate[j] = (c,d,b), (d,c,a)
        yield tuple(candidate)


def improve_native_cap(base, outer_count, facets, axis, tolerance, max_aspect, *, hole_sizes=()):
    """Bounded local repair; preserve the exact perimeter and existing corners."""
    cap = facets
    score = _cap_score(base, cap, axis)
    if score is None:
        raise UnsupportedRectangularMesh('Cannot repair a cap with invalid input orientation.')
    longest = score[1]
    local = _local_cap(base, axis)
    for _ in range(min(32, len(facets) * 2)):
        possibilities = []
        for candidate in _interior_flips(local, cap, tolerance):
            candidate_score = _cap_score(base, candidate, axis)
            if candidate_score is not None and candidate_score < score and candidate_score[1] <= longest:
                possibilities.append((candidate_score, candidate))
        for scored, candidate in sorted(possibilities):
            try:
                proven = _prove_candidate(base, outer_count, axis, tolerance, np.asarray(candidate), hole_sizes=hole_sizes)
            except UnsupportedRectangularMesh:
                continue
            score, cap = scored, proven
            break
        else:
            break
        area, squares = _cap_measures(base, cap, axis)
        if np.all(squares <= max_aspect * area):
            return cap
    raise UnsupportedRectangularMesh('The native cap cannot meet the aspect limit by certified interior flips.')


def native_cap_quality(base, facets, axis, max_aspect):
    area, squares = _cap_measures(base, facets, axis)
    if np.any(area <= 0.) or np.any(squares > max_aspect * area):
        raise UnsupportedRectangularMesh('The native cap candidate cannot satisfy this aspect limit.')
    return float(np.sqrt(squares.max())), facets
