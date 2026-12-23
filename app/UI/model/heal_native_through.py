"""Close complete native passages by proving and filling their exact voids."""

from collections import defaultdict
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.Standard import Standard_Failure
from OCP.TopoDS import TopoDS

from UI.model.heal_blind_pockets import (
    MAX_REVIEW_FACES, _CURVED, _components, _incidence, _make_solid, _mouth_area, _mouth_patch, _restore_mouth,
    _volume, _volume_of_common,
)


HEAL_NATIVE_THROUGH = 'heal_native_through_passages'
HEAL_NATIVE_THROUGH_ARCHIVE = 428
HEAL_CURVED_THROUGH = 'heal_curved_through_mouths'
HEAL_CURVED_THROUGH_ARCHIVE = 432
_TOP_LIMIT = 1024
_REL_TOL = 5.e-8


@dataclass(frozen=True)
class Mouth:
    face: int
    slot: int
    area: float


@dataclass(frozen=True)
class Passage:
    faces: frozenset
    mouths: tuple
    plug: cad.Solid


@dataclass(frozen=True)
class ReviewedPassages:
    body: cad.Solid
    faces: tuple
    selected: frozenset
    tolerance: float
    passages: tuple
    pick_indices: tuple


def _isolated_review(body, selected):
    if (not isinstance(body, cad.Solid) or not body.is_valid
            or not 1 <= len(selected) <= MAX_REVIEW_FACES):
        raise ValueError('Choose a valid solid and distinct complete passage walls.')
    original = tuple(body.faces())
    table = {face: i for i, face in enumerate(original)}
    wanted = tuple(table.get(pick) for pick in selected)
    if None in wanted or len(set(wanted)) != len(selected) or len(original) > _TOP_LIMIT:
        raise ValueError('Every passage face must belong to one bounded solid.')
    copier = BRepBuilderAPI_Copy(body.wrapped, True, False)
    if not copier.IsDone() or copier.Shape().IsNull():
        raise ValueError('Could not isolate the reviewed passage geometry.')
    witnesses = tuple(copier.ModifiedShape(original[i].wrapped) for i in wanted)
    fresh = cad.Solid(copier.Shape())
    faces = tuple(fresh.faces())
    indexed = {face: i for i, face in enumerate(faces)}
    indices = tuple(indexed.get(cad.Face(TopoDS.Face_s(witness))) if not witness.IsNull() else None
                    for witness in witnesses)
    if None in indices or len(set(indices)) != len(wanted):
        raise ValueError('Could not retain all selected passage faces.')
    size = fresh.bounding_box().size.length
    if not math.isfinite(size) or not 1.e-6 < size < 1.e6:
        raise ValueError('The selected passage exceeds the supported model range.')
    return fresh, faces, indices, max(4.e-7, 2.e-9 * size)


def _review_passage(body, faces, owners, group, picked, tolerance, *, curved=False):
    contact = defaultdict(set)
    for edge, adjacent in owners.items():
        outside = adjacent - group
        if group & adjacent:
            for other in outside:
                contact[other].add(edge)
    if not (1 if curved else 2) <= len(contact) <= 4 or contact.keys() & picked:
        raise ValueError('Select every wall of a passage with two to four complete mouths.')
    patches, mouths = [], []
    for index, boundary in sorted(contact.items()):
        cap = faces[index]
        if cap.geom_type != cad.GeomType.PLANE and not (curved and cap.geom_type in _CURVED):
            raise ValueError('The contacted passage mouths must lie on reviewed planar or analytic round faces.')
        holes = tuple(cap.inner_wires())
        unclaimed = set(boundary)
        for slot, wire in enumerate(holes):
            native_edges = set(wire.edges())
            if not native_edges or not native_edges <= unclaimed:
                continue
            patch = _mouth_patch(cap, wire, tolerance)
            area = _mouth_area(patch)
            if not patch.is_valid or area <= tolerance**2:
                raise ValueError('A reviewed mouth does not enclose a positive native patch.')
            patches.append(patch)
            mouths.append(Mouth(index, slot, area))
            unclaimed.difference_update(native_edges)
        if unclaimed or (not curved and sum(m.face == index for m in mouths) != 1):
            raise ValueError('Each passage mouth must match one complete inner loop, not an outer perimeter.')
    if not 2 <= len(mouths) <= 4:
        raise ValueError('Select every wall of a passage with two to four complete mouths.')
    plug = _make_solid((cad.Shell([*(faces[i] for i in sorted(group)), *patches]),))
    if len(plug.shells()) != 1 or len(plug.faces()) != len(group) + len(patches):
        raise ValueError('The selected passage did not form one complete native void.')
    volume = _volume(plug)
    if _volume_of_common(body, plug, curved=True) > max(tolerance**3, volume * _REL_TOL):
        raise ValueError('The recovered passage includes material instead of only the reviewed void.')
    return Passage(group, tuple(mouths), plug)


def review_native_through_passages(body, selected, *, curved=False):
    body, faces, picks, tolerance = _isolated_review(body, tuple(selected))
    selected = frozenset(picks)
    owners = _incidence(faces)
    passages = []
    used_slots = set()
    for group in _components(selected, owners):
        passage = _review_passage(body, faces, owners, group, selected, tolerance, curved=curved)
        slots = {(mouth.face, mouth.slot) for mouth in passage.mouths}
        if slots & used_slots or any(_volume_of_common(prior.plug, passage.plug, curved=True) > tolerance**3
                                     for prior in passages):
            raise ValueError('The selected passages overlap or share an ambiguous mouth.')
        passages.append(passage)
        used_slots.update(slots)
    if curved and not any(faces[mouth.face].geom_type in _CURVED for item in passages for mouth in item.mouths):
        raise ValueError('Choose a complete passage with at least one native curved mouth.')
    return ReviewedPassages(body, faces, selected, tolerance, tuple(passages), picks)


def close_reviewed_passages(review):
    body, faces = review.body, review.faces
    selected, tolerance, passages = review.selected, review.tolerance, review.passages
    by_face = defaultdict(list)
    for passage in passages:
        for mouth in passage.mouths:
            by_face[mouth.face].append(mouth)
    replacements = {}
    for index, mouths in by_face.items():
        cap = faces[index]
        expected = _mouth_area(cap) + sum(mouth.area for mouth in mouths)
        replacements[index] = _restore_mouth(cap, tuple(cap.inner_wires()), {m.slot for m in mouths},
                                             tolerance, expected)
    ordinal = {face: i for i, face in enumerate(faces)}
    shells = []
    for shell in body.shells():
        indices = [ordinal[face] for face in shell.faces()]
        touched = any(i in selected or i in replacements for i in indices)
        shells.append(cad.Shell([replacements.get(i, faces[i]) for i in indices if i not in selected])
                      if touched else shell)
    result = _make_solid(shells)
    previous = _volume(body)
    gained = sum(_volume(passage.plug) for passage in passages)
    if (len(result.shells()) != len(body.shells()) or len(result.faces()) != len(faces) - len(selected)
            or not math.isclose(_volume(result), previous + gained, rel_tol=_REL_TOL, abs_tol=1.e-7)
            or not math.isclose(_volume_of_common(body, result, curved=True), previous,
                                rel_tol=_REL_TOL, abs_tol=1.e-7)
            or any(not math.isclose(_volume_of_common(passage.plug, result, curved=True), _volume(passage.plug),
                                    rel_tol=_REL_TOL, abs_tol=1.e-7) for passage in passages)):
        raise ValueError('Healing did not fill exactly the reviewed passages while preserving original material.')
    return result


def heal_native_through_passages(body, selected, *, curved=False):
    """Restore only the contacted complete inner wires on the original caps."""
    try:
        return close_reviewed_passages(review_native_through_passages(body, selected, curved=curved))
    except (RuntimeError, Standard_Failure) as error:
        raise ValueError('Could not restore the reviewed passage boundaries.') from error
