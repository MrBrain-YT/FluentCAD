"""Move selected planar supports and re-intersect the remaining solid."""
import build123d as cad
import numpy as np
from scipy.spatial.transform import Rotation

from UI.model.replace_face import (_Support, _closed_polyhedron, _planes,
                                   _same_plane, _vector, MAX_REPLACE_FACES)

MOVE_PLANAR_FACES_KIND = 'move_planar_faces'


def _triple(values, label, limit):
    value = np.asarray(tuple(values), dtype=float)
    if value.shape != (3,) or not np.isfinite(value).all() or np.max(np.abs(value)) > limit:
        raise ValueError(f'Enter finite {label} coordinates.')
    return value


def _move_support(support, origin, motion, delta, pivot):
    point = origin + support.normal * support.distance
    normal = motion.apply(support.normal)
    moved = pivot + motion.apply(point - pivot) + delta
    return _Support(normal, float(normal @ (moved - origin)))


def _move_one(body, chosen, motion, delta, pivot):
    origin = _vector(body.center())
    tolerance = max(1e-7, min(1e-4, 2e-8 * body.bounding_box().size.length))
    plane_sets = _planes(body, origin, tolerance)
    supports = [support for support, _ in plane_sets]
    baseline, _ = _closed_polyhedron(supports, origin, tolerance)
    if not np.isclose(baseline.volume, body.volume, rtol=5e-8, atol=1e-7):
        raise ValueError('Move Faces needs a convex solid bounded by planar faces.')
    new = []
    changed = False
    for support, faces in plane_sets:
        count = sum(any(face.is_same(pick) for pick in chosen) for face in faces)
        if count and count != len(faces):
            raise ValueError('Select every coplanar patch of the support to move it.')
        moved = _move_support(support, origin, motion, delta, pivot) if count else support
        changed |= not _same_plane(support, moved, tolerance)
        new.append(moved)
    if not changed:
        raise ValueError('The movement leaves all selected face supports unchanged.')
    result, _ = _closed_polyhedron(new, origin, tolerance)
    return result


def move_planar_faces(shape, indices, translation, rotation=(0., 0., 0.), pivot=(0., 0., 0.)):
    """Transform selected analytic planes in world XYZ, then rebuild the body.

    No out-of-plane mesh warp or approximate curve matching. A transform
    that collapses a support, makes the body unbounded, or moves planes only
    tangentially is rejected rather than applying a partial operation.
    """
    if shape is None or not hasattr(shape, 'solids') or not shape.is_valid:
        raise ValueError('Move Faces needs valid solid bodies.')
    indices = tuple(indices)
    faces, bodies = list(shape.faces()), list(shape.solids())
    if (not 1 <= len(indices) <= MAX_REPLACE_FACES or any(type(i) is not int or not 0 <= i < len(faces) for i in indices)
            or len(set(indices)) != len(indices)):
        raise ValueError('Select distinct solid faces to move.')
    selected = [faces[i] for i in indices]
    if any(face.geom_type != cad.GeomType.PLANE for face in selected):
        raise ValueError('Move Faces currently accepts planar faces only.')
    translation = _triple(translation, 'translation', 1e7)
    rotation = _triple(rotation, 'rotation', 360.)
    pivot = _triple(pivot, 'pivot', 1e8)
    motion = Rotation.from_euler('xyz', rotation, degrees=True)
    jobs = [[face for face in body.faces() if any(face.is_same(pick) for pick in selected)] for body in bodies]
    if any(sum(old.is_same(candidate) for job in jobs for candidate in job) != 1 for old in selected):
        raise ValueError('Each selected face must have one unambiguous solid owner.')
    output = [_move_one(body, job, motion, translation, pivot) if job else body
              for body, job in zip(bodies, jobs, strict=True)]
    result = cad.Part(output)
    if not result.is_valid or len(result.solids()) != len(bodies):
        raise ValueError('Move Faces did not preserve the resulting bodies.')
    return result
