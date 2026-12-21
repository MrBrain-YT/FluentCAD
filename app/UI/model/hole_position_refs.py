"""Position a Hole on a face using exact distances to straight and circular boundaries."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np

from UI.model.surface_operations import hole_face_frame


CIRCULAR_HOLE_REFERENCE = 'circular_boundary'
CIRCULAR_HOLE_BRANCH = 'circular_reference_branch'
HOLE_REFERENCE_ARCHIVE = 269


def is_circular_hole_edge(edge):
    return edge.geom_type == cad.GeomType.CIRCLE


def is_hole_reference_edge(edge):
    return edge.geom_type == cad.GeomType.LINE or is_circular_hole_edge(edge)


@dataclass(frozen=True)
class _CircularBoundary:
    center: np.ndarray
    radius: float
    side: int
    edge: cad.Edge


def _circular_boundary(face, edge):
    origin, _, u, v = hole_face_frame(face)
    if not is_circular_hole_edge(edge) or not any(edge.is_same(item) for item in face.edges()):
        raise ValueError('Select a circular boundary or arc of the placement face.')
    delta = np.asarray(tuple(edge.arc_center), dtype=float) - origin
    center = np.array([np.dot(delta, u), np.dot(delta, v)])
    radius = edge.radius
    if not math.isfinite(radius) or radius <= 1.e-5:
        raise ValueError('The circular reference is too small to define a hole position.')
    if edge.is_closed:
        outside = any(edge.is_same(item) for item in face.outer_wire().edges())
        side = -1 if outside else 1
    else:
        # A convex or concave arc can belong to the outer wire. Verify
        # which side is material at interior points, not at end vertices.
        side = None
        step = min(radius / 100, max(1.e-5, min(edge.length * 1.e-4, radius * 1.e-4)))
        for station in (.25, .5, .75):
            sample = edge.position_at(station)
            outward = (sample - edge.arc_center).normalized()
            inside = [face.is_inside(tuple(sample + outward * sign * step)) for sign in (-1, 1)]
            if inside[0] == inside[1] or (side is not None and side != (1 if inside[1] else -1)):
                raise ValueError('The material side of this arc is ambiguous.')
            side = 1 if inside[1] else -1
    return _CircularBoundary(center, radius, side, edge)


def _circular_foot(face, boundary, point):
    delta = point - boundary.center
    length = math.hypot(*delta)
    if length <= 1.e-6:
        raise ValueError('Place the hole off the circular center before setting the distance.')
    foot = boundary.center + boundary.radius * delta / length
    if not boundary.edge.is_closed:
        origin, _, u, v = hole_face_frame(face)
        vertex = cad.Vertex(*(origin + u * foot[0] + v * foot[1]))
        if boundary.edge.distance_to(vertex) > max(1.e-6, boundary.radius * 1.e-9):
            raise ValueError('The radial projection must land on the selected arc.')
    return foot


def _cross(a, b):
    return float(a[0] * b[1] - a[1] * b[0])


def _side(point, center, axis, tol):
    side = _cross(axis, point - center)
    if abs(side) <= tol:
        raise ValueError('The hole position is ambiguous at a tangency or branch boundary.')
    return 1 if side > 0. else -1


def _with_signed_branch(point, center, axis, midpoint, half_span, tol, branch):
    # The branch is the same side of the fixed witness axis as the
    # original picked position. Do not jump to the other intersection,
    # even when it is the only one still inside the face.
    if half_span <= tol:
        raise ValueError('The hole position is ambiguous at a tangency or branch boundary.')
    perpendicular = np.array([-axis[1], axis[0]])
    branch = _side(point, center, axis, tol) if branch is None else branch
    return midpoint + branch * half_span * perpendicular


def _intersect_circle_line(point, center, radius, normal, intercept, tol, branch):
    height = intercept - float(np.dot(normal, center))
    if abs(height) > radius + tol:
        raise ValueError('The circular and straight hole distances do not intersect.')
    # Factored form avoids subtracting nearby squared distances.
    span = math.sqrt(max(0., (radius - abs(height)) * (radius + abs(height))))
    return _with_signed_branch(point, center, normal, center + height * normal, span, tol, branch)


def _intersect_circles(point, first, r1, second, r2, tol, branch):
    delta = second - first
    spacing = math.hypot(*delta)
    if spacing <= tol:
        raise ValueError('Concentric references do not define a unique hole position.')
    if spacing > r1 + r2 + tol or spacing < abs(r1 - r2) - tol:
        raise ValueError('The two circular hole distances do not intersect.')
    axis = delta / spacing
    height = (spacing + (r1 - r2) * (r1 + r2) / spacing) * .5
    span = math.sqrt(max(0., (r1 - abs(height)) * (r1 + abs(height))))
    return _with_signed_branch(point, first, axis, first + height * axis, span, tol, branch)


def _resolve_with_circles(face, point, lines, circles, branch):
    origin, _, u, v = hole_face_frame(face)
    tol = max(1.e-6, face.bounding_box().diagonal * 1.e-9)
    if any(radius <= tol for _, radius in circles):
        raise ValueError('The circular hole distance reaches or crosses the reference center.')
    boundary, radius = circles[0]
    center = boundary.center
    if len(circles) == 2:
        second, second_radius = circles[1]
        result = _intersect_circles(point, center, radius, second.center, second_radius, tol, branch)
    elif lines:
        normal, intercept = lines[0]
        result = _intersect_circle_line(point, center, radius, normal, intercept, tol, branch)
    else:
        delta = point - center
        distance = math.hypot(*delta)
        if distance <= tol:
            raise ValueError('Place the hole off the circular center before setting the distance.')
        result = center + radius * (delta / distance)
    if not np.isfinite(result).all() or not face.is_inside(tuple(origin + u * result[0] + v * result[1])):
        raise ValueError('The selected hole position branch is outside the placement face.')
    for boundary, _ in circles:
        _circular_foot(face, boundary, result)
    return result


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
    if is_circular_hole_edge(edge):
        boundary = _circular_boundary(face, edge)
        _circular_foot(face, boundary, np.asarray(offsets))
        return boundary.side * (math.hypot(*(np.asarray(offsets) - boundary.center)) - boundary.radius)
    inward, intercept = reference_line(face, edge)
    return float(np.dot(inward, offsets) - intercept)


def hole_reference_offsets(face, offsets, references, *, branch=None):
    """Solve one offset locus or intersect two exact loci without branch jumps."""
    if len(references) > 2:
        raise ValueError('Use at most two hole reference edges.')
    point = np.asarray(offsets, dtype=float)
    if point.shape != (2,) or not np.isfinite(point).all():
        raise ValueError('Hole position must contain two finite distances.')
    normals, targets, circles = [], [], []
    for edge, distance in references:
        if not math.isfinite(distance):
            raise ValueError('Hole reference distances must be finite.')
        if is_circular_hole_edge(edge):
            circle = _circular_boundary(face, edge)
            circles.append((circle, circle.radius + circle.side * distance))
        else:
            normal, intercept = reference_line(face, edge)
            normals.append(normal)
            targets.append(intercept + distance)
    if branch is not None and (type(branch) is not int or branch not in (-1, 1)
                               or not circles or len(references) != 2):
        raise ValueError('Invalid circular Hole branch.')
    if circles:
        point = _resolve_with_circles(face, point, list(zip(normals, targets)), circles, branch)
    elif len(normals) == 2:
        n1, n2 = normals
        determinant = n1[0] * n2[1] - n1[1] * n2[0]
        if abs(determinant) < 1e-3:
            raise ValueError('Hole reference edges must not be parallel or nearly parallel.')
        point = np.linalg.solve(np.asarray(normals), targets)
    elif normals:
        normal = normals[0]
        point = point + (targets[0] - np.dot(normal, point)) * normal
    return tuple(map(float, point))


def hole_reference_branch(face, offsets, edges):
    """Persist the chosen intersection side independently of later dimension edits."""
    circles = [_circular_boundary(face, edge) for edge in edges if is_circular_hole_edge(edge)]
    if len(edges) != 2 or not circles:
        return None
    center = circles[0].center
    if len(circles) == 2:
        delta = circles[1].center - center
        norm = math.hypot(*delta)
        if norm <= 1.e-6:
            raise ValueError('Concentric references do not define a unique hole position.')
        axis = delta / norm
    else:
        axis = reference_line(face, next(edge for edge in edges if not is_circular_hole_edge(edge)))[0]
    return _side(np.asarray(offsets), center, axis, max(1.e-6, face.bounding_box().diagonal * 1.e-9))


def hole_reference_witness(face, edge, offsets):
    """Get world endpoints for a radial or perpendicular viewport dimension line."""
    origin, _, u, v = hole_face_frame(face)
    point = np.asarray(offsets)
    if is_circular_hole_edge(edge):
        boundary = _circular_boundary(face, edge)
        foot = _circular_foot(face, boundary, point)
    else:
        normal, intercept = reference_line(face, edge)
        foot = point - normal * (np.dot(normal, point) - intercept)
    if np.linalg.norm(foot - point) <= 1.e-6:
        return None
    return tuple(origin + u * q + v * r for q, r in (foot, point))


def resolve_hole_reference(reference, shape, feature_id, names):
    from UI.model.geometry_references import resolve_reference

    if not isinstance(reference, dict) or reference.get('kind') != 'edge':
        raise ValueError('A Hole position reference must name an edge.')
    # Normalized endpoints must match closely. Losing a boundary edge must
    # never silently snap a hole to a nearby edge or a different split result.
    return resolve_reference({**reference, 'track_survivors': False}, shape, feature_id,
                             tolerance=1.e-5, body_names=names)


def circular_hole_archive_used(parameters):
    references = parameters.get('position_references')
    if not isinstance(references, list):
        if CIRCULAR_HOLE_BRANCH in parameters:
            raise ValueError('Invalid circular Hole branch.')
        return False
    used = False
    for record in references:
        if not isinstance(record, dict):
            continue
        reference = record.get('edge')
        if isinstance(reference, dict) and reference.get('version') == 3:
            reference = reference.get('local')
        circular = isinstance(reference, dict) and reference.get('geometry') == 'CIRCLE'
        marked = CIRCULAR_HOLE_REFERENCE in record
        if marked != circular or (marked and record[CIRCULAR_HOLE_REFERENCE] is not True):
            raise ValueError('Invalid circular Hole position reference.')
        used |= marked
    branch = parameters.get(CIRCULAR_HOLE_BRANCH)
    if used and len(references) == 2:
        if type(branch) is not int or branch not in (-1, 1):
            raise ValueError('Invalid circular Hole branch.')
    elif CIRCULAR_HOLE_BRANCH in parameters:
        raise ValueError('Invalid circular Hole branch.')
    return used
