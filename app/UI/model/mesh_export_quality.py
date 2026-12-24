"""Optional output-space constraints, preserving the original tessellated surface."""

from math import sqrt

import numpy as np


MIN_EDGE_LENGTH_MM = 0.0001
MAX_EDGE_LENGTH_MM = 1_000_000.
MIN_ASPECT_RATIO = 2. / sqrt(3.)
MAX_ASPECT_RATIO = 1_000_000.
MAX_CONSTRAINED_TRIANGLES = 1_000_000
MAX_PLANAR_DIAGONAL_TRIANGLES = 30_000


def quality_options(max_edge_length, max_aspect_ratio):
    for value, low, high, message in (
            (max_edge_length, MIN_EDGE_LENGTH_MM, MAX_EDGE_LENGTH_MM, 'Maximum edge length must be 0.0001–1,000,000 mm.'),
            (max_aspect_ratio, MIN_ASPECT_RATIO, MAX_ASPECT_RATIO,
             'Aspect ratio must be at least 2/√3 (longest edge divided by shortest altitude).')):
        if value is not None and (type(value) not in (float, int) or not low <= value <= high):
            raise ValueError(message)
    return max_edge_length, max_aspect_ratio


def _measure(points, facets):
    p = points[facets].astype(np.float64, copy=False)
    ab, ac, bc = p[:, 1] - p[:, 0], p[:, 2] - p[:, 0], p[:, 2] - p[:, 1]
    squared = np.maximum.reduce([np.einsum('ij,ij->i', side, side) for side in (ab, ac, bc)])
    longest = np.sqrt(squared)
    area2 = np.linalg.norm(np.cross(ab, ac), axis=1)
    if not np.all(np.isfinite(longest)) or not np.all(np.isfinite(area2)) or np.any(area2 <= 0.):
        raise ValueError('The chosen mesh contains degenerate or unrepresentable triangles at the output precision.')
    return longest, squared / area2


def _encode_points(points, format_name):
    if format_name == 'stl-binary':
        with np.errstate(over='ignore', invalid='ignore'):
            encoded = points.astype(np.float32)
    elif format_name == '3mf':
        encoded = np.round(points, 7)
    else:
        # Constrained ASCII writes 17 significant digits for a binary64 round trip.
        encoded = points
    if not np.all(np.isfinite(encoded)):
        raise ValueError('The chosen mesh exceeds the output format coordinate range.')
    return encoded


def _split_long_edges(points, encoded, facets, max_edge, format_name, budget):
    """Split just the marked edges, with the same midpoint on every incident facet."""
    pairs = facets[:, (0, 1, 1, 2, 2, 0)].reshape(-1, 2)
    a, b = encoded[pairs].astype(np.float64, copy=False).transpose(1, 0, 2)
    difference = a - b
    active = np.sqrt(np.einsum('ij,ij->i', difference, difference)) > max_edge
    counts = 1 + np.count_nonzero(active.reshape(-1, 3), axis=1)
    total = int(counts.sum())
    if total > budget:
        raise ValueError('Maximum edge length would exceed the 1,000,000-triangle export budget.')
    if total == len(facets):
        raise ValueError('The encoded mesh cannot meet Maximum Edge Length at the output precision.')
    edges, inverse = np.unique(np.sort(pairs[active], axis=1), axis=0, return_inverse=True)
    midpoints = points[edges[:, 0]] * .5 + points[edges[:, 1]] * .5
    mids_encoded = _encode_points(midpoints, format_name)
    if any(np.any(np.all(mids_encoded == encoded[edges[:, i]], axis=1)) for i in (0, 1)):
        raise ValueError('The encoded mesh cannot meet Maximum Edge Length at the output precision.')

    indices = np.full(len(active), -1, dtype=np.int64)
    indices[active] = len(points) + inverse.reshape(-1)
    mids = indices.reshape(-1, 3)
    all_points = np.concatenate((points, midpoints))
    # Preserve the input face ordering; copies from an unmarked region
    # are not rewritten. Rotate the template index, never reverse winding.
    offsets = np.cumsum(counts, dtype=np.int64) - counts
    refined = np.empty((total, 3), dtype=np.int64)
    unchanged = counts == 1
    refined[offsets[unchanged]] = facets[unchanged]
    all_split = counts == 4
    a, b, c = facets[all_split].T
    ab, bc, ca = mids[all_split].T
    for i, triangle in enumerate(((a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca))):
        refined[offsets[all_split] + i] = np.column_stack(triangle)
    for first in range(3):
        one = (counts == 2) & (mids[:, first] >= 0)
        order = (first, (first + 1) % 3, (first + 2) % 3)
        a, b, c = facets[one][:, order].T
        ab = mids[one, first]
        refined[offsets[one]] = np.column_stack((a, ab, c))
        refined[offsets[one] + 1] = np.column_stack((ab, b, c))

        two = (counts == 3) & (mids[:, order[2]] < 0)
        a, b, c = facets[two][:, order].T
        ab, bc = mids[two][:, order[:2]].T
        out = offsets[two]
        refined[out] = np.column_stack((ab, b, bc))
        # The remaining convex quadrilateral has two possible diagonals.
        # Minimize its longest new edge, using the original planar coordinates.
        left = all_points[a] - all_points[bc]
        right = all_points[c] - all_points[ab]
        use_left = np.einsum('ij,ij->i', left, left) <= np.einsum('ij,ij->i', right, right)
        refined[out[use_left] + 1] = np.column_stack((a, ab, bc))[use_left]
        refined[out[use_left] + 2] = np.column_stack((a, bc, c))[use_left]
        refined[out[~use_left] + 1] = np.column_stack((a, ab, c))[~use_left]
        refined[out[~use_left] + 2] = np.column_stack((ab, bc, c))[~use_left]
    return all_points, refined


def _improve_planar_diagonals(points, facets, aspects, max_aspect, max_edge, *, eligible=None, labels=None, cancelled=None):
    """Flip only same-index coplanar convex pairs, preserving their covered region."""
    if len(facets) > MAX_PLANAR_DIAGONAL_TRIANGLES:
        return facets
    floating = points.astype(np.float64, copy=False)
    pairs = {}
    fenced = set()
    for i, (a, b, c) in enumerate(facets):
        if i % 512 == 0 and cancelled is not None and cancelled():
            return None
        for left, right, opposite in ((a, b, c), (b, c, a), (c, a, b)):
            key = (min(left, right), max(left, right))
            if key in pairs:
                if len(pairs[key]) == 2:
                    fenced.add(key)
                else:
                    pairs[key].append((i, left, right, opposite))
            else:
                pairs[key] = [(i, left, right, opposite)]
    rewritten = facets.copy()
    new_edges = set()
    changed = set()
    for i, (key, entries) in enumerate(pairs.items()):
        if i % 512 == 0 and cancelled is not None and cancelled():
            return None
        if key in fenced or len(entries) != 2:
            continue
        (first, a, b, c), (second, d, e, f) = entries
        if (eligible is not None and (not eligible[first] or not eligible[second])
                or labels is not None and labels[first]!=labels[second]
                or first in changed or second in changed or a != e or b != d or c == f
                or max(aspects[first], aspects[second]) <= max_aspect or (min(c, f), max(c, f)) in pairs
                or (min(c, f), max(c, f)) in new_edges):
            continue
        x, y, v, w = floating[[a, b, c, f]]
        normal = np.cross(y - x, v - x)
        area = np.linalg.norm(normal)
        # The scalar triple product must be exactly zero at output precision:
        # no crease bending, and no coordinate changes. Restrict to pairs with
        # consistent orientation and both new triangles strictly nondegenerate.
        if (area <= 0. or np.dot(normal, w - x) != 0.
                or np.dot(normal, np.cross(x - y, w - y)) <= area * area * 1.e-12):
            continue
        replacements = np.asarray(((c, f, b), (f, c, a)), dtype=rewritten.dtype)
        first_area = np.dot(normal, np.cross(w - v, y - v))
        second_area = np.dot(normal, np.cross(v - w, x - w))
        if min(first_area, second_area) <= area * area * 1.e-12:
            continue
        lengths, better = _measure(points, replacements)
        if (float(better.max()) >= max(aspects[first], aspects[second]) * (1. - 1.e-12)
                or (max_edge is not None and float(lengths.max()) > max_edge)):
            continue
        rewritten[[first, second]] = replacements
        changed.update((first, second))
        new_edges.add((min(c, f), max(c, f)))
    return rewritten


def constrain_triangles(points, facets, format_name, max_edge, max_aspect, budget):
    if len(facets) > budget:
        raise ValueError('Mesh quality limits would exceed the 1,000,000-triangle export budget.')
    points = np.asarray(points, dtype=np.float64)
    # OCC can emit exact zero-area pole facets for native STL. They carry
    # no surface, have no meaningful normal/aspect, and must not be split.
    a, b, c = points[facets].transpose(1, 0, 2)
    facets = facets[np.any(np.cross(b - a, c - a) != 0., axis=1)]
    original = len(facets)
    if not original:
        raise ValueError('The chosen mesh has no nondegenerate triangles.')
    # Measure after encoding on every round, so output rounding cannot
    # introduce a longer edge or a split known to collapse at a shared edge.
    while True:
        encoded = _encode_points(points, format_name)
        edges, aspects = _measure(encoded, facets)
        if max_edge is None or float(edges.max()) <= max_edge:
            break
        points, facets = _split_long_edges(points, encoded, facets, max_edge, format_name, budget)

    aspect = float(aspects.max())
    if max_aspect is not None and aspect > max_aspect:
        facets = _improve_planar_diagonals(encoded, facets, aspects, max_aspect, max_edge)
        aspect = float(_measure(encoded, facets)[1].max())
    if max_aspect is not None and aspect > max_aspect:
        raise ValueError(f'Aspect ratio limit exceeded: worst triangle {aspect:.8g}, limit {max_aspect:.8g}. '
                         'Try a different refinement or raise the limit; export will not alter the CAD surface.')
    return encoded, facets
