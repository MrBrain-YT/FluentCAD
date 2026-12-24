"""Move reviewed planar ends along their normal, keeping native side supports."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np

from UI.model.move_planar_faces import _triple
from UI.model.offset_round_stock import _prove_round_stock, rebuild_round_stock
from UI.model.prismatic_face_offset import offset_prismatic_cap, offset_prismatic_caps
from UI.model.replace_face import MAX_REPLACE_FACES


MOVE_AXIAL_CAPS = 'move_native_axial_caps'
MOVE_AXIAL_CAPS_ARCHIVE = 583
CAP_NORMAL_DISTANCE = 'cap_normal_distance'


@dataclass(frozen=True)
class AxialCapMotion:
    index: int
    translation: tuple
    rotation: tuple = (0., 0., 0.)
    pivot: tuple = (0., 0., 0.)


def normal_cap_motion(shape, index, distance):
    """Resolve the actual outward direction at rebuild, not an archived world vector."""
    face = shape.faces()[index]
    if face.geom_type != cad.GeomType.PLANE:
        raise ValueError('Axial Cap Move requires a planar end face.')
    return AxialCapMotion(index, tuple(face.normal_at().normalized() * distance))


def _cap_travel(face, row):
    vector = _triple(row.translation, 'translation', 1e6)
    rotation = _triple(row.rotation, 'rotation', 360.)
    _triple(row.pivot, 'pivot', 1e8)
    if np.linalg.norm(rotation) > 1e-10:
        raise ValueError('Axial Cap Move uses translation only, not a rotation.')
    normal = np.asarray(tuple(face.normal_at().normalized()))
    distance = float(np.dot(normal, vector))
    if np.linalg.norm(vector - normal * distance) > max(1e-8, abs(distance) * 1e-9):
        raise ValueError('Translate along the selected cap normal, not across its face.')
    if not 1e-6 < abs(distance) <= 1e6:
        raise ValueError('Enter a nonzero bounded axial cap translation.')
    return distance


def _review_one(body, assignments):
    if not 1 <= len(assignments) <= 2:
        raise ValueError('Select one end or two opposing ends on each affected solid.')
    if len(assignments) == 2:
        a, b = [face for face, _ in assignments]
        if a.normal_at().normalized().dot(b.normal_at().normalized()) > -1. + 1e-9:
            raise ValueError('Two selected caps on one solid must face in opposite directions.')

    # A finite round band can continue the same sphere or taper beyond the
    # original end. A uniform prism or through-hole stock uses an exact cap
    # sweep instead. Neither mode substitutes a fitted support.
    try:
        _outer_face, outer, _inner_face, inner, ends, tolerance = _prove_round_stock(body)
    except ValueError:
        if len(assignments) == 2:
            return offset_prismatic_caps(body, assignments)
        ((face, distance),) = assignments
        return offset_prismatic_cap(body, face, distance)

    if any(not any(face.is_same(end) for end in ends) for face, _ in assignments):
        raise ValueError('Choose an actual end of the reviewed round stock.')
    changes = [next((delta for face, delta in assignments if face.is_same(end)), 0.) for end in ends]
    low, high = outer.start - changes[0], outer.end + changes[1]
    if not all(math.isfinite(value) for value in (low, high)):
        raise ValueError('The selected cap translation is outside the supported bounds.')
    return rebuild_round_stock(outer, inner, low, high, tolerance)


def review_axial_cap_motions(source, motions):
    """Rebuild each selected solid once and return the exact affected indices."""
    if source is None or not hasattr(source, 'solids') or not source.is_valid:
        raise ValueError('Axial Cap Move needs valid solid bodies.')
    bodies, faces = tuple(source.solids()), tuple(source.faces())
    motions = tuple(motions)
    if not 1 <= len(motions) <= MAX_REPLACE_FACES:
        raise ValueError('Choose one or more distinct planar caps.')
    indices = set()
    jobs = {}
    for row in motions:
        index = row.index
        if type(index) is not int or not 0 <= index < len(faces) or index in indices:
            raise ValueError('Choose one or more distinct planar caps.')
        indices.add(index)
        cap = faces[index]
        if cap.geom_type != cad.GeomType.PLANE:
            raise ValueError('Axial Cap Move requires a planar end face.')
        distance = _cap_travel(cap, row)
        owners = [i for i, body in enumerate(bodies) if any(face.is_same(cap) for face in body.faces())]
        if len(owners) != 1:
            raise ValueError('Every reviewed cap must belong to exactly one solid.')
        jobs.setdefault(owners[0], []).append((cap, distance))
    output = [(_review_one(body, jobs[i]) if i in jobs else body) for i, body in enumerate(bodies)]
    converted = cad.Part(output)
    if not converted.is_valid or len(converted.solids()) != len(bodies):
        raise ValueError('The axial cap movement did not preserve the resulting bodies.')
    return converted, tuple(sorted(jobs))
