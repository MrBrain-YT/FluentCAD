"""One reviewed Thread operation over distinct, fully cylindrical faces."""
from itertools import combinations
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.transforms import body_index_for_face


THREAD_FACE_SET = 'thread_face_set'
THREAD_SET_ARCHIVE = 273
MAX_THREAD_FACES = 8
MAX_THREAD_SET_TURNS = 200


def thread_face_set_used(parameters):
    if THREAD_FACE_SET not in parameters:
        return False
    faces = parameters.get('faces')
    if (parameters[THREAD_FACE_SET] is not True or not isinstance(faces, list)
            or not 1 <= len(faces) <= MAX_THREAD_FACES
            or any(not isinstance(row, dict) or row.get('kind') != 'face' for row in faces)):
        raise ValueError('Save between one and eight cylindrical thread faces.')
    return True


def complete_thread_cylinder(face):
    if face.geom_type != cad.GeomType.CYLINDER or face.inner_wires():
        return False
    surface = BRepAdaptor_Surface(face.wrapped, True)
    u_range = surface.LastUParameter() - surface.FirstUParameter()
    height = surface.LastVParameter() - surface.FirstVParameter()
    if (not math.isclose(u_range, math.tau, abs_tol=1.e-9) or height <= 1.e-6
            or not math.isclose(face.area, math.tau * face.radius * height, rel_tol=1.e-8)):
        return False
    edges = face.edges()
    rims = [edge for edge in edges if edge.geom_type == cad.GeomType.CIRCLE and edge.is_closed]
    return (len(edges) == 3 and len(rims) == 2
            and all(math.isclose(edge.radius, face.radius, rel_tol=1.e-8) for edge in rims)
            and math.isclose((rims[0].arc_center - rims[1].arc_center).length, height,
                             rel_tol=1.e-8, abs_tol=1.e-7))


def common_thread_cylinders(shape, indices):
    from UI.model.solid_details import thread_cylinder

    faces = shape.faces()
    if (not 1 <= len(indices) <= MAX_THREAD_FACES or len(set(indices)) != len(indices)
            or any(type(index) is not int or not 0 <= index < len(faces) for index in indices)):
        raise ValueError('Select between one and eight distinct cylindrical faces.')
    result = []
    for index in indices:
        face = faces[index]
        if not complete_thread_cylinder(face):
            raise ValueError('Select complete cylindrical faces without side openings.')
        owner = body_index_for_face(shape, index)
        if owner is None:
            raise ValueError('A selected thread face does not have one unique owner.')
        _, radius, internal = thread_cylinder(face)
        result.append((owner, face, radius, internal))
    _, _, r0, i0 = result[0]
    if any(internal != i0 or not math.isclose(radius, r0, rel_tol=1.e-8, abs_tol=1.e-6)
           for _, _, radius, internal in result):
        raise ValueError('Use faces of the same diameter and thread side in one operation.')
    return tuple(result)


def apply_thread_face_set(shape, indices, pitch, depth, offset, length, left, modeled, **params):
    from UI.model.solid_details import thread_face, thread_span

    targets = common_thread_cylinders(shape, indices)
    # Resolve every span before any Boolean. This also keeps one invalid
    # blank, one too-short face or excessive total turns from committing
    # a subset of the reviewed operation.
    spans = [thread_span(face, pitch, depth, offset, length, cosmetic=not modeled, **params)
             for _, face, *_ in targets]
    if sum(span[-1] / span[-3] for span in spans) > MAX_THREAD_SET_TURNS + 1.e-8:
        raise ValueError('A thread set supports up to 200 turns in total.')
    if not modeled:
        return shape
    _certify_disjoint_owner_zones(targets, spans)
    bodies = list(shape.solids())
    for owner, face, _, _ in targets:
        old = bodies[owner]
        if not any(face.is_same(current) for current in old.faces()):
            raise ValueError('An earlier cut changed a different selected thread face.')
        changed = thread_face(old, face, pitch, depth, offset, length, left, modeled=True, **params)
        ordered = changed.solids()
        if (len(ordered) != 1 or not ordered[0].is_valid
                or old.volume - ordered[0].volume <= max(1.e-9, old.volume * 1.e-10)):
            raise ValueError('Each thread must remove material and keep one valid solid.')
        bodies[owner] = ordered[0]
    return cad.Part(bodies)


def _span_bounds(span):
    """Enclose both the helical cut and standard-specific blank cleanup."""
    axis, start, radius, original_radius, _, pitch, depth, length = span
    finish = start + axis.direction * length
    margin = max(2.e-6, 1.e-8 * max(radius, length, pitch))
    outer = max(radius + depth + min(depth / 5., pitch / 20.),
                original_radius + pitch if original_radius > radius else original_radius)
    return tuple((min(a, b) - lateral - margin, max(a, b) + lateral + margin)
                 for a, b, d in zip(start, finish, axis.direction, strict=True)
                 for lateral in (outer * math.sqrt(max(0., 1. - d*d)),))


def _certify_disjoint_owner_zones(targets, spans):
    bounds = [_span_bounds(span) for span in spans]
    for i, j in combinations(range(len(targets)), 2):
        if targets[i][0] != targets[j][0]:
            continue
        if not any(a1 < b0 or b1 < a0 for (a0, a1), (b0, b1) in zip(bounds[i], bounds[j], strict=True)):
            raise ValueError('Modeled thread zones on one body must not overlap.')
