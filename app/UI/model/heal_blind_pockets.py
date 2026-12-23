"""Close explicitly selected blind cavities using their native shell topology."""

from collections import defaultdict
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeSolid
from OCP.BRepLib import BRepLib
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.ShapeBuild import ShapeBuild_ReShape
from OCP.TopoDS import TopoDS
from OCP.TopLoc import TopLoc_Location
from OCP.Standard import Standard_Failure


HEAL_BLIND_POCKETS = 'heal_blind_pockets'
HEAL_BLIND_POCKETS_VERSION = 286
HEAL_CURVED_MOUTHS = 'heal_curved_blind_mouths'
HEAL_CURVED_MOUTHS_VERSION = 303
_CURVED = {cad.GeomType.CYLINDER,cad.GeomType.CONE,cad.GeomType.SPHERE,cad.GeomType.TORUS}
MAX_POCKETS = 12
MAX_REVIEW_FACES = 96
_TOPOLOGY_LIMIT = 1024
_REL_VOLUME = 5.e-8


@dataclass(frozen=True, slots=True)
class BlindPocket:
    faces: frozenset[int]
    mouth: int
    slot: int
    plug: cad.Solid
    mouth_area: float


def _incidence(faces):
    owners = defaultdict(set)
    for i, face in enumerate(faces):
        for edge in face.edges():
            owners[edge].add(i)
    if any(len(group) > 2 for group in owners.values()):
        raise ValueError('Blind pocket healing requires a manifold solid.')
    return owners


def _components(chosen, owners):
    graph = {i: set() for i in chosen}
    for neighbors in owners.values():
        selected = chosen & neighbors
        for i in selected:
            graph[i].update(selected - {i})
    components, pending = [], set(chosen)
    while pending:
        start = min(pending)
        component, todo = set(), [start]
        while todo:
            i = todo.pop()
            if i not in pending:
                continue
            pending.remove(i)
            component.add(i)
            todo.extend(graph[i] & pending)
        components.append(frozenset(component))
    if len(components) > MAX_POCKETS:
        raise ValueError(f'Heal up to {MAX_POCKETS} blind pockets per solid.')
    return tuple(components)


def _make_solid(shells):
    builder = BRepBuilderAPI_MakeSolid()
    for shell in shells:
        builder.Add(shell.wrapped)
    solid = builder.Solid()
    if not BRepLib.OrientClosedSolid_s(solid):
        raise ValueError('The reviewed faces do not enclose a closed volume.')
    result = cad.Solid(solid)
    if not result.is_valid or not math.isfinite(result.volume) or result.volume <= 1.e-8:
        raise ValueError('The reviewed faces do not enclose a valid positive volume.')
    return result


def _isolated(shape):
    copy = BRepBuilderAPI_Copy(shape.wrapped,True,False)
    if not copy.IsDone() or copy.Shape().IsNull():
        raise ValueError('Could not isolate the reviewed pocket topology.')
    return copy.Shape()


def _volume(shape):
    props = GProp_GProps()
    error = BRepGProp.VolumeProperties_s(shape.wrapped,props,1.e-10,True,False)
    volume = props.Mass()
    if not math.isfinite(error) or error>1.e-7 or not math.isfinite(volume):
        raise ValueError('Could not verify the exact curved pocket volume.')
    return volume


def _volume_of_common(first, second, *, curved=False):
    a,b = (_isolated(shape) if curved else shape.wrapped for shape in (first,second))
    common = BRepAlgoAPI_Common(a,b)
    if not common.IsDone() or common.Shape().IsNull():
        raise ValueError('Could not verify the material surrounding the pocket.')
    return sum((_volume(solid) if curved else solid.volume) for solid in cad.Compound(common.Shape()).solids())


def _mouth_patch(mouth,wire,tolerance):
    if mouth.geom_type==cad.GeomType.PLANE:
        return cad.Face(wire)
    # The pcurves already belong to this exact cylinder, cone, sphere or
    # torus. Preserve them on the native support rather than using a planar
    # cap or fitting a new patch from the 3-D boundary.
    location = TopLoc_Location()
    surface = BRep_Tool.Surface_s(mouth.wrapped, location)
    local = TopoDS.Wire_s(wire.wrapped.Moved(location.Inverted()))
    rebuilt = BRepBuilderAPI_MakeFace(surface, local, True)
    if not rebuilt.IsDone() or rebuilt.Shape().IsNull():
        raise ValueError('Could not recover the complete curved native mouth loop.')
    face = cad.Face(TopoDS.Face_s(rebuilt.Face().Moved(location)))
    if (not face.is_valid or face.geom_type!=mouth.geom_type or face.inner_wires()
            or {edge for edge in face.outer_wire().edges()}!={edge for edge in wire.edges()}
            or face.area<=tolerance**2):
        raise ValueError('The curved pocket mouth crosses a seam or has a degenerate native boundary.')
    return face


def _mouth_area(face):
    if face.geom_type==cad.GeomType.PLANE:
        return face.area
    from UI.model.split_face_review import native_face_area
    return native_face_area(face)


def _restore_mouth(mouth, holes, removed, tolerance, area):
    if mouth.geom_type==cad.GeomType.PLANE:
        result = cad.Face(mouth.outer_wire(),[wire for i,wire in enumerate(holes) if i not in removed])
    else:
        rewrite = ShapeBuild_ReShape()
        for i in sorted(removed):
            rewrite.Remove(holes[i].wrapped)
        native = rewrite.Apply(mouth.wrapped)
        if native.IsNull():
            raise ValueError('Could not remove exactly the reviewed inner loops from the curved face.')
        result = cad.Face(TopoDS.Face_s(native))
    expected = [wire for i,wire in enumerate(holes) if i not in removed]
    if (not result.is_valid or result.geom_type!=mouth.geom_type
            or len(result.inner_wires())!=len(expected)
            or not math.isclose(_mouth_area(result),area,rel_tol=_REL_VOLUME,abs_tol=tolerance**2)):
        raise ValueError('The mouth could not be restored without changing retained boundaries.')
    for wire in expected:
        if sum(set(wire.edges())==set(old.edges()) for old in result.inner_wires())!=1:
            raise ValueError('A retained opening changed while restoring the reviewed mouth.')
    point = mouth.position_at(.43,.47)
    if result.normal_at(point).dot(mouth.normal_at(point))<0.:
        result = -result
    return result


def _review_one(body, faces, owners, group, tolerance, curved):
    # A periodic side can use the same seam twice. Only edges that are also
    # incident to unselected faces are candidate mouth edges.
    contact = [(edge, neighbors - group) for edge, neighbors in owners.items()
               if neighbors & group and neighbors - group]
    exterior = set().union(*(outside for _, outside in contact))
    if len(exterior) != 1:
        raise ValueError('Select every wall and floor of a blind pocket with one complete planar mouth.')
    mouth, = exterior
    cap = faces[mouth]
    if cap.geom_type != cad.GeomType.PLANE and not (curved and cap.geom_type in _CURVED):
        raise ValueError('The pocket mouth must be one planar face or a supported native curved face.')
    outer_boundary = {edge for edge, _ in contact}
    holes = tuple(cap.inner_wires())
    slots = [slot for slot, wire in enumerate(holes) if set(wire.edges()) == outer_boundary]
    if len(slots) != 1:
        raise ValueError('The selected cavity must join one complete inner loop, not an outer perimeter.')
    slot, = slots
    disk = _mouth_patch(cap,holes[slot],tolerance)
    plug = _make_solid((cad.Shell([*(faces[i] for i in sorted(group)), disk]),))
    if len(plug.shells()) != 1 or len(plug.faces()) != len(group) + 1:
        raise ValueError('The selected pocket is not bounded by one closed cavity shell.')
    if _volume_of_common(body,plug,curved=curved) > max(tolerance**3,(_volume(plug) if curved else plug.volume)*_REL_VOLUME):
        raise ValueError('The proposed plug occupies existing material, not only a blind void.')
    return BlindPocket(group, mouth, slot, plug, _mouth_area(disk))


def review_blind_pockets(body, selected, *, curved=False):
    if not isinstance(body, cad.Solid) or not body.is_valid:
        raise ValueError('Choose a valid solid before reviewing blind pockets.')
    faces, wanted = tuple(body.faces()), tuple(selected)
    if not 1 <= len(wanted) <= MAX_REVIEW_FACES or len(faces) > _TOPOLOGY_LIMIT:
        raise ValueError('The reviewed pocket exceeds the supported face count.')
    indices = []
    for face in wanted:
        found = [i for i, actual in enumerate(faces) if face.is_same(actual)]
        if len(found) != 1 or found[0] in indices:
            raise ValueError('Choose distinct pocket faces belonging to the target solid.')
        indices.append(found[0])
    owners = _incidence(faces)
    scale = body.bounding_box().size.length
    if not math.isfinite(scale) or not 1.e-6 < scale < 1.e6:
        raise ValueError('The solid exceeds the supported pocket healing range.')
    tolerance = max(4.e-7, 2.e-9 * scale)
    pockets = []
    for group in _components(frozenset(indices), owners):
        pocket = _review_one(body, faces, owners, group, tolerance, curved)
        for prior in pockets:
            if (prior.mouth, prior.slot) == (pocket.mouth, pocket.slot) or _volume_of_common(prior.plug,pocket.plug,curved=curved) > tolerance**3:
                raise ValueError('The reviewed blind cavities overlap or share an ambiguous mouth.')
        pockets.append(pocket)
    return faces, tuple(pockets), tolerance


def heal_blind_pockets(body, selected, *, curved=False):
    """Remove only proven cavity walls, retaining the exact adjacent stock."""
    try:
        if curved:
            isolated = BRepBuilderAPI_Copy(body.wrapped,True,False)
            if not isolated.IsDone() or isolated.Shape().IsNull():
                raise ValueError('Could not isolate the curved pocket without changing source geometry.')
            picks = [isolated.ModifiedShape(face.wrapped) for face in selected]
            body = cad.Solid(isolated.Shape())
            selected = tuple(face for face in body.faces() if any(face.wrapped.IsSame(pick) for pick in picks))
            if len(selected)!=len(picks):
                raise ValueError('Could not retain all curved pocket wall references.')
        faces, pockets, tolerance = review_blind_pockets(body, selected, curved=curved)
        if curved and not any(faces[pocket.mouth].geom_type in _CURVED for pocket in pockets):
            raise ValueError('No reviewed pocket has a native curved mouth.')
        volume = _volume if curved else lambda shape:shape.volume
        removed = set().union(*(pocket.faces for pocket in pockets))
        slots = defaultdict(set)
        for pocket in pockets:
            slots[pocket.mouth].add(pocket.slot)
        remapped = {}
        for i, closed in slots.items():
            cap = faces[i]
            holes = tuple(cap.inner_wires())
            expected = _mouth_area(cap)+sum(pocket.mouth_area for pocket in pockets if pocket.mouth==i)
            remapped[i] = _restore_mouth(cap,holes,closed,tolerance,expected)
        by_face = {face: i for i, face in enumerate(faces)}
        changed = removed | slots.keys()
        shells = []
        for shell in body.shells():
            indices = [by_face[face] for face in shell.faces()]
            shells.append(cad.Shell([remapped.get(i, faces[i]) for i in indices if i not in removed])
                          if any(i in changed for i in indices) else shell)
        result = _make_solid(shells)
        expected = volume(body) + sum(volume(pocket.plug) for pocket in pockets)
        if (len(result.shells()) != len(body.shells()) or len(result.faces()) != len(faces) - len(removed)
                or not math.isclose(volume(result), expected, rel_tol=_REL_VOLUME, abs_tol=1.e-8)
                or not math.isclose(_volume_of_common(body,result,curved=curved), volume(body), rel_tol=_REL_VOLUME, abs_tol=1.e-8)
                or any(not math.isclose(_volume_of_common(pocket.plug,result,curved=curved), volume(pocket.plug),
                                         rel_tol=_REL_VOLUME, abs_tol=1.e-8) for pocket in pockets)):
            raise ValueError('Healing did not preserve the old material and fill exactly the reviewed pockets.')
        return result
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('OpenCascade could not heal the reviewed blind pockets.') from exc
