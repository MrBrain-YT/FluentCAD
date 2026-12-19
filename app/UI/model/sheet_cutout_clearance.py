"""Planar clearance between round and rectangular sheet cutouts."""

import math


def distance_to_rectangle(point, polygon):
    left = right = False
    minimum = math.inf
    for (x, y), (a, b) in zip(polygon, (*polygon[1:], polygon[0]), strict=True):
        u, v = a - x, b - y
        dx, dy = point[0] - x, point[1] - y
        cross = u * dy - v * dx
        left |= cross > 0.
        right |= cross < 0.
        parameter = min(1., max(0., (u * dx + v * dy) / (u * u + v * v)))
        minimum = min(minimum, math.hypot(dx - parameter * u, dy - parameter * v))
    return minimum if left and right else 0.


def separate_rectangles(first, second, clearance):
    for polygon in (first, second):
        for (x, y), (a, b) in zip(polygon, (*polygon[1:], polygon[0]), strict=True):
            length = math.hypot(a - x, b - y)
            nx, ny = (y - b) / length, (a - x) / length
            pa, pb = [[u * nx + v * ny for u, v in rect] for rect in (first, second)]
            if max(min(pa) - max(pb), min(pb) - max(pa)) > clearance:
                return True
    return False
