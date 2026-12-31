"""Re-trim a three-way spline blend on its actual planar supports.

A cylinder can stop on a transverse section, even when STEP represents that
section as a rational spline. A skew section ties the cylinder to the corner:
both must go or both must stay. No spline surface is extended or refitted.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from math import acos, isclose, isfinite

import build123d as cad
from build123d import GeomType
from OCP.BRep import BRep_Builder
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Check
from OCP.BRepBuilderAPI import (BRepBuilderAPI_Copy, BRepBuilderAPI_MakeEdge,
                                BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire)
from OCP.gp import gp_Dir, gp_Pln
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_FORWARD
from OCP.TopTools import TopTools_ListOfShape
from OCP.TopoDS import TopoDS, TopoDS_Shell, TopoDS_Solid

from UI.model.heal_worker import encode
from UI.model.offset_face_chain import TangentFaceGraph, _tangent
from UI.model.solid_topology import has_closed_edges


_ERRORS = (ValueError, RuntimeError, Standard_Failure)
_TOL = 1.e-7


@dataclass(frozen=True)
class _Arm:
    face: cad.Face
    section: cad.Edge
    rails: tuple[tuple[cad.Face, cad.Edge], ...]
    end: cad.Face
    rim: cad.Edge
    axis: cad.Vector
    finish: cad.Vector
    stop: cad.Vector | None
    sign: int


@dataclass(frozen=True)
class _Corner:
    joint: cad.Face
    point: cad.Vector
    arms: tuple[_Arm, ...]
    targets: tuple[cad.Face, ...]


def _transverse(section, point, axis):
    # Test the entire curve, not just its end stations. A B-spline can bow
    # out of a plane even when both endpoints are at exactly the same depth.
    curve = BRepAdaptor_Curve(section.wrapped)
    if section.geom_type == GeomType.CIRCLE:
        circle = curve.Circle()
        return (axis.cross(cad.Vector(circle.Axis().Direction().Coord())).length < 1.e-8
                and abs((cad.Vector(circle.Location().Coord()) - point).dot(axis)) < _TOL)
    if section.geom_type != GeomType.BSPLINE:
        return False
    spline = curve.BSpline()
    return all(abs((cad.Vector(spline.Pole(i).Coord()) - point).dot(axis)) < _TOL
               for i in range(1, spline.NbPoles() + 1))


def _arm(face, section, neighbors, supports, origin):
    rails = tuple((f, e) for f, e in neighbors if e.geom_type == GeomType.LINE)
    (end, rim), = [(f, e) for f, e in neighbors if e != section and e.geom_type != GeomType.LINE]
    if (len(rails) != 2 or len(face.edges()) != 4 or len(face.wires()) != 1
            or end.geom_type != GeomType.PLANE or rim.geom_type not in (GeomType.CIRCLE, GeomType.ELLIPSE)
            or any(not _tangent(e, face, f) for f, e in rails)):
        raise ValueError('Expected two straight tangent rails and a planar end.')
    opposite, = supports.difference(f for f, _ in rails)
    a, b = (f.normal_at() for f, _ in rails)
    cosine = a.dot(b)
    if abs(cosine) > .999:
        raise ValueError('Nearly parallel round supports.')
    axis = a.cross(b).normalized()
    # Compare the outward side of the cylinder with the radial direction.
    # On a pocket the same construction removes material instead of adding it.
    cylinder = BRepAdaptor_Surface(face.wrapped).Cylinder()
    radial = rails[0][1].position_at(.5) - cad.Vector(cylinder.Location().Coord())
    sign = 1 if radial.dot(a) > 0 else -1
    if sign * axis.dot(opposite.normal_at()) > 0:
        axis = -axis
    normal = end.normal_at()
    if abs(normal.dot(axis)) < .1:
        raise ValueError('Unbounded end plane.')
    finish = origin + axis * ((rim.start_point() - origin).dot(normal) / normal.dot(axis))
    radius = cylinder.Radius()
    # The centre lies on the intersection of the two inward offset
    # planes. Project it back onto each plane for the two tangent rails.
    center = origin - (a + b) * (sign * radius / (1. + cosine))
    for side, rail in rails:
        start, = set(rail.vertices()).intersection(section.vertices())
        last, = set(rail.vertices()).intersection(rim.vertices())
        foot = center + side.normal_at() * (sign * radius)
        # A tolerant three-way vertex may be off its two carrier lines.
        # Test the line itself. Such a vertex cannot anchor a new stop.
        if ((rail.position_at(.5) - foot).cross(axis).length > _TOL
                or (last.center() - foot).cross(axis).length > _TOL
                or (start.center() - origin).dot(axis) <= _TOL
                or (last.center() - start.center()).dot(axis) <= _TOL):
            raise ValueError('Inconsistent round offsets.')
    stop = origin + axis * (section.start_point() - origin).dot(axis)
    if (not _transverse(section, stop, axis)
            or any(abs((v.center() - stop).dot(axis)) > _TOL for v in section.vertices())):
        stop = None
    elif not isclose(section.length, radius * acos(cosine), rel_tol=1.e-6, abs_tol=_TOL):
        raise ValueError('Not a complete circular section.')
    return _Arm(face, section, rails, end, rim, axis, finish, stop, sign)


def _plan(body, selected):
    if (not isinstance(body, cad.Solid) or not 1 <= len(selected) <= 4
            or any(not isinstance(f, cad.Face) or f.geom_type not in (GeomType.CYLINDER, GeomType.BSPLINE)
                   for f in selected) or len(set(selected)) != len(selected)):
        return None
    graph = TangentFaceGraph(body)
    faces = graph.faces
    if not any(f.geom_type == GeomType.BSPLINE for f in faces) or len(body.shells()) != 1:
        return None
    adjacent = graph._edges_of_body(0)
    picked = {faces.index(f) for f in selected}
    joints = {i for i in picked if faces[i].geom_type == GeomType.BSPLINE}
    for i in picked:
        if faces[i].geom_type == GeomType.CYLINDER:
            joints.update(j for j, _, _ in adjacent[i] if faces[j].geom_type == GeomType.BSPLINE)
    if len(joints) != 1:
        return None
    index, = joints
    joint = faces[index]
    boundary = adjacent[index]
    if (len(joint.wires()) != 1 or not 3 <= len(boundary) == len(joint.edges()) <= 6
            or len({j for j, _, _ in boundary}) != len(boundary)):
        return None
    strips = [(j, e) for j, _, e in boundary if faces[j].geom_type == GeomType.CYLINDER]
    if len(strips) != 3 or not picked <= {index} | {j for j, _ in strips}:
        return None
    sides = {j: [(faces[k], e) for k, _, e in adjacent[j]] for j, _ in strips}
    supports = {f for neighbors in sides.values() for f, e in neighbors if e.geom_type == GeomType.LINE}
    if len(supports) != 3 or any(f.geom_type != GeomType.PLANE for f in supports):
        return None
    for j, _, edge in boundary:
        neighbor = faces[j]
        if neighbor.geom_type != GeomType.CYLINDER and neighbor not in supports:
            return None
        # Also accept the small G1 errors of a six-sided setback patch.
        for t in (.1, .3, .5, .7, .9):
            p = edge.position_at(t)
            if joint.normal_at(p).dot(neighbor.normal_at(p)) < .99975:
                return None

    # Solve the three plane equations near the joint, including drafted walls.
    anchor = strips[0][1].start_point()
    sides_in_order = [f for f in faces if f in supports]
    a, b, c = (side.normal_at() for side in sides_in_order)
    det = a.dot(b.cross(c))
    if abs(det) < .05:
        return None
    origin = anchor
    for side, dual in zip(sides_in_order, (b.cross(c), c.cross(a), a.cross(b)), strict=True):
        location = BRepAdaptor_Surface(side.wrapped).Plane().Location()
        origin = origin + dual * ((cad.Vector(location.Coord()) - anchor).dot(side.normal_at()) / det)
    arms = tuple(_arm(faces[j], e, sides[j], supports, origin) for j, e in strips)
    if len({a.sign for a in arms}) != 1 or len({frozenset(f for f, _ in arm.rails) for arm in arms}) != 3:
        return None
    chosen = {faces[i] for i in picked}
    coupled = {joint} | {a.face for a in arms if a.stop is None}
    if chosen.intersection(coupled):
        chosen.update(coupled)
    return _Corner(joint, origin, arms, tuple(f for f in faces if f in chosen))


def _plane(edges, *, old=None, axis=None, inner=None):
    # Use the same native edges on both incident faces. No global sewing or
    # unification: both can change unrelated partitions and periodic seams.
    items = TopTools_ListOfShape()
    for e in edges:
        items.Append(e.wrapped)
    builder = BRepBuilderAPI_MakeWire()
    builder.Add(items)
    if not builder.IsDone() or len(cad.Wire(builder.Wire()).edges()) != len(edges):
        raise ValueError('Incomplete support boundary.')
    if old is not None:
        axis = old.normal_at()
        plane = BRepAdaptor_Surface(old.wrapped).Plane()
    else:
        plane = gp_Pln(edges[0].start_point().to_pnt(), gp_Dir(*axis))
    maker = BRepBuilderAPI_MakeFace(plane, builder.Wire(), True)
    if old is not None:
        forward = cad.Face(TopoDS.Face_s(old.wrapped.Oriented(TopAbs_FORWARD)))
        if inner is not None:
            replacement = cad.Face(maker.Face()).outer_wire().wrapped.Reversed()
            maker = BRepBuilderAPI_MakeFace(plane, forward.outer_wire().wrapped, True)
            maker.Add(TopoDS.Wire_s(replacement))
        for hole in forward.inner_wires():
            if inner is None or not hole.is_same(inner):
                maker.Add(hole.wrapped)
    patch = cad.Face(maker.Face())
    return patch if patch.normal_at().dot(axis) > 0 else -patch


def _line(a, b):
    return cad.Edge(BRepBuilderAPI_MakeEdge(a.wrapped, b.wrapped).Edge())


def _rebuild(body, plan):
    # Building wires can update p-curves and tolerances on shared edges.
    # Work exclusively on a private copy, including every reused vertex.
    copy = BRepBuilderAPI_Copy(body.wrapped, True, False)

    def copied_edge(edge):
        return cad.Edge(TopoDS.Edge_s(copy.ModifiedShape(edge.wrapped)))

    def ray(tip, rail, curve):
        vertex, = set(rail.vertices()).intersection(curve.vertices())
        return _line(tip, cad.Vertex(TopoDS.Vertex_s(copy.ModifiedShape(vertex.wrapped))))

    chosen = set(plan.targets)
    corner = plan.joint in chosen
    point = cad.Vertex(*plan.point)
    extensions = defaultdict(list)
    caps = []
    for arm in plan.arms:
        strip = arm.face in chosen
        if not (corner or strip):
            continue
        # A common sharp edge joins two supports. Where the requested
        # removal stops, close only the gap between the old curve and the
        # intersection of those supports in its own transverse plane.
        stop = cad.Vertex(*arm.stop) if corner != strip else None
        finish = cad.Vertex(*arm.finish) if strip else stop
        sharp = _line(point if corner else stop, finish)
        ends = []
        for side, rail in arm.rails:
            extensions[side].append(sharp)
            if strip:
                edge = ray(finish, rail, arm.rim)
                extensions[side].append(edge)
                extensions[arm.end].append(edge)
            if stop is not None:
                edge = ray(stop, rail, arm.section)
                extensions[side].append(edge)
                ends.append(edge)
        if stop is not None:
            caps.append(_plane([copied_edge(arm.section), *ends],
                               axis=arm.axis if corner == (arm.sign > 0) else -arm.axis))

    removed = {e for f in chosen for e in f.edges()}
    builder = BRep_Builder()
    shell = TopoDS_Shell()
    builder.MakeShell(shell)
    for old in body.faces():
        if old in chosen:
            continue
        # ModifiedShape returns the forward carrier without the solid's use.
        use = copy.ModifiedShape(old.wrapped).Oriented(old.wrapped.Orientation())
        face = cad.Face(TopoDS.Face_s(use))
        if old in extensions:
            wire, = (w for w in old.wires() if removed.intersection(w.edges()))
            kept = [copied_edge(e) for e in wire.edges() if e not in removed]
            inner = None if wire.is_same(old.outer_wire()) else cad.Wire(TopoDS.Wire_s(copy.ModifiedShape(wire.wrapped)))
            face = _plane(kept + extensions[old], old=face, inner=inner)
        builder.Add(shell, face.wrapped)
    for cap in caps:
        builder.Add(shell, cap.wrapped)
    shell.Closed(True)
    solid = TopoDS_Solid()
    builder.MakeSolid(solid)
    builder.Add(solid, shell)
    result = cad.Solid(solid)
    if (not has_closed_edges(result) or not result.is_valid or not isfinite(result.volume)
            or not (result.volume - body.volume) * plan.arms[0].sign > 0
            or not BRepAlgoAPI_Check(solid, False, True).IsValid()):
        raise ValueError('Invalid or intersecting reconstructed corner.')
    return result


def spline_targets(body: cad.Solid, selected: tuple[cad.Face, ...]) -> tuple[cad.Face, ...]:
    """Include just the sections inseparable from the selected patches."""
    try:
        plan = _plan(body, selected)
        return plan.targets if plan else ()
    except _ERRORS:
        return ()


def try_remove_spline(body: cad.Solid, selected: tuple[cad.Face, ...]) -> cad.Solid | None:
    """Reconstruct only the exact reviewed set, with no implicit expansion."""
    try:
        plan = _plan(body, selected)
        if plan is not None and len(plan.targets) == len(selected):
            return _rebuild(body, plan)
    except _ERRORS:
        pass
    return None


def verify_spline_removal(before: cad.Solid, selected: tuple[cad.Face, ...], after: cad.Solid) -> bool:
    """Re-derive every oriented trim and compare the complete native patches."""
    if not isinstance(after, cad.Solid):
        return False
    try:
        expected = try_remove_spline(before, selected)
        return (expected is not None and after.is_valid and has_closed_edges(after)
                and len(after.shells()) == 1 and isclose(after.volume, expected.volume, rel_tol=1.e-10)
                and Counter(encode(f.wrapped) for f in after.faces())
                == Counter(encode(f.wrapped) for f in expected.faces()))
    except _ERRORS:
        return False
