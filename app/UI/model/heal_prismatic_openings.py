"""Close only explicitly selected through openings in a proven uniform prism."""

from dataclasses import dataclass
from itertools import combinations
import math

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.Standard import Standard_Failure

from UI.model.prismatic_face_offset import _area_and_topology, _proved_side, _solid_boolean


_MAX_FACES = 120
_MAX_OPENINGS = 24


@dataclass(frozen=True)
class _Opening:
    wire: cad.Wire
    walls: frozenset[int]


@dataclass(frozen=True)
class PrismaticStock:
    body: cad.Solid
    faces: tuple[cad.Face, ...]
    cap_indices: tuple[int, int]
    groups: tuple[_Opening, ...]
    normal: cad.Vector
    height: float
    tolerance: float

    @property
    def caps(self):
        return tuple(self.faces[i] for i in self.cap_indices)

    @property
    def outer(self):
        return self.groups[0]

    @property
    def openings(self):
        return self.groups[1:]


def _same_volume(actual, expected, tolerance):
    return math.isclose(actual, expected, rel_tol=5.e-8, abs_tol=tolerance**3)


def _members(faces, cap_index, wire):
    members = set()
    for edge in wire.edges():
        hits = [i for i, face in enumerate(faces)
                if i != cap_index and any(edge.is_same(candidate) for candidate in face.edges())]
        if len(hits) != 1:
            raise ValueError('Each opening rim edge must have exactly one incident wall.')
        members.add(hits[0])
    if not members:
        raise ValueError('A reviewed opening has no walls.')
    return frozenset(members)


def _profile(body, faces, first, second, tolerance):
    cap, opposite = faces[first], faces[second]
    if cap.normal_at().dot(opposite.normal_at()) > -1. + 1.e-9:
        return None
    normal = opposite.normal_at().normalized()
    height = (opposite.center() - cap.center()).dot(normal)
    if height <= tolerance:
        return None
    shift = normal * height
    if not _area_and_topology(cap.moved(cad.Location(shift)), opposite, tolerance):
        return None
    lower = [cap.outer_wire(), *cap.inner_wires()]
    upper = [opposite.outer_wire(), *opposite.inner_wires()]
    lower_groups = [_Opening(w, _members(faces, first, w)) for w in lower]
    upper_groups = [_members(faces, second, w) for w in upper]
    all_walls = frozenset(range(len(faces))) - {first, second}
    # Both caps must attach to the same full walls for each wire. A split
    # height, blind floor, transverse opening or a side shared by two wires
    # cannot be silently filled via an inferred extrusion.
    if (lower_groups[0].walls != upper_groups[0]
            or {g.walls for g in lower_groups} != set(upper_groups)
            or frozenset().union(*(g.walls for g in lower_groups)) != all_walls
            or sum(len(g.walls) for g in lower_groups) != len(all_walls)
            or any(not _proved_side(faces[i], normal) for i in all_walls)):
        return None
    # Compare the source to an independent exact extrusion, not a sampled
    # cross-section or a volume-only guess.
    witness = cad.Solid.extrude(cap, shift)
    if (not witness.is_valid or len(witness.faces()) != len(faces)
            or not _same_volume(witness.volume, body.volume, tolerance)
            or not _same_volume(_solid_boolean(BRepAlgoAPI_Common, body, witness).volume,
                                body.volume, tolerance)):
        return None
    return PrismaticStock(body, tuple(faces), (first, second), tuple(lower_groups), normal, height, tolerance)


def verified_uniform_prism(body, selected, *, side_walls=False, cap_witnesses=None):
    """Return one oriented isolated stock and indices of the original picks."""
    if not body.is_valid or len(body.shells()) != 1 or not 1 <= len(selected) <= _MAX_FACES:
        raise ValueError('Choose complete through-opening walls or the end caps of one solid.')
    originals = tuple(body.faces())
    wanted = frozenset(i for i, face in enumerate(originals) if any(face.is_same(pick) for pick in selected))
    if len(wanted) != len(selected) or not 3 <= len(originals) <= _MAX_FACES:
        raise ValueError('The selected supports must belong uniquely to a supported prismatic body.')
    # An isolated working B-rep avoids changing wire tolerances shared
    # with another document or history step.
    copy = BRepBuilderAPI_Copy(body.wrapped, True, False)
    if not copy.IsDone() or copy.Shape().IsNull():
        raise ValueError('Could not isolate the selected opening walls.')
    stock = cad.Solid(copy.Shape())
    oriented = tuple(stock.faces())
    faces = []
    for original in originals:
        mapped = copy.ModifiedShape(original.wrapped)
        hits = [face for face in oriented if not mapped.IsNull() and face.wrapped.IsSame(mapped)]
        if len(hits) != 1:
            raise ValueError('Could not retain the oriented faces of the selected body.')
        faces.append(hits[0])
    caps = [i for i, face in enumerate(faces) if face.geom_type == cad.GeomType.PLANE
            and 1 <= len(face.inner_wires()) <= _MAX_OPENINGS]
    tol = max(1.e-7, 1.e-9 * stock.bounding_box().size.length)
    if cap_witnesses is not None:
        if not side_walls or len(cap_witnesses) != 2:
            raise ValueError('Two exact witnesses are required for the uniform stock caps.')
        hits = [tuple(i for i, face in enumerate(originals) if face.is_same(witness))
                for witness in cap_witnesses]
        if any(len(group) != 1 for group in hits):
            raise ValueError('The reviewed end caps no longer belong uniquely to the stock.')
        first, second = (group[0] for group in hits)
        if first == second or {first, second} & wanted or any(faces[i].geom_type != cad.GeomType.PLANE for i in (first, second)):
            raise ValueError('Choose lateral supports distinct from the original planar end caps.')
        proof = _profile(stock, faces, first, second, tol) or _profile(stock, faces, second, first, tol)
        if proof is None:
            raise ValueError('The reviewed end caps do not bound one exact uniform extrusion.')
        return proof, wanted
    if side_walls and not caps:
        # A non-pierced candidate must identify exactly one extrusion axis
        # from the unsplit caps and selected original wall supports.
        candidates = [i for i, face in enumerate(faces)
                      if i not in wanted and face.geom_type == cad.GeomType.PLANE and not face.inner_wires()]
        if len(candidates) > 24:
            raise ValueError('Too many candidate cap faces to identify a unique extrusion axis.')
        proofs = []
        for first, second in combinations(candidates, 2):
            try:
                option = _profile(stock, faces, first, second, tol)
                if option is None:
                    option = _profile(stock, faces, second, first, tol)
            except ValueError:
                continue
            if option is not None:
                proofs.append(option)
        if len(proofs) != 1:
            raise ValueError('The selected walls do not identify one unique uniform extrusion axis.')
        return proofs[0], wanted
    if len(caps) != 2:
        raise ValueError('Healing through openings requires exactly two matching pierced caps.')
    first, second = sorted(caps, key=lambda i: tuple(faces[i].center()))
    proof = _profile(stock, faces, first, second, tol)
    if proof is None:
        proof = _profile(stock, faces, second, first, tol)
    if proof is None:
        raise ValueError('The solid is not one uniform extrusion with complete through openings.')
    if side_walls and wanted.intersection(proof.cap_indices):
        raise ValueError('Choose side walls of the extrusion, not its end caps.')
    return proof, wanted


def _heal_proved_prism(proof, wanted):
    body, faces, cap = proof.body, proof.faces, proof.caps[0]
    lower_groups, tolerance = proof.groups, proof.tolerance
    height, shift = proof.height, proof.normal * proof.height
    all_walls = frozenset(range(len(faces))) - set(proof.cap_indices)
    if wanted.intersection(lower_groups[0].walls):
        raise ValueError('Select every wall of each complete through opening; blind or unrelated walls are not filled.')
    picked = [group for group in lower_groups[1:] if group.walls.intersection(wanted)]
    if not picked or frozenset().union(*(g.walls for g in picked)) != wanted:
        raise ValueError('Select every wall of each complete through opening; blind or unrelated walls are not filled.')

    retained = [group for group in lower_groups[1:] if not group.walls.intersection(wanted)]
    areas = [cad.Face(group.wire).area for group in picked]
    filled_profile = cad.Face(lower_groups[0].wire, [group.wire for group in retained])
    if (not filled_profile.is_valid or not _same_volume(filled_profile.area - cap.area, sum(areas), tolerance)):
        raise ValueError('The selected opening rims cannot be filled without changing the cap outline.')
    output = cad.Solid.extrude(filled_profile, shift)
    old_volume = body.volume
    if (not output.is_valid or len(output.shells()) != 1
            or len(output.faces()) != len(faces) - len(wanted)
            or not _same_volume(output.volume - old_volume, sum(areas) * height, tolerance)
            or not _same_volume(_solid_boolean(BRepAlgoAPI_Common, body, output).volume,
                                old_volume, tolerance)):
        raise ValueError('The exact through-opening fill could not be verified.')
    output_faces = list(output.faces())
    for i in sorted(all_walls - wanted):
        face = faces[i]
        matching = [candidate for candidate in output_faces if candidate.geom_type == face.geom_type
                    and _area_and_topology(face, candidate, tolerance)]
        if len(matching) != 1:
            raise ValueError('Filling the opening would alter an unselected wall.')
    expected_caps = (filled_profile, filled_profile.moved(cad.Location(shift)))
    for expected in expected_caps:
        matching = [candidate for candidate in output_faces if candidate.geom_type == cad.GeomType.PLANE
                    and _area_and_topology(expected, candidate, tolerance)]
        if len(matching) != 1:
            raise ValueError('Filling the opening would alter an unselected rim.')
    return output



def heal_prismatic_openings(body, selected):
    """Fill verified whole through openings; never infer partly picked walls."""
    try:
        proof, wanted = verified_uniform_prism(body, selected)
        return _heal_proved_prism(proof, wanted)
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('OpenCascade could not fill the selected through openings.') from exc
