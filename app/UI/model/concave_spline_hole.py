"""Small, conservative ear-clipping proof for one native linear UV wire."""
from math import dist, hypot, isclose, isfinite


def _cross(a, b, q):
    return (b[0] - a[0]) * (q[1] - a[1]) - (b[1] - a[1]) * (q[0] - a[0])


def _planes(vertices, tolerance):
    result = []
    for a, b in zip(vertices, (*vertices[1:], vertices[0]), strict=True):
        x, y = a
        u, v = b
        length = hypot(u - x, v - y)
        if length <= tolerance:
            return ()
        result.append((x, y, (y - v) / length, (u - x) / length))
    return tuple(result)


def _signed_distance(p, plane):
    u, v = p
    x, y, nx, ny = plane
    return (u - x) * nx + (v - y) * ny


def _separated(segment, boundary, tolerance):
    """Prove disjointness with endpoint interval or strict orientation tests."""
    a, b = segment
    c, d = boundary
    if any(max(a[i], b[i]) < min(c[i], d[i]) - tolerance
           or max(c[i], d[i]) < min(a[i], b[i]) - tolerance for i in (0, 1)):
        return True
    for p, q, r, s in ((a, b, c, d), (c, d, a, b)):
        margin = tolerance * dist(p, q)
        low, high = sorted((_cross(p, q, r), _cross(p, q, s)))
        if low > margin or high < -margin:
            return True
    return False


def _double_area(vertices):
    return sum(_cross(vertices[0], a, b) for a, b in zip(vertices[1:-1], vertices[2:], strict=True))


def _simple_boundary(vertices, tolerance):
    segments = tuple(zip(vertices, (*vertices[1:], vertices[0]), strict=True))
    for i, current in enumerate(segments):
        for j, candidate in enumerate(segments[i + 1:], i + 1):
            if (j - i) in (1, len(segments) - 1):
                continue
            if not _separated(current, candidate, tolerance):
                return False
    return True


def certified_concave_triangles(vertices, padding):
    """Return triangle half-planes, or no proof for an ambiguous native wire."""
    if not 4 <= len(vertices) <= 16 or not isfinite(padding) or padding <= 0.:
        return ()
    if any(abs(_cross(a, b, c)) <= padding * max(dist(a, b), dist(b, c)) for a, b, c in zip(
            vertices, (*vertices[1:], vertices[0]), (*vertices[2:], *vertices[:2]), strict=True)):
        return ()
    if not _simple_boundary(vertices, padding):
        return ()
    area = _double_area(vertices)
    if not isfinite(area) or abs(area) <= padding * padding:
        return ()
    ring = list(vertices if area > 0. else vertices[::-1])
    ears = []
    while len(ring) > 3:
        for i, middle in enumerate(ring):
            triangle = (ring[i - 1], middle, ring[(i + 1) % len(ring)])
            planes = _planes(triangle, padding)
            if (not planes or any(_signed_distance(triangle[(j + 2) % 3], side) <= padding
                                  for j, side in enumerate(planes))
                    or any(not any(_signed_distance(point, side) < -padding for side in planes)
                           for point in ring if point not in triangle)):
                continue
            # A strict convex ear in a simple oriented polygon is valid
            # when no other vertex lies on or inside its triangle.
            ears.append(triangle)
            ring.pop(i)
            break
        else:
            return ()
    ears.append(tuple(ring))
    certified = tuple(_planes(ear, padding) for ear in ears)
    if (any(not sides or any(_signed_distance(ear[(j + 2) % 3], side) <= padding
                             for j, side in enumerate(sides))
            for ear, sides in zip(ears, certified, strict=True))
            or not isclose(sum(_double_area(ear) for ear in ears), abs(area), rel_tol=4.e-11, abs_tol=padding**2)):
        return ()
    return certified
