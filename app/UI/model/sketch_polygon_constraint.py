"""One regular-polygon relationship for an existing closed loop of lines."""
import math

import numpy as np


MAX_POLYGON_SIDES = 128


class IncompletePolygon(ValueError):
    """The selected sides can still be extended to form one closed loop."""


def polygon_constraint(sides, points):
    """Order selected real segments, preserving each endpoint reference.

    Coincident coordinates are eligible even when separate line entities own
    their endpoints. Disconnected loops, branches and star polygons aren't.
    """
    sides = tuple(tuple(side) for side in sides)
    if len(sides) < 3:
        raise IncompletePolygon('Polygon: select at least three connected sides.')
    if len(sides) > MAX_POLYGON_SIDES:
        raise ValueError(f'Polygon supports up to {MAX_POLYGON_SIDES} sides.')
    if any(len(side) != 2 or any(name not in points for name in side) for side in sides):
        raise ValueError('Polygon: select straight sketch segments.')
    representatives, roots = {}, {}
    for name in sorted({name for side in sides for name in side}):
        xy = np.asarray(points[name], dtype=float)
        root = next((other for other, coord in representatives.items()
                     if np.linalg.norm(coord - xy) <= 1e-7), name)
        roots[name] = root
        representatives.setdefault(root, xy)
    graph = {}
    seen_edges = set()
    for a, b in sides:
        u, v = roots[a], roots[b]
        key = frozenset((u, v))
        if u == v or key in seen_edges:
            raise ValueError('Polygon sides must be distinct and nonzero.')
        seen_edges.add(key)
        graph.setdefault(u, []).append((v, a, b))
        graph.setdefault(v, []).append((u, b, a))
    if any(len(edges) > 2 for edges in graph.values()):
        raise ValueError('Polygon sides must not branch.')
    if any(len(edges) != 2 for edges in graph.values()):
        raise IncompletePolygon('Polygon: select the remaining sides of one closed loop.')
    start = min(graph)
    current, previous, ordered = start, None, []
    while True:
        other, a, b = min(edge for edge in graph[current] if edge[0] != previous)
        ordered.append([a, b])
        if other == start:
            break
        previous, current = current, other
    if len(ordered) != len(sides):
        raise ValueError('Polygon: select only one closed loop.')
    vertices = np.asarray([points[a] for a, _ in ordered], dtype=float)
    vectors = np.roll(vertices, -1, axis=0) - vertices
    following = np.roll(vectors, -1, axis=0)
    cross = vectors[:, 0] * following[:, 1] - vectors[:, 1] * following[:, 0]
    dot = (vectors * following).sum(axis=1)
    turns = np.arctan2(cross, dot)
    if (not (np.all(turns > 1e-9) or np.all(turns < -1e-9))
            or not math.isclose(abs(float(turns.sum())), 2 * math.pi, abs_tol=1e-7)):
        raise ValueError('Polygon: choose a convex loop without crossings or collinear corners.')
    if turns[0] < 0:
        ordered = [[b, a] for a, b in reversed(ordered)]
    return {'kind': 'polygon', 'entities': ordered}


def polygon_residual(sides, distinct_joints):
    """Linear regularity conditions leaving translation, angle and size free."""
    count = len(sides)
    for index in distinct_joints:
        yield from sides[index][1] - sides[(index + 1) % count][0]
    start, end = sides[0]
    direction = end - start
    for i, (start, end) in enumerate(sides[1:-1], 1):
        turn = 2 * math.pi * i / count
        c, s = math.cos(turn), math.sin(turn)
        expected = np.array([c * direction[0] - s * direction[1],
                             s * direction[0] + c * direction[1]])
        yield from end - start - expected
