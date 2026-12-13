"""Line-support corners with explicitly retained rays at a real or extended intersection."""
import math

import build123d as cad


def support_intersection(plane, edges, tolerance):
    if len(edges) != 2 or any(edge.geom_type != cad.GeomType.LINE for edge in edges):
        raise ValueError('Intersection mode needs two straight segments.')
    a, b = [plane.to_local_coords(edge.position_at(0)) for edge in edges]
    u, v = [plane.to_local_coords(edge.position_at(1)) - start for edge, start in zip(edges, (a, b))]
    determinant = u.cross(v).Z
    if min(u.length, v.length) <= tolerance or abs(determinant) <= u.length * v.length * 1e-8:
        raise ValueError('The selected line supports are parallel or nearly parallel.')
    alpha, beta = (b - a).cross(v).Z / determinant, (b - a).cross(u).Z / determinant
    at_a, at_b = a + u * alpha, b + v * beta
    if (not all(math.isfinite(x) and abs(x) <= 1e8 for x in at_a)
            or (at_a - at_b).length > tolerance or abs(at_a.Z) > tolerance):
        raise ValueError('The selected line supports have no stable planar intersection.')
    return plane.from_local_coords(at_a)


def support_cut_ends(plane, edges, picks, tolerance):
    if len(picks) != 2:
        raise ValueError('Click the part of each line you want to keep.')
    meet = support_intersection(plane, edges, tolerance)
    ends = []
    for edge, point in zip(edges, picks):
        a, b = edge.position_at(0), edge.position_at(1)
        axis = (b - a).normalized()
        selected = (cad.Vector(point) - meet).dot(axis)
        if abs(selected) <= tolerance:
            raise ValueError('Click away from the intersection on the ray you want to keep.')
        same_side = [(abs(offset), end) for end, offset in enumerate(((a - meet).dot(axis), (b - meet).dot(axis)))
                     if offset * selected > 0. and abs(offset) > tolerance]
        if not same_side:
            raise ValueError('Click a ray with a usable retained line endpoint.')
        ends.append(1 - max(same_side)[1])
    return tuple(ends)


def build_intersection_corner(plane, edges, ends, kind, size, mode, secondary, tolerance):
    # Reuse the same bounded line/line fillet and exact chamfer geometry on
    # virtual supports ending at the intersection. Then express its two
    # cuts in the original authored domains, possibly extending those domains.
    from UI.model.sketch_corners import build_corner

    meet = support_intersection(plane, edges, tolerance)
    keep = [edge.position_at(1 - end) for edge, end in zip(edges, ends)]
    if any((point - meet).length <= tolerance for point in keep):
        raise ValueError('The selected ray has no usable retained length.')
    supports = [cad.Edge.make_line(keep[0], meet), cad.Edge.make_line(meet, keep[1])]
    connector, _ = build_corner(plane, supports, (1, 0), kind, size, mode=mode, secondary=secondary)
    cuts = []
    for i, (edge, end) in enumerate(zip(edges, ends)):
        start, stop = edge.position_at(0), edge.position_at(1)
        axis = stop - start
        point = connector.position_at(i)
        cut = (point - start).dot(axis) / axis.dot(axis)
        if not math.isfinite(cut) or (start + axis * cut - point).length > tolerance:
            raise ValueError('The new corner does not lie on both original supports.')
        interval = (cut, 1.) if end == 0 else (0., cut)
        if (interval[1] - interval[0]) * axis.length <= tolerance:
            raise ValueError('The chamfer or fillet would consume a retained ray.')
        cuts.append(interval)
    return connector, tuple(cuts)
