"""Bounded screen sampling for picking a historical analytic edge, not its geometry."""

import math

import build123d as cad
import numpy as np


def screen_edge_segments(edge, project, *, tolerance=.25, maximum=1024):
    # Subdivide native intervals (rather than normalized arc length, which
    # can be particularly expensive for elongated ellipses).
    from UI.model.curve_spans import native_curve

    if not isinstance(edge, cad.Edge) or edge.geom_type not in (cad.GeomType.LINE, cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE):
        return None
    if type(maximum) is not int or maximum < 9 or not math.isfinite(tolerance) or tolerance <= 0.:
        return None
    try:
        curve, low, high = native_curve(edge)
    except (ValueError, RuntimeError):
        return None
    if not all(map(math.isfinite, (low, high))) or low >= high:
        return None
    budget = 4 * maximum
    cache = {}

    def at(t):
        if t in cache:
            return cache[t]
        if len(cache) >= budget:
            raise ValueError()
        point = np.asarray(project(curve.Value(t).Coord()), dtype=float)
        if point.shape != (3,) or not np.isfinite(point).all() or not 0. <= point[2] <= 1.:
            raise ValueError()
        cache[t] = point[:2]
        return cache[t]

    def distance(point, a, b):
        delta = b - a
        divisor = delta @ delta
        f = np.clip((point - a) @ delta / divisor, 0., 1.) if divisor > 1.e-20 else 0.
        return np.linalg.norm(point - a - f * delta)

    try:
        # Seed short angular spans so a closed arc cannot be mistaken for
        # its chord and perspective stretching is localized.
        stations = np.linspace(low, high, 9 if edge.geom_type != cad.GeomType.LINE else 2)
        points = [at(stations[0])]
        pending = list(zip(stations[:-1], stations[1:], strict=True))[::-1]
        while pending:
            a, b = pending.pop()
            start, end = at(a), at(b)
            if all(distance(at(a + (b - a) * f), start, end) <= tolerance for f in (.25, .5, .75)):
                points.append(end)
                if len(points) > maximum:
                    return None
            else:
                middle = (a + b) / 2.
                if middle in (a, b):
                    return None
                pending.extend(((middle, b), (a, middle)))
        return np.array(points)
    except (ValueError, RuntimeError, OverflowError):
        return None


def unique_screen_edge(lines, cursor, *, tolerance=12., clearance=1.):
    """Refuse overlapping or nearly equal eligible picks; never use order as a tie-break."""
    cursor = np.asarray(cursor, dtype=float)
    if (cursor.shape != (2,) or not np.isfinite(cursor).all() or not math.isfinite(tolerance)
            or not math.isfinite(clearance) or tolerance <= 0. or clearance < 0.):
        return None
    distances = []
    for identity, points in lines:
        if points is None:
            continue
        points = np.asarray(points, dtype=float)
        if points.ndim != 2 or points.shape[1] != 2 or len(points) < 2 or not np.isfinite(points).all():
            continue
        a, direction = points[:-1], np.diff(points, axis=0)
        squared = np.sum(direction * direction, axis=1)
        along = np.sum((cursor - a) * direction, axis=1)
        fractions = np.divide(along, squared, where=squared > 1.e-20, out=np.zeros_like(along)).clip(0, 1)
        distance = float(np.min(np.linalg.norm(cursor - a - fractions[:, None] * direction, axis=1)))
        if distance <= tolerance:
            distances.append((distance, identity))
    distances.sort()
    if not distances or len(distances) > 1 and distances[1][0] - distances[0][0] <= clearance:
        return None
    return distances[0][1]
