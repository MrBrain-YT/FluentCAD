"""Move complete constant-section openings without moving the solid itself."""

from itertools import combinations
import math

import build123d as cad
import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.Standard import Standard_Failure
from scipy.spatial.transform import Rotation

from UI.model.heal_prismatic_openings import _same_volume, verified_uniform_prism
from UI.model.move_planar_faces import _triple
from UI.model.prismatic_face_offset import _area_and_topology, _solid_boolean, _whole_face_area

MOVE_THROUGH_OPENINGS = 'move_through_openings'


def _move_wire(wire, motion, delta, pivot, normal):
    """Apply a proper axis rotation to exact curves, not a resampled profile."""
    angle_vec = motion.as_rotvec(degrees=True)
    angle = float(np.linalg.norm(angle_vec))
    if angle > 1.e-10:
        sign = float(angle_vec @ np.asarray(tuple(normal)))
        # A non-identity rotation preserving an oriented plane normal has
        # only this axis (including antiparallel rotation-vector encoding).
        wire = wire.rotate(cad.Axis(pivot, normal), math.copysign(angle, sign))
    return wire.moved(cad.Location(delta))


def _prove_layout(outer, pockets, tolerance):
    # A moved opening must fit strictly inside the exterior and remain
    # disjoint from every unchanged or moved opening. Edge separation alone
    # cannot exclude a pocket fully nested inside another.
    for patch in pockets:
        if (not patch.is_valid or not _whole_face_area(patch, outer, tolerance)
                or patch.outer_wire().distance_to(outer.outer_wire()) <= tolerance):
            raise ValueError('A moved opening would touch or leave the outside boundary.')
    for first, second in combinations(pockets, 2):
        if first.outer_wire().distance_to(second.outer_wire()) <= tolerance:
            raise ValueError('The openings would touch or intersect.')
        overlap = _solid_boolean(BRepAlgoAPI_Common, first, second)
        if sum(face.area for face in overlap.faces()) > tolerance**2:
            raise ValueError('The openings would overlap or enclose each other.')


def _prepare_opening_motion(proof, selected, translation, rotation, pivot):
    if selected.intersection(proof.outer.walls) or selected.intersection(proof.cap_indices):
        raise ValueError('Select only the side walls of the through openings to move.')
    affected = [i for i, group in enumerate(proof.openings) if group.walls.intersection(selected)]
    if not affected or frozenset().union(*(proof.openings[i].walls for i in affected)) != selected:
        raise ValueError('Select all the side walls of each through opening to move.')
    normal = proof.normal
    normal_array = np.asarray(tuple(normal))
    if (abs(float(translation @ normal_array)) > proof.tolerance
            or np.linalg.norm(rotation.apply(normal_array)-normal_array) > 1.e-9):
        raise ValueError('Move the openings in the cap plane or rotate around its normal.')
    # Discard only round-off below kernel tolerance, not a physical axial move.
    in_plane = cad.Vector(*(translation - (translation @ normal_array) * normal_array))
    return affected, rotation, in_plane, pivot


def _move_proved_prism(proof, motions):
    normal, tol = proof.normal, proof.tolerance
    profile_lo = proof.caps[0]
    outer = cad.Face(proof.outer.wire)
    wires = [group.wire for group in proof.openings]
    assigned = set()
    for selected, translation, rotation, pivot in motions:
        affected, rotation, in_plane, pivot = _prepare_opening_motion(proof, selected, translation, rotation, pivot)
        if assigned.intersection(affected):
            raise ValueError('Each opening must belong to only one move group.')
        assigned.update(affected)
        changed = False
        for index in affected:
            original = proof.openings[index].wire
            moved = _move_wire(original, rotation, in_plane, pivot, normal)
            changed |= not _area_and_topology(cad.Face(original), cad.Face(moved), tol)
            wires[index] = moved
        if not changed:
            raise ValueError('The motion leaves the selected openings unchanged.')
    _prove_layout(outer, [cad.Face(wire) for wire in wires], tol)
    profile = cad.Face(proof.outer.wire, wires)
    shift = normal * proof.height
    if (not profile.is_valid or len(profile.inner_wires()) != len(proof.openings)
            or not _same_volume(profile.area, profile_lo.area, tol)):
        raise ValueError('The moved openings did not preserve the exact cap footprint area.')
    if _area_and_topology(profile_lo, profile, tol):
        raise ValueError('The combined motions would leave the original opening layout unchanged.')
    result = cad.Solid.extrude(profile, shift)
    if (not result.is_valid or len(result.shells()) != 1
            or len(result.faces()) != len(proof.faces)
            or not _same_volume(result.volume, proof.body.volume, tol)):
        raise ValueError('The opening move did not retain the reviewed body topology and volume.')
    for expected in (profile, profile.moved(cad.Location(shift))):
        hits = [face for face in result.faces() if face.geom_type == cad.GeomType.PLANE
                and _area_and_topology(expected, face, tol)]
        if len(hits) != 1:
            raise ValueError('The rebuilt body did not preserve the intended final opening rims.')
    if len(motions) > 1:
        retained = set(proof.outer.walls)
        for index, group in enumerate(proof.openings):
            if index not in assigned:
                retained.update(group.walls)
        candidates = tuple(result.faces())
        for index in sorted(retained):
            original = proof.faces[index]
            if sum(face.geom_type == original.geom_type and _area_and_topology(original, face, tol)
                   for face in candidates) != 1:
                raise ValueError('The reviewed opening groups changed an unrelated wall.')
    return result


def _motion_values(translation, rotation, pivot):
    movement = _triple(translation, 'translation', 1.e7)
    motion = Rotation.from_euler('xyz', _triple(rotation, 'rotation', 360.), degrees=True)
    about = cad.Vector(*_triple(pivot, 'pivot', 1.e8))
    return movement, motion, about


def move_prismatic_openings(body, selected, translation, rotation, pivot):
    """Transform complete openings in the cap plane of a verified extrusion."""
    movement, motion, about = _motion_values(translation, rotation, pivot)
    try:
        proof, owners = verified_uniform_prism(body, selected)
        return _move_proved_prism(proof, [(owners, movement, motion, about)])
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('OpenCascade could not move the selected through openings.') from exc


def move_prismatic_opening_groups(body, tasks):
    """Apply all opening motions against the same source, then check the final layout."""
    try:
        selected = tuple(face for faces, *vectors in tasks for face in faces)
        proof, all_indices = verified_uniform_prism(body, selected)
        original = tuple(body.faces())
        reviewed = []
        for faces, translation, rotation, pivot in tasks:
            picks = frozenset(i for i in all_indices if any(original[i].is_same(face) for face in faces))
            if len(picks) != len(faces):
                raise ValueError('Each selected opening wall must have one exact owner.')
            reviewed.append((picks, *_motion_values(translation, rotation, pivot)))
        result = _move_proved_prism(proof, reviewed)
        return result
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('OpenCascade could not move the reviewed through-opening groups.') from exc
