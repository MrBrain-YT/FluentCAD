"""Snap a conic control vertex to outgoing straight or circular-arc tangents."""
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class ConicVertexSnap:
    point: np.ndarray
    supports: tuple


def _intersection(left, right, normal):
    difference = right.point - left.point
    denominator = np.dot(np.cross(left.direction, right.direction), normal)
    if abs(denominator) < 1e-6:
        return None
    a = np.dot(np.cross(difference, right.direction), normal) / denominator
    b = np.dot(np.cross(difference, left.direction), normal) / denominator
    if min(a, b) <= 1e-6:
        return None
    result = left.point + a * left.direction
    if np.linalg.norm(result - (right.point + b * right.direction)) > 1e-7:
        return None
    return result


def snap_conic_vertex(raw, start, end, endpoint_supports, normal, tolerance):
    """Prefer a nearby true ray intersection, otherwise one unique outgoing leg."""
    raw, start, end, normal = map(np.asarray, (raw, start, end, normal))
    direction = end - start
    length = np.linalg.norm(direction)
    if length <= 1e-6 or tolerance <= 0. or not np.isfinite(raw).all():
        return None
    lookup = [tuple(s for s in supports if np.linalg.norm(s.point - point) <= 1e-7)
              for point, supports in zip((start, end), endpoint_supports)]

    def valid(point):
        return (np.linalg.norm(point - raw) <= tolerance
                and np.linalg.norm(np.cross(direction, point - start)) > 1e-6 * length)

    def unique_nearest(candidates):
        if not candidates:
            return None
        ranked = sorted(candidates, key=lambda snap: np.linalg.norm(snap.point - raw))
        if (len(ranked) > 1 and abs(np.linalg.norm(ranked[0].point - raw)
                                    - np.linalg.norm(ranked[1].point - raw)) <= 1e-7):
            return None
        return ranked[0]

    double = []
    for left in lookup[0]:
        for right in lookup[1]:
            if left.history == right.history and frozenset(left.names) == frozenset(right.names):
                continue
            vertex = _intersection(left, right, normal)
            if vertex is not None and valid(vertex):
                double.append(ConicVertexSnap(vertex, (left, right)))
    if double:
        return unique_nearest(double)

    single = []
    for end_index, choices in enumerate(lookup):
        for support in choices:
            distance = np.dot(raw - support.point, support.direction)
            if distance <= 1e-6:
                continue
            vertex = support.point + distance * support.direction
            if valid(vertex):
                pair = (support, None) if end_index == 0 else (None, support)
                single.append(ConicVertexSnap(vertex, pair))
    return unique_nearest(single)


def conic_placement_constraints(sketch, *, history=False, entities=(), offset=0):
    """Persist exact endpoint constraints for a line or an arc support."""
    from UI.model.constraints import Constraint

    indices = {entity['points'][0]: offset + i for i, entity in enumerate(entities) if entity.get('conic')}
    for index, tool in enumerate(sketch.get('sketch_func', ()), 1):
        supports = getattr(tool, 'placed_tangent_supports', ())
        if len(getattr(tool, 'points', ())) != 3 or not supports:
            continue
        start, vertex, end = (f'SP{index}.P{i}' for i in range(1, 4))
        for point, support in zip((start, end), supports):
            if support is None or support.history != history:
                continue
            contact = support.names[support.endpoint]
            if support.center is None:
                yield Constraint('coincident', (point, contact))
                yield Constraint('collinear', (support.names, (point, vertex)))
            else:
                if start not in indices:
                    raise ValueError('Cannot resolve the new Conic Curve for arc tangency.')
                yield Constraint('tangent_spline_arc', (('@nurbs', indices[start]), point, support.names, contact))
