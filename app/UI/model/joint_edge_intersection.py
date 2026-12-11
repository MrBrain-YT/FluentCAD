"""Intersect the finite B-rep line segments without extending or snapping them."""

import build123d as cad
import numpy as np


def finite_edge_intersection(first, second):
    points = []
    for edge in (first, second):
        if not isinstance(edge, cad.Edge) or edge.geom_type != cad.GeomType.LINE:
            raise ValueError('Choose two straight edges.')
        vertices = edge.vertices()
        if len(vertices) != 2:
            raise ValueError('Choose two nondegenerate finite edges.')
        points.append(np.asarray([tuple(vertex.center()) for vertex in vertices], dtype=float))
    # Keep the working coordinates near the two edges and use unit directions,
    # so both parameters are physical distances (not fractions of length).
    a, end_a = points[0]
    b, end_b = points[1]
    u, v = end_a - a, end_b - b
    length_u, length_v = np.linalg.norm(u), np.linalg.norm(v)
    tolerance = 1.e-7  # OCC modeling tolerance, in mm
    if (not np.isfinite(points).all() or not np.isfinite([length_u, length_v]).all()
            or min(length_u, length_v) <= tolerance):
        raise ValueError('Choose two nondegenerate finite edges.')
    u, v = u / length_u, v / length_v
    normal = np.cross(u, v)
    squared = float(np.dot(normal, normal))
    if squared <= 1.e-16:
        raise ValueError('The edges are parallel or coincident.')
    offset = b - a
    if abs(np.dot(offset, normal)) > tolerance * np.sqrt(squared):
        raise ValueError('The edges are skew and do not meet.')
    s = float(np.dot(np.cross(offset, v), normal) / squared)
    t = float(np.dot(np.cross(offset, u), normal) / squared)
    if not (-tolerance <= s <= length_u + tolerance and -tolerance <= t <= length_v + tolerance):
        raise ValueError('Only the extensions intersect; choose edges that meet on their finite lengths.')
    first_hit = a + np.clip(s, 0., length_u) * u
    second_hit = b + np.clip(t, 0., length_v) * v
    if np.linalg.norm(first_hit - second_hit) > tolerance:
        raise ValueError('The finite edges do not meet within modeling tolerance.')
    return cad.Vector(tuple(first_hit + (second_hit - first_hit) * .5))


def edge_intersection_frame(first, second):
    return cad.Plane(finite_edge_intersection(first, second), x_dir=(1, 0, 0), z_dir=(0, 0, 1))
