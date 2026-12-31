"""Rebuild bounded transitions where selected fillets meet other rounds."""
from dataclasses import dataclass
from math import degrees, isclose, pi

import build123d as cad
from build123d import Face, GeomType
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_Sewing
from OCP.TopoDS import TopoDS

from UI.model.advanced_seam_domains import _native_same_torus
from UI.model.heal_face_partitions import _area_covered
from UI.model.offset_face_chain import TangentFaceGraph, _tangent
from UI.model.split_face_review import same_patch_locus


@dataclass(frozen=True)
class RimJunction:
    edge_round: Face
    transitions: frozenset[Face]
    rim: frozenset[Face]

    def restored_rim(self, result):
        # A periodic seam can split one circular fillet in two. Both original
        # sectors must still exist on the very same torus after the rebuild.
        matches = [f for f in result if f.geom_type == GeomType.TORUS and all(
            _native_same_torus(old, f, 1.e-7) and _area_covered(old, f, 1.e-7, advanced=True)
            for old in self.rim)]
        if len(matches) != 1:
            raise ValueError('The adjacent circular fillet could not be preserved.')
        return matches[0]


def rim_junctions(body, selected):
    """Find a bounded rolling transition, never expand a tangent chain."""
    picked = set(selected)
    if not any(f.geom_type in (GeomType.CYLINDER, GeomType.BSPLINE, GeomType.TORUS) for f in picked):
        return ()
    types = {f.geom_type for f in body.faces()}
    if not {GeomType.BSPLINE, GeomType.CYLINDER, GeomType.TORUS} <= types:
        return ()
    graph = TangentFaceGraph(body)
    faces = graph.faces
    adjacent = graph._edges_of_body(0)
    result = []
    for i, face in enumerate(faces):
        if face.geom_type != GeomType.CYLINDER:
            continue
        bridges = {j for j, _, _ in adjacent[i] if faces[j].geom_type == GeomType.BSPLINE}
        if not bridges:
            continue
        planes = {j for j, _, edge in adjacent[i] if faces[j].geom_type == GeomType.PLANE
                  and edge.geom_type == GeomType.LINE and _tangent(edge, face, faces[j])}
        if len(planes) != 2:
            continue
        for bridge in sorted(bridges):
            # The bore's periodic seam can run through the transition itself
            # instead of through the torus. Treat its two halves together.
            pieces = {bridge} | {j for j, _, _ in adjacent[bridge] if j in bridges}
            if bridge != min(pieces) or len(pieces) > 2:
                continue
            if any(len(faces[j].edges()) != 4 or len(adjacent[j]) != 4 for j in pieces):
                continue
            sides = [link for j in sorted(pieces) for link in adjacent[j] if link[0] not in pieces]
            tori = [j for j, _, _ in sides if faces[j].geom_type == GeomType.TORUS]
            bore = [j for j, _, _ in sides if j != i and faces[j].geom_type == GeomType.CYLINDER]
            if (len(tori) != 2 or len(bore) != len(pieces) or len(set(bore)) != 1
                    or any(sum(n == bore[0] for n, _, _ in adjacent[j]) != 1 for j in pieces)):
                continue
            rim = frozenset(faces[j] for j in tori)
            transitions = frozenset(faces[j] for j in pieces)
            if picked.isdisjoint(rim | transitions | {face}):
                continue
            if not _native_same_torus(faces[tori[0]], faces[tori[1]], 1.e-7):
                continue
            if not all(_tangent(edge, faces[k], faces[j]) for k in pieces for j, _, edge in adjacent[k]):
                continue
            # Both sectors must actually join the same bore and one of the
            # picked round's planar supports. Coincident radii are insufficient.
            contacts = [{k for k, _, edge in adjacent[j] if (k in planes or k == bore[0])
                         and edge.geom_type == GeomType.CIRCLE and _tangent(edge, faces[j], faces[k])}
                        for j in tori]
            if contacts[0] != contacts[1] or len(contacts[0]) != 2 or bore[0] not in contacts[0]:
                continue
            result.append(RimJunction(face, transitions, rim))
    return tuple(result)


@dataclass(frozen=True)
class RimRepair:
    targets: tuple[Face, ...]
    restored: tuple[RimJunction, ...] = ()
    fill_sectors: bool = False


def _corner_caps(body, picked):
    """A rolling-ball corner cannot survive removal of one of its three rails."""
    rounds = {f for f in picked if f.geom_type == GeomType.CYLINDER}
    if not rounds or not any(f.geom_type == GeomType.SPHERE for f in body.faces()):
        return set()
    graph = TangentFaceGraph(body)
    adjacent = graph._edges_of_body(0)
    caps = set()
    for i, face in enumerate(graph.faces):
        if face.geom_type != GeomType.SPHERE or face in picked or len(adjacent[i]) != 3:
            continue
        neighbors = [(graph.faces[j], edge) for j, _, edge in adjacent[i]]
        if rounds.isdisjoint(f for f, _ in neighbors):
            continue
        if (len(face.edges()) == 3 and len({f for f, _ in neighbors}) == 3
                and all(f.geom_type == GeomType.CYLINDER and edge.geom_type == GeomType.CIRCLE
                        and isclose(f.radius, face.radius, abs_tol=1.e-7)
                        and _tangent(edge, face, f) for f, edge in neighbors)):
            caps.add(face)
    return caps


def plan_rim_repair(body, selected):
    """Derive the same bounded edit for execution, history and verification."""
    picked = set(selected)
    junctions = rim_junctions(body, picked)
    caps = _corner_caps(body, picked)
    if not junctions and not caps:
        return None
    picked.update(caps)
    if any(picked <= joint.rim for joint in junctions):
        return RimRepair(tuple(selected), fill_sectors=True)
    restored = []
    for joint in junctions:
        if joint.edge_round in picked:
            picked.update(joint.transitions)
        if not picked.isdisjoint(joint.rim):
            # Removing only part of the lip along with its changing support
            # can grow that exact sector back from the neighboring torus.
            if not (joint.rim | joint.transitions) <= picked:
                raise ValueError('Delete the individual rim sectors separately from their support.')
        elif joint.transitions <= picked:
            restored.append(joint)
    return RimRepair(tuple(f for f in body.faces() if f in picked), tuple(restored))


def _sector(face):
    """The missing material on one trimmed, quarter-round bore lip."""
    surface = BRepAdaptor_Surface(face.wrapped)
    torus = surface.Torus()
    u = surface.FirstUParameter()
    sweep = surface.LastUParameter() - u
    a, b = surface.FirstVParameter(), surface.LastVParameter()
    if not isclose(b - a, pi / 2, abs_tol=1.e-7) or not 0. < sweep < 2 * pi:
        raise ValueError('Expected a partial quarter-round fillet.')

    def point(v):
        return cad.Vector(surface.Value(u, v).Coord())

    # Complete the missing corner of the radial cross-section and sweep it
    # over just the selected azimuth. Its curved face must equal the pick.
    start, end = point(a), point(b)
    center = (point(0.) + point(pi)) / 2
    corner = start + end - center
    profile = cad.Wire([cad.Edge.make_three_point_arc(start, point((a + b) / 2), end),
                        cad.Edge.make_line(end, corner), cad.Edge.make_line(corner, start)])
    axis = cad.Axis(torus.Location().Coord(), torus.Axis().Direction().Coord())
    filler = cad.Solid.revolve(cad.Face(profile), degrees(sweep), axis)
    arc, = [f for f in filler.faces() if f.geom_type == GeomType.TORUS]
    witness = face.position_at(.5, .5)
    if not same_patch_locus(face, arc) or face.normal_at(witness).dot(arc.normal_at(witness)) > -.99999:
        raise ValueError('The selected rim does not match the fill sector.')
    return filler


def rim_fillers(selected):
    """Keep the other sectors, including the spline, in their original places."""
    additions, volume = [], 0.
    for face in selected:
        filler = _sector(face)
        volume += filler.volume
        for patch in filler.faces():
            if patch.geom_type == GeomType.TORUS:
                continue
            # Adjacent selected sectors share one internal radial cap.
            shared = next((f for f in additions if same_patch_locus(f, patch)), None)
            if shared is None:
                additions.append(patch)
            elif shared.geom_type == GeomType.PLANE and shared.normal_at().dot(patch.normal_at()) < -.99999:
                additions.remove(shared)
            else:
                raise ValueError('Ambiguous shared rim face.')
    return additions, volume


def fill_rim(body, selected):
    """Sew exact support extensions without extrapolating the fillet's spline."""
    patches, volume = rim_fillers(selected)
    copy = BRepBuilderAPI_Copy(body.wrapped, True, False)
    sewing = BRepBuilderAPI_Sewing(1.e-6)
    for face in body.faces():
        if face not in selected:
            sewing.Add(copy.ModifiedShape(face.wrapped))
    for patch in patches:
        sewing.Add(patch.wrapped)
    sewing.Perform()
    if sewing.NbFreeEdges() or sewing.NbMultipleEdges() or sewing.NbDeletedFaces():
        raise ValueError('The selected rim did not close.')
    solid = cad.Solid(cad.Shell(TopoDS.Shell_s(sewing.SewedShape())))
    if (not solid.is_valid or not solid.is_manifold or solid.volume <= body.volume
            or not isclose(solid.volume - body.volume, volume, rel_tol=1.e-5, abs_tol=1.e-7)):
        raise ValueError('Invalid solid after restoring the rim.')
    return solid
