"""Finite non-overlap witnesses for aligned convex polygonal cap wires."""

from itertools import combinations

import numpy as np

from UI.model.mesh_prism_outline import _segments_touch
from UI.model.mesh_rectangular_quality import UnsupportedRectangularMesh


def _vertices(shape):
    return np.asarray([tuple(vertex.center()) for vertex in shape.vertices()], dtype=np.float64)


def _cycles(face, axis, order, tolerance):
    holes = face.inner_wires()
    if len(holes) != 1:
        raise UnsupportedRectangularMesh('A ring prism needs one complete native inner wire per cap.')
    outer, inner = (order(_vertices(wire), axis, tolerance) for wire in (face.outer_wire(), holes[0]))
    if len(outer) != len(inner) or not 3 <= len(outer) <= 12:
        raise UnsupportedRectangularMesh('The native ring wires must have equal corner counts from three to twelve.')
    return outer, inner


def _interior_center(points, center, axis, tolerance):
    segments = np.roll(points, -1, axis=0) - points
    inward = np.cross(axis, segments)
    distances = np.einsum('ij,ij->i', center - points, inward) / np.linalg.norm(segments, axis=1)
    return bool(np.all(distances > tolerance))


def _homothetic_match(outer, inner, axis, tolerance):
    # Work in model-relative coordinates. Test each possible cyclic match
    # rather than trusting whichever vertex the native wire lists first.
    origin = outer[0]
    relative = outer - origin
    side = relative[1]
    matches = []
    for i in range(len(outer)):
        shifted = np.roll(inner - origin, -i, axis=0)
        scale = float((shifted[1] - shifted[0]) @ side / (side @ side))
        if not .02 <= scale <= .98:
            continue
        if not np.all(np.linalg.norm(shifted - shifted[0] - scale * relative, axis=1) <= tolerance):
            continue
        center = shifted[0] / (1. - scale)
        if _interior_center(relative, center, axis, tolerance):
            matches.append(np.roll(inner, -i, axis=0))
    if len(matches) > 1:
        raise UnsupportedRectangularMesh('The two native wires have an ambiguous homothetic pairing.')
    return matches[0] if matches else None


def _intersection_center(outer, inner, axis, tolerance):
    spokes = outer - inner
    distances = np.linalg.norm(spokes, axis=1)
    if np.any(distances <= 8. * tolerance):
        return None
    directions = spokes / distances[:, None]
    # Choose the least parallel lines, then prove the result on every ray.
    # This avoids promoting a least-squares approximation to an exact mesh.
    strength, a, b = max((abs(float(np.cross(directions[i], directions[j]) @ axis)), i, j)
                         for i, j in combinations(range(len(outer)), 2))
    if strength < .25:
        return None
    signed = float(np.cross(directions[a], directions[b]) @ axis)
    param = float(np.cross(outer[b] - outer[a], directions[b]) @ axis) / signed
    center = outer[a] + param * directions[a]
    if not np.all(np.isfinite(center)):
        return None
    return center


def _strict_panels(outer, inner, axis, tolerance):
    for i in range(len(outer)):
        j = (i+1) % len(outer)
        points = np.asarray((outer[i], outer[j], inner[j], inner[i]))
        sides = np.roll(points, -1, axis=0) - points
        turns = np.cross(sides, np.roll(sides, -1, axis=0)) @ axis
        if not np.all(turns > tolerance * np.linalg.norm(sides, axis=1)):
            return False
    return True


def _radial_match(outer, inner, axis, tolerance):
    origin = outer[0]
    outside = outer - origin
    matches = []
    for i in range(len(outer)):
        inside = np.roll(inner - origin, -i, axis=0)
        center = _intersection_center(outside, inside, axis, tolerance)
        if center is None or not all(_interior_center(loop, center, axis, 4. * tolerance)
                                     for loop in (outside, inside)):
            continue
        rays = outside - center
        lengths_squared = np.einsum('ij,ij->i', rays, rays)
        if np.any(lengths_squared <= (4. * tolerance)**2):
            continue
        fractions = np.einsum('ij,ij->i', inside - center, rays) / lengths_squared
        if np.any(fractions < .02) or np.any(fractions > .98):
            continue
        residual = inside - center - fractions[:, None] * rays
        if np.any(np.linalg.norm(residual, axis=1) > tolerance):
            continue
        if _strict_panels(outside, inside, axis, tolerance):
            matches.append(np.roll(inner, -i, axis=0))
    if len(matches) > 1:
        raise UnsupportedRectangularMesh('The native ring has ambiguous common radial pairings.')
    return matches[0] if matches else None


def _panels_do_not_overlap(panels, tolerance):
    def separated(poly, other):
        for a, b in zip(poly, np.roll(poly, -1, axis=0), strict=True):
            edge = b - a
            outward = np.asarray((edge[1], -edge[0]))
            distances = (other - a) @ outward / np.linalg.norm(edge)
            if np.all(distances > tolerance):
                return True
            # Adjacent panels must share the exact same spoke in reverse
            # and lie strictly on opposite sides away from that spoke.
            starts = np.all(other == b, axis=1)
            ends = np.all(other == a, axis=1)
            if np.any(starts & np.roll(ends, -1)) and np.all(distances[~(starts | ends)] > tolerance):
                return True
        return False

    return all(separated(a, b) or separated(b, a) for a, b in combinations(panels, 2))


def _spokes_leave_bore(outside, inside, axis, tolerance):
    sides = np.roll(inside, -1, axis=0) - inside
    inward = np.cross(axis, sides) / np.linalg.norm(sides, axis=1)[:, None]
    directions = outside - inside
    ahead = np.einsum('ij,ij->i', directions, inward)
    behind = np.einsum('ij,ij->i', directions, np.roll(inward, 1, axis=0))
    # Convexity ensures the entire open spoke remains outside the hole
    # when one incident supporting line separates its outer endpoint.
    return bool(np.all(np.minimum(ahead, behind) < -4. * tolerance))


def _direct_panel_match(outer, inner, axis, tolerance):
    origin = outer[0]
    outside = outer - origin
    x = outside[1] / np.linalg.norm(outside[1])
    y = np.cross(axis, x)
    basis = np.stack((x, y), axis=1)
    outer_xy = outside @ basis
    if not all(_interior_center(outside, point, axis, 4. * tolerance) for point in (inner-origin)):
        raise UnsupportedRectangularMesh('The inner ring is not strictly contained in the outer ring.')
    count = len(outer)
    matches = []
    for phase in range(count):
        rotated = np.roll(inner, -phase, axis=0)
        inside = rotated - origin
        if not _strict_panels(outside, inside, axis, tolerance) or not _spokes_leave_bore(outside, inside, axis, tolerance):
            continue
        inner_xy = inside @ basis
        if any(_segments_touch(outer_xy[i], inner_xy[i], outer_xy[j], inner_xy[j], tolerance)
               for i, j in combinations(range(count), 2)):
            continue
        panels = tuple(np.asarray((outer_xy[i], outer_xy[(i+1)%count],
                                   inner_xy[(i+1)%count], inner_xy[i])) for i in range(count))
        if _panels_do_not_overlap(panels, tolerance):
            matches.append(rotated)
    if len(matches) != 1:
        raise UnsupportedRectangularMesh('The native ring lacks a unique non-overlapping direct panel pairing.')
    return matches[0]


def review_ring_cap(low, high, axis, rise, tolerance, order, index_points):
    outer, inner = _cycles(low, axis, order, tolerance)
    inside = _homothetic_match(outer, inner, axis, tolerance)
    if inside is None:
        inside = _radial_match(outer, inner, axis, tolerance)
    if inside is None:
        inside = _direct_panel_match(outer, inner, axis, tolerance)
    base = np.concatenate((outer, inside))
    n = len(outer)
    opposite = base + rise
    top_outer, top_inner = _cycles(high, axis, order, tolerance)
    if (index_points(top_outer, opposite, tolerance) != frozenset(range(n))
            or index_points(top_inner, opposite, tolerance) != frozenset(range(n, 2*n))):
        raise UnsupportedRectangularMesh('The native top and bottom have different outer or inner ring walls.')
    return base, n


def ring_side_pairs(size, inner_size=None):
    if inner_size is None:
        inner_size = size
    return tuple((i, (i+1)%size) for i in range(size)) + tuple(
        (i+size, (i-1)%inner_size+size) for i in range(inner_size))


def ring_cap_triangulation(base, size, normal, max_aspect):
    # Verified spoke segments partition the annulus into disjoint panels.
    # Optimize each internal diagonal without crossing the bore.
    facets = []
    longest = 0.
    for a in range(size):
        b = (a+1) % size
        c, d = b+size, a+size
        candidates = []
        for option in (((a, b, c), (a, c, d)), ((a, b, d), (b, c, d))):
            u, v, w = base[np.asarray(option)].transpose(1, 0, 2)
            area = np.cross(v-u, w-u) @ normal
            lengths = np.stack((v-u, w-v, u-w), axis=1)
            squares = np.einsum('ijk,ijk->ij', lengths, lengths).max(axis=1)
            if np.all(area > 0.) and np.all(squares <= area * max_aspect):
                candidates.append((float(np.sqrt(squares.max())), float((squares/area).max()), option))
        if not candidates:
            raise UnsupportedRectangularMesh('A cap ring panel cannot meet the requested aspect ratio.')
        edge, _, choice = min(candidates)
        longest = max(longest, edge)
        facets.extend(choice)
    return longest, tuple(facets)
