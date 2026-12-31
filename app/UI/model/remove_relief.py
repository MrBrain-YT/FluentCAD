"""Delete complete prismatic reliefs without unifying unrelated stock faces.

The outer walls of a letter end on an inner wire of the stock. Its inner
walls end on the *outer* wires of coplanar islands. Any openings inside those
islands must move to the restored support, even when the island disappears.
An independent drill through the cap instead needs its wall re-trimmed.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from math import isclose

import build123d as cad
from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.BRepTools import BRepTools_ReShape
from OCP.Standard import Standard_Failure
from OCP.TopoDS import TopoDS

from UI.model.solid_topology import has_closed_edges
from UI.model.heal_face_partitions import _exact_volume
from UI.model.heal_worker import encode
from UI.model.offset_face_chain import TangentFaceGraph
from UI.model.prismatic_face_offset import _proved_side
from UI.model.split_face_review import native_face_area


@dataclass(frozen=True)
class _Relief:
    cap: cad.Face
    support: cad.Face
    mouth: cad.Wire
    islands: tuple[cad.Face, ...]
    drills: tuple[tuple[cad.Face, cad.Edge], ...]
    shift: float


def _drill(wall, rim, normal, shift):
    """Keep the other end of a complete cylindrical bore in the stock."""
    if (wall.geom_type != cad.GeomType.CYLINDER or not _proved_side(wall, normal)
            or rim.geom_type != cad.GeomType.CIRCLE or not rim.is_closed or len(wall.edges()) != 3):
        raise ValueError('Not a complete axial bore.')
    far, = [e for e in wall.edges() if e != rim and e.geom_type == cad.GeomType.CIRCLE]
    depth = (rim.arc_center - far.arc_center).dot(normal)
    if (not far.is_closed or min(depth, depth + shift) <= 1.e-7
            or wall.normal_at(rim.start_point()).dot(rim.start_point() - rim.arc_center) >= 0.):
        raise ValueError('The bore does not continue into the stock.')
    return wall, far


def _profile(i, faces, adjacent, picks, used):
    cap = faces[i]
    neighbors = {edge: j for j, _, edge in adjacent[i]}
    outer = cap.outer_wire().edges()
    if any(neighbors.get(e) not in picks for e in outer):
        return None
    normal = cap.normal_at()

    def foot_of(edges):
        # Each wall runs from exactly one cap edge to a corresponding
        # edge on a common planar support. Leave open slots to OCCT.
        feet, supports = set(), set()
        for edge in edges:
            j = neighbors[edge]
            if j not in picks or j in used or not _proved_side(faces[j], normal):
                raise ValueError('Missing or non-prismatic relief wall.')
            used.add(j)
            (k, _, foot), = [row for row in adjacent[j] if row[0] not in picks]
            feet.add(foot)
            supports.add(faces[k])
        base, = supports
        if base.geom_type != cad.GeomType.PLANE or (normal - base.normal_at()).length > 1.e-9:
            raise ValueError('The cap and support must be parallel and face the same way.')
        return base, feet

    used.add(i)
    support, feet = foot_of(outer)
    mouth, = [wire for wire in support.inner_wires() if set(wire.edges()) == feet]
    shift = (support.center() - cap.center()).dot(normal)
    if abs(shift) <= 1.e-7:
        raise ValueError('The selected patch is a partition of the support.')
    islands, drills = [], []
    for loop in cap.inner_wires():
        edges = loop.edges()
        if len(edges) == 1 and neighbors[edges[0]] not in picks:
            drills.append(_drill(faces[neighbors[edges[0]]], edges[0], normal, shift))
            continue
        island, feet = foot_of(edges)
        if (set(island.outer_wire().edges()) != feet
                or abs((island.center() - support.center()).dot(normal)) > 1.e-7):
            raise ValueError('An inner wall must end on a complete coplanar island.')
        islands.append(island)
    return _Relief(cap, support, mouth, tuple(islands), tuple(drills), shift)


def _plans(body, selected):
    graph = TangentFaceGraph(body)
    faces = graph.faces
    wanted = set(selected)
    picks = {i for i, face in enumerate(faces) if face in wanted}
    if len(picks) != len(selected):
        return ()
    adjacent = graph._edges_of_body(0)
    plans, used = [], set()
    for i in sorted(picks):
        if i not in used and faces[i].geom_type == cad.GeomType.PLANE:
            plan = _profile(i, faces, adjacent, picks, used)
            if plan is not None:
                plans.append(plan)
    if used != picks or not any(p.islands or p.drills for p in plans):
        return ()
    return plans


def _extend_drill(reshape, support, wall, far):
    normal = support.normal_at()
    height = (support.center() - far.arc_center).dot(normal)
    cylinder = cad.Face.extrude(far, normal * height)
    point = cylinder.position_at(.5, .5)
    if cylinder.normal_at(point).dot(wall.normal_at(point)) < 0:
        cylinder = -cylinder
    rim, = [e for e in cylinder.edges() if e != far and e.geom_type == cad.GeomType.CIRCLE]
    reshape.Replace(wall.wrapped, cylinder.wrapped)
    # The two occurrences of a shared edge on a closed shell are opposite.
    return cad.Wire([cad.Edge(TopoDS.Edge_s(rim.wrapped.Reversed()))])


def _clearance(relief, retained):
    # A cantilever can enter a pocket without touching a single picked face.
    # Both the shell check and signed volume can pass after burying it. Use
    # boxes only to discard distant faces, then test the exact swept region.
    shift = relief.cap.normal_at() * relief.shift
    bounds = relief.cap.bounding_box().add(relief.cap.moved(cad.Location(shift)).bounding_box())
    adjacent = {relief.support, *relief.islands, *(wall for wall, _ in relief.drills)}
    nearby = [f for f, box in retained if f not in adjacent and not bounds.wrapped.IsOut(box)]
    if not nearby:
        return True
    cap = cad.Face(BRepBuilderAPI_Copy(relief.cap.wrapped, True, False).Shape())
    swept = cad.Solid.extrude(cap, shift)
    return swept.is_valid and all(d > 1.e-7 for d in swept.distances(*nearby))


def _restore(body, selected, plans):
    reshape = BRepTools_ReShape()
    dropped = set(selected)
    retained = [(f, f.bounding_box().wrapped) for f in body.faces() if f not in dropped]
    mouths = {p.mouth for p in plans}
    groups = defaultdict(list)
    for plan in plans:
        if not _clearance(plan, retained):
            return None
        groups[plan.support].append(plan)
        dropped.update(plan.islands)
    if dropped.intersection(groups):
        return None
    for face in dropped:
        reshape.Remove(face.wrapped)
    builder = BRep_Builder()
    for support, reliefs in groups.items():
        restored = TopoDS.Face_s(support.wrapped.EmptyCopied())
        builder.Add(restored, support.outer_wire().wrapped)
        holes = [w for w in support.inner_wires() if w not in mouths]
        area = native_face_area(support)
        for relief in reliefs:
            area += native_face_area(relief.cap)
            for island in relief.islands:
                area += native_face_area(island)
                holes.extend(island.inner_wires())
            for wall, far in relief.drills:
                holes.append(_extend_drill(reshape, support, wall, far))
        for hole in holes:
            builder.Add(restored, hole.wrapped)
        if not isclose(native_face_area(cad.Face(restored)), area, rel_tol=5.e-8, abs_tol=1.e-8):
            return None
        reshape.Replace(support.wrapped, restored)
    result = cad.Solid(TopoDS.Solid_s(reshape.Apply(body.wrapped)))
    if (not result.is_valid or not has_closed_edges(result) or len(result.shells()) != len(body.shells())
            or len(result.faces()) != len(body.faces()) - len(dropped)):
        return None
    delta = sum(native_face_area(p.cap) * p.shift for p in plans)
    if not isclose(_exact_volume(result) - _exact_volume(body), delta, rel_tol=5.e-8, abs_tol=1.e-7):
        return None
    return result


def try_remove_relief(body: cad.Solid, selected: tuple[cad.Face, ...]) -> cad.Solid | None:
    """Restore closed island profiles and drilled caps, or defer to OCCT."""
    try:
        if not any(f.geom_type == cad.GeomType.PLANE and f.inner_wires() for f in selected):
            return None
        plans = _plans(body, selected)
        if not plans:
            return None
        if any(p.drills for p in plans):
            # Sweeping the far circle adds a pcurve. Never do that on an edge
            # shared with the source document, even for an unsuccessful edit.
            copy = BRepBuilderAPI_Copy(body.wrapped, True, False)
            copies = {cad.Face(copy.ModifiedShape(f.wrapped)) for f in selected}
            body = cad.Solid(copy.Shape())
            mapped = tuple(f for f in body.faces() if f in copies)
            if len(mapped) != len(selected):
                return None
            selected = mapped
            plans = _plans(body, selected)
            if not plans:
                return None
        return _restore(body, selected, plans)
    except (KeyError, ValueError, RuntimeError, Standard_Failure):
        return None


def verify_relief(before: cad.Solid, selected: tuple[cad.Face, ...], after: cad.Solid) -> bool:
    """Require the complete oriented native result, including every surviving trim."""
    if not isinstance(after, cad.Solid):
        return False
    expected = try_remove_relief(before, selected)
    if expected is None or not after.is_valid or not has_closed_edges(after):
        return False
    # Adding the result to a Part changes the solid's Free flag. Compare
    # oriented faces individually, regardless of their traversal order.
    return (len(expected.shells()) == len(after.shells())
            and Counter(encode(f.wrapped) for f in expected.faces())
            == Counter(encode(f.wrapped) for f in after.faces()))
