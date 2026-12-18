"""Certify an actual native rectangular solid before geometric contact proofs."""
from dataclasses import dataclass
from itertools import product
import math

import build123d as cad


@dataclass(frozen=True)
class OrientedBox:
    center: tuple
    axes: tuple
    half_lengths: tuple


def oriented_box(body):
    if not isinstance(body, cad.Solid) or not body.is_valid:
        raise ValueError('The selected contact body is not one valid solid box.')
    faces, edges, vertices = tuple(body.faces()), tuple(body.edges()), tuple(body.vertices())
    if (len(faces) != 6 or len(edges) != 12 or len(vertices) != 8
            or any(face.geom_type != cad.GeomType.PLANE or len(face.edges()) != 4 or face.inner_wires()
                   for face in faces)
            or any(edge.geom_type != cad.GeomType.LINE for edge in edges)):
        raise ValueError('Contact needs an unmodified rectangular box.')
    points = tuple(vertex.center() for vertex in vertices)
    seed = vertices[0]
    corner = points[0]
    vectors = []
    for edge in edges:
        endpoints = tuple(edge.vertices())
        if len(endpoints) != 2:
            raise ValueError('The box topology contains an invalid edge.')
        if endpoints[0].is_same(seed):
            vectors.append(endpoints[1].center() - corner)
        elif endpoints[1].is_same(seed):
            vectors.append(endpoints[0].center() - corner)
    if len(vectors) != 3:
        raise ValueError('The box must have three exact edges at every corner.')
    lengths = tuple(edge.length for edge in vectors)
    if any(not math.isfinite(d) or not 1.e-6 < d <= 1.e6 for d in lengths):
        raise ValueError('Box contact needs finite nonzero sides.')
    axes = tuple(edge.normalized() for edge in vectors)
    if any(abs(axes[i].dot(axes[j])) > 1.e-10 for i, j in ((0, 1), (0, 2), (1, 2))):
        raise ValueError('Contact needs orthogonal box edges.')
    tolerance = max(1.e-7, max(lengths)*1.e-10)
    for flags in product((0, 1), repeat=3):
        expected = corner
        for take, edge in zip(flags, vectors, strict=True):
            if take:
                expected = expected + edge
        if sum((point - expected).length <= tolerance for point in points) != 1:
            raise ValueError('The native box corners do not match one rectangular solid.')
    if not math.isclose(body.volume, math.prod(lengths), rel_tol=1.e-9, abs_tol=1.e-9):
        raise ValueError('The box volume differs from its verified rectangular boundary.')
    center = corner + (vectors[0] + vectors[1] + vectors[2]) / 2.
    return OrientedBox(tuple(center), tuple(tuple(axis) for axis in axes), tuple(length / 2. for length in lengths))
