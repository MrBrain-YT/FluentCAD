"""Certify a small native simple cap and its strictly internal diagonals."""
from functools import lru_cache

import numpy as np

from UI.model.mesh_rectangular_quality import UnsupportedRectangularMesh


def _side(a, b, point):
    dx, dy = b - a
    x, y = point - a
    return float(dx * y - dy * x)


def _distance_bound(a, b, tolerance):
    return tolerance * float(np.linalg.norm(b - a))


def _on_segment(a, b, point, tolerance):
    if abs(_side(a, b, point)) > _distance_bound(a, b, tolerance):
        return False
    return bool(np.all(point >= np.minimum(a, b) - tolerance)
                and np.all(point <= np.maximum(a, b) + tolerance))


def _segments_touch(a, b, c, d, tolerance):
    if (np.any(np.maximum(a, b) + tolerance < np.minimum(c, d))
            or np.any(np.maximum(c, d) + tolerance < np.minimum(a, b))):
        return False

    if any(_on_segment(p, q, point, tolerance)
           for p, q, point in ((a,b,c), (a,b,d), (c,d,a), (c,d,b))):
        return True
    # Collinearity with the infinite extension alone is not contact.
    # Check proper crossings independently of the tolerance so nearly
    # parallel crossing edges cannot be mistaken for separated ones.
    u, v = _side(a,b,c), _side(a,b,d)
    s, t = _side(c,d,a), _side(c,d,b)
    return (u < 0. < v or v < 0. < u) and (s < 0. < t or t < 0. < s)


def _local_cap(points, normal):
    origin = points[0]
    x = points[1] - origin
    length = float(np.linalg.norm(x))
    if length <= 1.e-6:
        raise UnsupportedRectangularMesh('The native cap ordering edge is too small.')
    x /= length
    y = np.cross(normal, x)
    return np.column_stack(((points - origin) @ x, (points - origin) @ y))


def _edge_cycle(wire, raw, indices):
    """Walk the BREP's real boundary instead of sorting around a centroid."""
    adjacent = [[] for _ in raw]
    remaining = set()
    for edge in wire.edges():
        a, b = indices(edge, raw)
        key = frozenset((a, b))
        if a == b or key in remaining:
            raise UnsupportedRectangularMesh('The cap has an ambiguous boundary edge.')
        remaining.add(key)
        adjacent[a].append(b)
        adjacent[b].append(a)
    if len(remaining) != len(raw) or any(len(row) != 2 for row in adjacent):
        raise UnsupportedRectangularMesh('The cap boundary is not one cycle.')
    origin = min(range(len(raw)), key=lambda index: tuple(raw[index]))
    order = [origin]
    while remaining:
        current = order[-1]
        next_indices = [i for i in adjacent[current] if frozenset((i, current)) in remaining]
        if not next_indices:
            raise UnsupportedRectangularMesh('The cap outline has a disconnected cycle.')
        following = min(next_indices, key=lambda index: tuple(raw[index]))
        remaining.remove(frozenset((current, following)))
        if following == origin and not remaining and len(order) == len(raw):
            return raw[order]
        if following in order:
            raise UnsupportedRectangularMesh('The cap outline returns to a vertex too early.')
        order.append(following)
    raise UnsupportedRectangularMesh('The native cap outline did not close.')


def review_concave_outline(face, raw, normal, tolerance, indices):
    return review_concave_wire(face.outer_wire(), raw, normal, tolerance, indices)


def review_concave_wire(wire, raw, normal, tolerance, indices):
    """Accept only a simple polygon with at least one well-separated reflex corner."""
    base = _edge_cycle(wire, raw, indices)
    points = _local_cap(base, normal)
    area = sum(_side(points[0], a, b) for a, b in zip(points, np.roll(points, -1, axis=0), strict=True))
    if abs(area) <= tolerance**2:
        raise UnsupportedRectangularMesh('The cap has no certifiable oriented area.')
    if area < 0:
        base = np.concatenate((base[:1], base[:0:-1]))
        points = _local_cap(base, normal)
    n = len(points)
    turns = [_side(points[(i-1)%n], points[i], points[(i+1)%n]) for i in range(n)]
    if not any(t < -_distance_bound(points[(i-1)%n], points[i], tolerance) for i, t in enumerate(turns)):
        raise UnsupportedRectangularMesh('This route requires a genuinely concave cap.')
    if any(abs(t) <= _distance_bound(points[(i-1)%n], points[i], tolerance) for i, t in enumerate(turns)):
        raise UnsupportedRectangularMesh('A cap corner is straight or too close to degeneracy.')
    for i, a in enumerate(points):
        b = points[(i+1)%n]
        for j in range(i+2, n - int(i == 0)):
            if _segments_touch(a, b, points[j], points[(j+1)%n], tolerance):
                raise UnsupportedRectangularMesh('The cap outline has touching or crossing sides.')
    return base


def _strictly_inside(points, point, tolerance):
    inside = False
    for a, b in zip(points, np.roll(points, -1, axis=0), strict=True):
        if _on_segment(a, b, point, tolerance):
            return False
        if (a[1] > point[1]) != (b[1] > point[1]):
            x_at_y = a[0] + (b[0] - a[0]) * (point[1] - a[1]) / (b[1] - a[1])
            if abs(x_at_y - point[0]) <= tolerance:
                return False
            if x_at_y > point[0]:
                inside = not inside
    return inside


def cap_constraints(base, normal, tolerance):
    points = _local_cap(base, normal)
    count = len(points)

    @lru_cache(maxsize=None)
    def connects(i, j):
        if (i - j) % count in (1, count - 1):
            return True
        a, b = points[i], points[j]
        if any(_on_segment(a, b, points[k], tolerance) for k in range(count) if k not in (i, j)):
            return False
        for k in range(count):
            l = (k+1)%count
            if i in (k, l) or j in (k, l):
                continue
            if _segments_touch(a, b, points[k], points[l], tolerance):
                return False
        return _strictly_inside(points, (a + b) / 2., tolerance)

    return connects
