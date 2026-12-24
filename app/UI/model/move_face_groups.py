"""Simultaneous independent motions of named groups of planar supports."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from scipy.spatial.transform import Rotation

from UI.model.move_planar_faces import _move_support, _triple
from UI.model.replace_face import MAX_REPLACE_FACES, _closed_polyhedron, _planes, _same_plane, _vector

MOVE_FACE_GROUPS = 'move_face_groups'
MOVE_FACE_GROUPS_VERSION = 293
MOVE_OPENING_GROUPS = 'move_opening_groups'
MOVE_OPENING_GROUPS_VERSION = 295
MAX_MOVE_GROUPS = 12
MOTION_VECTORS = ('translation', 'rotation', 'pivot')


@dataclass(frozen=True)
class FaceMotion:
    indices: tuple[int, ...]
    translation: tuple[float, ...]
    rotation: tuple[float, ...]
    pivot: tuple[float, ...]


def valid_motion_record(row, *, axial=False):
    from UI.model.move_axial_caps import CAP_NORMAL_DISTANCE

    return isinstance(row, dict) and (
        axial and set(row) == {'target_faces', CAP_NORMAL_DISTANCE}
        and type(row[CAP_NORMAL_DISTANCE]) in (int, float, str)
        or set(row) == {'target_faces', *MOTION_VECTORS}
        and all(isinstance(row[key], list) and len(row[key]) == 3 for key in MOTION_VECTORS))


def move_group_records(parameters):
    from UI.model.move_axial_caps import MOVE_AXIAL_CAPS
    from UI.model.move_mixed_ends import END_PLANE_MOVE_MODES
    from UI.model.prismatic_side_walls import PRISMATIC_SIDE_WALLS

    from UI.model.move_blind_pockets import MOVE_BLIND_POCKET_GROUPS
    from UI.model.move_curved_blind_pockets import MOVE_CURVED_BLIND_GROUPS

    from UI.model.move_native_through import MOVE_NATIVE_THROUGH_GROUPS, NATIVE_THROUGH_CURVED_MOVE, NATIVE_THROUGH_ROTATION

    from UI.model.offset_tapered_passages import TAPERED_PASSAGE_STOCK_MOVE

    modifiers = {MOVE_OPENING_GROUPS, MOVE_BLIND_POCKET_GROUPS, MOVE_CURVED_BLIND_GROUPS,
                 MOVE_NATIVE_THROUGH_GROUPS, TAPERED_PASSAGE_STOCK_MOVE, PRISMATIC_SIDE_WALLS,
                 MOVE_AXIAL_CAPS, *END_PLANE_MOVE_MODES}.intersection(parameters)
    allowed = {NATIVE_THROUGH_ROTATION, NATIVE_THROUGH_CURVED_MOVE}.intersection(parameters)
    if allowed and (MOVE_NATIVE_THROUGH_GROUPS not in modifiers or any(parameters[key] is not True for key in allowed)):
        raise ValueError('Invalid native passage group motion settings.')
    rows = parameters.get(MOVE_FACE_GROUPS)
    if (set(parameters) != {MOVE_FACE_GROUPS,*modifiers,*allowed} or len(modifiers) > 1
            or any(parameters[mode] is not True for mode in modifiers) or not isinstance(rows, list) or not 2 <= len(rows) <= MAX_MOVE_GROUPS
            or any(not valid_motion_record(row, axial=MOVE_AXIAL_CAPS in modifiers) for row in rows)):
        raise ValueError(f'Choose two to {MAX_MOVE_GROUPS} complete Move Faces groups.')
    return rows


def _same_volume(left, right):
    common = BRepAlgoAPI_Common(left.wrapped, right.wrapped)
    return (common.IsDone() and not common.Shape().IsNull()
            and math.isclose(sum(solid.volume for solid in cad.Compound(common.Shape()).solids()),
                             left.volume, rel_tol=5.e-8, abs_tol=1.e-7))


def _build_one(body, chosen, motions):
    origin = _vector(body.center())
    tol = max(1.e-7, min(1.e-4, 2.e-8 * body.bounding_box().size.length))
    if (not body.is_valid or any(edge.geom_type != cad.GeomType.LINE for edge in body.edges())):
        raise ValueError('Grouped Move Faces needs a valid solid with straight edges.')
    sets = _planes(body, origin, tol)
    baseline, _ = _closed_polyhedron([support for support, _ in sets], origin, tol)
    if not math.isclose(body.volume, baseline.volume, rel_tol=5.e-8, abs_tol=1.e-7) or not _same_volume(body, baseline):
        raise ValueError('Grouped Move Faces needs convex planar stock.')
    plans, changed = [], set()
    for support, faces in sets:
        assignment = [chosen.get(face) for face in faces]
        owners = set(assignment)
        if owners == {None}:
            mapped = support
        else:
            if len(owners) != 1 or None in owners:
                raise ValueError('Keep all coplanar patches of one support in the same move group.')
            group, = owners
            motion, delta, pivot = motions[group]
            mapped = _move_support(support, origin, motion, delta, pivot)
            if _same_plane(support, mapped, tol):
                raise ValueError(f'Move group {group+1} leaves a selected support unchanged.')
            if np.dot(support.normal, mapped.normal) <= 1.e-7:
                raise ValueError(f'Move group {group+1} would reverse a selected support.')
            changed.add(group)
        if any(_same_plane(other, mapped, tol) for other in plans):
            raise ValueError('Two distinct supports would become coincident.')
        plans.append(mapped)
    result, _ = _closed_polyhedron(plans, origin, tol)
    generated = [_vector(face.normal_at()) for face in result.faces()]
    if any(not any(np.linalg.norm(support.normal-normal) < 1.e-7 for normal in generated) for support in plans):
        raise ValueError('A moved or untouched support changed orientation.')
    return result, changed


def review_move_face_groups(source, groups):
    """Rebuild each affected body once from the original support arrangement.

    Group order never changes geometry: each motion is evaluated against the
    same input face and simultaneous intersection defines the new boundaries.
    """
    if source is None or not hasattr(source, 'solids') or not source.is_valid:
        raise ValueError('Grouped Move Faces needs valid source solids.')
    bodies, faces = tuple(source.solids()), tuple(source.faces())
    if not 2 <= len(groups) <= MAX_MOVE_GROUPS:
        raise ValueError(f'Choose two to {MAX_MOVE_GROUPS} complete Move Faces groups.')
    face_groups, motions = {}, []
    for group_index, group in enumerate(groups):
        if not group.indices:
            raise ValueError('Choose at least one face in every move group.')
        for index in group.indices:
            if type(index) is not int or not 0 <= index < len(faces) or faces[index] in face_groups:
                raise ValueError('Choose distinct solid faces in the move groups.')
            face = faces[index]
            if face.geom_type != cad.GeomType.PLANE:
                raise ValueError('Move groups support planar faces only.')
            face_groups[face] = group_index
        translation = _triple(group.translation, 'translation', 1.e7)
        rotation = _triple(group.rotation, 'rotation', 360.)
        pivot = _triple(group.pivot, 'pivot', 1.e8)
        motions.append((Rotation.from_euler('xyz', rotation, degrees=True), translation, pivot))
    if len(face_groups) > MAX_REPLACE_FACES:
        raise ValueError(f'Choose at most {MAX_REPLACE_FACES} faces across move groups.')

    accounted, output, touched = set(), [], []
    for body_index, body in enumerate(bodies):
        owned = {face:face_groups[face] for face in body.faces() if face in face_groups}
        if not owned:
            output.append(body)
            continue
        if accounted.intersection(owned):
            raise ValueError('A move face has more than one solid owner.')
        accounted.update(owned)
        result, changed = _build_one(body, owned, motions)
        if changed != set(owned.values()):
            raise ValueError('A reviewed move group did not change its solid.')
        output.append(result)
        touched.append(body_index)
    if accounted != set(face_groups):
        raise ValueError('A move face does not have one exact solid owner.')
    result = cad.Part(output)
    if not result.is_valid or len(result.solids()) != len(bodies):
        raise ValueError('Move Faces groups did not preserve the resulting bodies.')
    return result, tuple(touched)

def review_move_opening_groups(source, groups, *, blind=False, curved=False, native_through=False, native_rotation=False, curved_through=False):
    from UI.model.move_prismatic_openings import move_prismatic_opening_groups
    from UI.model.move_blind_pockets import move_blind_pocket_groups
    from UI.model.move_curved_blind_pockets import move_curved_blind_pocket_groups
    from UI.model.move_native_through import move_native_through_groups

    if source is None or not hasattr(source, 'solids') or not source.is_valid:
        raise ValueError('Grouped Move Openings needs valid source solids.')
    bodies, faces = tuple(source.solids()), tuple(source.faces())
    if not 2 <= len(groups) <= MAX_MOVE_GROUPS:
        raise ValueError(f'Choose two to {MAX_MOVE_GROUPS} complete opening move groups.')
    seen, jobs = set(), [[] for _ in bodies]
    for group in groups:
        if not group.indices:
            raise ValueError('Choose at least one complete opening in every group.')
        remaining = set(group.indices)
        if (len(remaining) != len(group.indices) or remaining.intersection(seen)
                or any(type(i) is not int or not 0 <= i < len(faces) for i in remaining)):
            raise ValueError('Choose distinct opening walls in the move groups.')
        seen.update(remaining)
        for i, body in enumerate(bodies):
            owned = [faces[n] for n in group.indices if any(faces[n].is_same(face) for face in body.faces())]
            if owned:
                index_set = {n for n in group.indices if any(faces[n].is_same(face) for face in owned)}
                if not index_set <= remaining:
                    raise ValueError('A selected opening wall has more than one solid owner.')
                remaining -= index_set
                jobs[i].append((owned, group.translation, group.rotation, group.pivot))
        if remaining:
            raise ValueError('Every selected opening wall must have one exact solid owner.')
    if len(seen) > MAX_REPLACE_FACES:
        raise ValueError(f'Choose at most {MAX_REPLACE_FACES} walls across move groups.')
    output, touched = [], []
    for i, (body, tasks) in enumerate(zip(bodies, jobs, strict=True)):
        if tasks:
            if native_through:
                output.append(move_native_through_groups(body, tasks, allow_rotation=native_rotation, curved=curved_through))
            else:
                perform = move_curved_blind_pocket_groups if curved else move_blind_pocket_groups if blind else move_prismatic_opening_groups
                output.append(perform(body, tasks))
            touched.append(i)
        else:
            output.append(body)
    result = cad.Part(output)
    if not result.is_valid or len(result.solids()) != len(bodies):
        raise ValueError('Moving the opening groups did not preserve the resulting bodies.')
    return result, tuple(touched)
