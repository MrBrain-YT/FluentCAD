"""Move reviewed native passages only within their original mouth planes."""
from collections import defaultdict
from itertools import combinations
import math

import build123d as cad
import numpy as np
from OCP.Standard import Standard_Failure
from OCP.gp import gp_Ax1, gp_Trsf

from UI.model.heal_blind_pockets import _volume, _volume_of_common
from UI.model.heal_native_through import close_reviewed_passages, review_native_through_passages
from UI.model.move_prismatic_openings import _motion_values, _prove_layout
from UI.model.move_curved_blind_pockets import _cap_reappears, _prove_apertures, _support_unchanged
from UI.model.prismatic_face_offset import _area_and_topology


MOVE_NATIVE_THROUGH = 'move_native_through_passages'
MOVE_NATIVE_THROUGH_ARCHIVE = 429
MOVE_NATIVE_THROUGH_GROUPS = 'move_native_through_groups'
MOVE_NATIVE_THROUGH_GROUPS_ARCHIVE = 430
NATIVE_THROUGH_ROTATION = 'rotate_native_through'
NATIVE_THROUGH_ROTATION_ARCHIVE = 431
NATIVE_THROUGH_CURVED_MOVE = 'move_native_curved_mouths'
NATIVE_THROUGH_CURVED_MOVE_ARCHIVE = 433
_REL = 5.e-8


def _group_motions(review, tasks, allow_rotation):
    assigned = {}
    cursor = 0
    for picks, translation, rotation, pivot in tasks:
        end = cursor + len(picks)
        indices = frozenset(review.pick_indices[cursor:end])
        chosen = tuple(item for item in review.passages if item.faces <= indices)
        cursor = end
        if not chosen or set().union(*(item.faces for item in chosen)) != indices:
            raise ValueError('Keep every wall of each native passage in one move group.')
        movement, turn, about = _motion_values(translation, rotation, pivot)
        angle = turn.magnitude()
        rotating = angle > 1.e-10
        if rotating and not allow_rotation:
            raise ValueError('Translate native passages without rotation.')
        delta = cad.Vector(*movement)
        if not rotating and delta.length <= review.tolerance:
            raise ValueError('Enter a nonzero translation for every reviewed passage group.')
        pose = cad.Location(delta)
        if rotating:
            axis = cad.Vector(*(turn.as_rotvec() / angle))
            trsf = gp_Trsf()
            trsf.SetRotation(gp_Ax1(about.to_pnt(), axis.to_dir()), angle)
            pose = pose * cad.Location(trsf)
        for item in chosen:
            if item.faces in assigned:
                raise ValueError('A reviewed passage cannot belong to two move groups.')
            for mouth in item.mouths:
                cap = review.faces[mouth.face]
                if cap.geom_type != cad.GeomType.PLANE:
                    native = pose.wrapped.Transformation()
                    def point(p):
                        return cad.Vector(p.to_pnt().Transformed(native).Coord())
                    _support_unchanged(cap, turn, point, review.tolerance)
                    continue
                normal = cap.normal_at()
                n = np.asarray(tuple(normal))
                if rotating and np.linalg.norm(turn.apply(n) - n) > 1.e-9:
                    raise ValueError('Rotation must preserve the orientation of every original passage mouth plane.')
                if abs(delta.dot(normal)) > review.tolerance:
                    raise ValueError('Translate along every original passage mouth plane, not through a cap.')
            assigned[item.faces] = pose
        if rotating and all(math.isclose(_volume_of_common(item.plug, item.plug.moved(pose), curved=True),
                                         _volume(item.plug), rel_tol=_REL, abs_tol=1.e-7) for item in chosen):
            raise ValueError('The selected rotation leaves the native passage geometry unchanged.')
    if len(assigned) != len(review.passages):
        raise ValueError('Each reviewed passage must have one translation.')
    return assigned


def _relocated_caps(faces, passages, transforms, tolerance):
    selected = defaultdict(dict)
    for passage in passages:
        for mouth in passage.mouths:
            selected[mouth.face][mouth.slot] = transforms[passage.faces]
    caps, curved = {}, {}
    for index, slots in sorted(selected.items()):
        cap = faces[index]
        if cap.geom_type != cad.GeomType.PLANE:
            motions = {i: (i, lambda face, transform=where: face.moved(transform)) for i, where in slots.items()}
            curved[index], _ = _prove_apertures(cap, motions, tolerance)
            continue
        outer = cap.outer_wire()
        wires = tuple(wire.moved(slots[i]) if i in slots else wire for i, wire in enumerate(cap.inner_wires()))
        _prove_layout(cad.Face(outer), [cad.Face(wire) for wire in wires], tolerance)
        expected = cad.Face(outer, wires)
        if (not expected.is_valid or len(expected.inner_wires()) != len(wires)
                or not math.isclose(expected.area, cap.area, rel_tol=_REL, abs_tol=1.e-7)):
            raise ValueError('The translated passages did not retain the original planar mouths.')
        caps[index] = expected
    return caps, curved


def move_native_through_groups(body, tasks, *, allow_rotation=False, curved=False):
    """Check all final passage locations before removing any material."""
    if not isinstance(tasks, (tuple, list)) or not 1 <= len(tasks) <= 12 or any(not task[0] for task in tasks):
        raise ValueError('Choose up to twelve distinct native passage motion groups.')
    try:
        combined = tuple(face for picks, *_ in tasks for face in picks)
        review = review_native_through_passages(body, combined, curved=curved)
        stock, faces, tolerance = review.body, review.faces, review.tolerance
        if len(faces) > 256:
            raise ValueError('Translate native passages on a solid with at most 256 faces.')
        transforms = _group_motions(review, tasks, allow_rotation)
        caps, curved_caps = _relocated_caps(faces, review.passages, transforms, tolerance)
        filled = close_reviewed_passages(review)
        moved = tuple(item.plug.moved(transforms[item.faces]) for item in review.passages)
        wall_poses = {i: transforms[item.faces] for item in review.passages for i in item.faces}
        for plug in moved:
            if not math.isclose(_volume_of_common(filled, plug, curved=True), _volume(plug), rel_tol=_REL, abs_tol=1.e-7):
                raise ValueError('A translated passage would leave the stock or intersect an unreviewed void.')
        for first, last in combinations(moved, 2):
            if first.distance_to(last) <= tolerance:
                raise ValueError('The translated passages would touch or intersect.')
        changed = filled.cut(*moved)
        pieces = tuple(changed.solids())
        if len(pieces) != 1 or not pieces[0].is_valid:
            raise ValueError('Moving the passages did not leave one valid solid.')
        result, = pieces
        actual = tuple(result.faces())
        if (len(result.shells()) != len(stock.shells()) or len(actual) != len(faces)
                or not math.isclose(_volume(result), _volume(stock), rel_tol=_REL, abs_tol=1.e-7)):
            raise ValueError('Moving the passages changed stock volume or topology.')
        # Verify every cavity wall was moved exactly, every cap retained the
        # reviewed openings, and every unrelated face survived unchanged.
        matches = set()
        boxes = tuple(face.bounding_box(optimal=True) for face in actual)
        for i, original in enumerate(faces):
            want = caps[i] if i in caps else original.moved(wall_poses[i]) if i in wall_poses else original
            extent = want.bounding_box(optimal=True)
            found = []
            for j, (face, box) in enumerate(zip(actual, boxes, strict=True)):
                if (face.geom_type != want.geom_type or (box.min - extent.min).length > 4. * tolerance
                        or (box.max - extent.max).length > 4. * tolerance):
                    continue
                agrees = (_cap_reappears((face,), original, curved_caps[i], tolerance) if i in curved_caps
                          else _area_and_topology(face, want, tolerance))
                if agrees:
                    found.append(j)
            if len(found) != 1 or found[0] in matches:
                raise ValueError('Could not verify an original or translated passage face uniquely.')
            matches.add(found[0])
        return result
    except (RuntimeError, Standard_Failure) as error:
        raise ValueError('Could not translate the reviewed native passages.') from error


def move_native_through(body, selected, translation, rotation, pivot, *, allow_rotation=False, curved=False):
    return move_native_through_groups(body, [(selected, translation, rotation, pivot)],
                                      allow_rotation=allow_rotation, curved=curved)
