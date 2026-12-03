"""Circle solutions for two or three straight sketch supports."""
from itertools import product

import numpy as np


MIN_RADIUS = 1e-6


def tangent_circle(lines, cursor, radius=None):
    starts, ends, picks = np.asarray(lines, dtype=float).transpose(1, 0, 2)
    tangents = ends - starts
    tangents /= np.linalg.norm(tangents, axis=1)[:, None]
    normals = np.column_stack((-tangents[:, 1], tangents[:, 0]))
    offsets = np.einsum('ij,ij->i', normals, starts)
    if len(lines) == 2:
        return _two_tangents(normals, offsets, np.asarray(cursor), radius)

    solutions = []
    for signs in product((-1, 1), repeat=3):
        system = np.column_stack((normals, -np.asarray(signs)))
        if abs(np.linalg.det(system)) < 1e-10:
            continue
        x, y, size = np.linalg.solve(system, offsets)
        if size <= MIN_RADIUS:
            continue
        center = np.array([x, y])
        contacts = center - (size * np.asarray(signs))[:, None] * normals
        error = np.sum((contacts - picks)**2)
        solutions.append((error, center, size))
    if not solutions:
        return None
    _, center, size = min(solutions, key=lambda item: item[0])
    return center, size


def _two_tangents(normals, offsets, cursor, radius):
    first, second = normals
    if abs(np.linalg.det(normals)) < 1e-10:
        offset = offsets[1] * np.dot(first, second)
        size = abs(offset - offsets[0]) / 2
        if size <= MIN_RADIUS or radius is not None and abs(size - radius) > 1e-7:
            return None
        midline = (offset + offsets[0]) / 2
        return cursor + (midline - first @ cursor) * first, size

    if radius is not None:
        if radius <= MIN_RADIUS:
            return None
        centers = [np.linalg.solve(normals, offsets + radius * np.asarray(signs))
                   for signs in product((-1, 1), repeat=2)]
        return min(centers, key=lambda p: np.linalg.norm(p - cursor)), radius

    centers = []
    for side in (-1, 1):
        normal = first - side * second
        offset = offsets[0] - side * offsets[1]
        center = cursor + (offset - normal @ cursor) * normal / (normal @ normal)
        centers.append(center)
    center = min(centers, key=lambda p: np.linalg.norm(p - cursor))
    size = abs(first @ center - offsets[0])
    return (center, size) if size > MIN_RADIUS else None
