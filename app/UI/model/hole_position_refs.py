"""Position a Hole on a face by perpendicular distances to its boundary lines."""
import math

import build123d as cad
import numpy as np

from UI.model.surface_operations import hole_face_frame


def reference_line(face, edge):
    """Return an inward unit normal and line constant in the Hole U/V frame."""
    origin, _, u, v = hole_face_frame(face)
    if edge.geom_type != cad.GeomType.LINE or not any(edge.is_same(item) for item in face.edges()):
        raise ValueError('Select a straight boundary edge of the placement face.')
    points = [np.asarray(tuple(vertex.center()), dtype=float) for vertex in edge.vertices()]
    if len(points) != 2:
        raise ValueError('Select a straight edge with two distinct ends.')
    delta = points[1] - points[0]
    direction = np.array([np.dot(delta, u), np.dot(delta, v)])
    length = np.linalg.norm(direction)
    if length <= 1e-5:
        raise ValueError('This edge is too short to define a hole position.')
    inward = np.array([-direction[1], direction[0]]) / length
    midpoint = (points[0] + points[1]) * .5
    across = inward[0] * u + inward[1] * v
    # Physical face side rather than TopoDS traversal order. Also works for
    # internal boundaries; there must be material on exactly one probe side.
    probe = min(length / 10, max(1e-5, min(length * 1e-4, face.bounding_box().diagonal * 1e-5)))
    for factor in (1., .3, 3.):
        inside = tuple(face.is_inside(tuple(midpoint + sign * factor * probe * across))
                       for sign in (1, -1))
        if inside[0] != inside[1]:
            if inside[1]:
                inward *= -1
            center = midpoint - origin
            local = np.array([np.dot(center, u), np.dot(center, v)])
            return inward, float(np.dot(inward, local))
    raise ValueError('The material side of this edge is ambiguous. Choose another reference.')


def hole_reference_distance(face, edge, offsets):
    inward, intercept = reference_line(face, edge)
    return float(np.dot(inward, offsets) - intercept)


def hole_reference_offsets(face, offsets, references):
    """Solve one dimension by projection, or two by intersecting offset lines."""
    if len(references) > 2:
        raise ValueError('Use at most two hole reference edges.')
    point = np.asarray(offsets, dtype=float)
    if point.shape != (2,) or not np.isfinite(point).all():
        raise ValueError('Hole position must contain two finite distances.')
    normals, targets = [], []
    for edge, distance in references:
        if not math.isfinite(distance):
            raise ValueError('Hole reference distances must be finite.')
        normal, intercept = reference_line(face, edge)
        normals.append(normal)
        targets.append(intercept + distance)
    if len(normals) == 2:
        n1, n2 = normals
        determinant = n1[0] * n2[1] - n1[1] * n2[0]
        if abs(determinant) < 1e-3:
            raise ValueError('Hole reference edges must not be parallel or nearly parallel.')
        point = np.linalg.solve(np.asarray(normals), targets)
    elif normals:
        normal = normals[0]
        point = point + (targets[0] - np.dot(normal, point)) * normal
    return tuple(map(float, point))


def resolve_hole_reference(reference, shape, feature_id, names):
    from UI.model.geometry_references import resolve_reference

    if not isinstance(reference, dict) or reference.get('kind') != 'edge':
        raise ValueError('A Hole position reference must name an edge.')
    # Normalized endpoints must match closely. Losing a boundary edge must
    # never silently snap a hole to a nearby edge or a different split result.
    return resolve_reference({**reference, 'track_survivors': False}, shape, feature_id,
                             tolerance=1.e-5, body_names=names)
