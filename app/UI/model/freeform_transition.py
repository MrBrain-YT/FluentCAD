"""Recover a sharp edge under an open or periodic free-form transition.

The blend's shape, radius law and parameterization are immaterial. Follow the
two rails back to the surviving edges of the end faces. Continue those edges
until *both* sides give the same corner, then trim the intersection of the
original supports to those corners. A periodic wall supplies a seam instead
of two end faces. A transverse cut can interrupt a rail or open directly
on the strip. Continue its walls to the surviving plane of the opening.
No fitting, meshing, sewing or global face merging.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from math import isclose, isfinite, tau

import build123d as cad
from build123d import GeomType
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Check
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_MakeEdge
from OCP.BRepTools import BRepTools_ReShape
from OCP.Geom import Geom_BezierCurve, Geom_BSplineCurve, Geom_Circle, Geom_Ellipse, Geom_TrimmedCurve
from OCP.Geom2d import Geom2d_Line
from OCP.GeomAbs import GeomAbs_BezierCurve, GeomAbs_BSplineCurve
from OCP.GeomAPI import GeomAPI_IntCS, GeomAPI_IntSS, GeomAPI_ProjectPointOnCurve
from OCP.gp import gp_Ax2, gp_Dir, gp_Dir2d, gp_Pnt, gp_Pnt2d
from OCP.ShapeFix import ShapeFix_Edge
from OCP.Standard import (Standard_ConstructionError, Standard_DomainError, Standard_Failure,
                          Standard_NoSuchObject, Standard_OutOfRange, Standard_TypeMismatch)
from OCP.StdFail import StdFail_NotDone
from OCP.TopAbs import TopAbs_FORWARD, TopAbs_REVERSED
from OCP.TopExp import TopExp
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Wire

from UI.model.advanced_seam_domains import advanced_same_domain
from UI.model.heal_face_partitions import _area_covered
from UI.model.heal_worker import encode
from UI.model.offset_face_chain import TangentFaceGraph, _tangent
from UI.model.repair_review import remember_repair
from UI.model.solid_topology import has_closed_edges


_TOL = 1.e-7
_ERRORS = (ValueError, RuntimeError, Standard_Failure, Standard_ConstructionError, Standard_DomainError,
           Standard_NoSuchObject, Standard_OutOfRange, Standard_TypeMismatch, StdFail_NotDone)
_SPLINES = (GeomType.BEZIER, GeomType.BSPLINE)


@dataclass(frozen=True)
class _Extension:
    edge: cad.Edge
    start: cad.Vertex
    parameter: float
    point: cad.Vector


@dataclass(frozen=True)
class _Bore:
    wall: cad.Face
    support: cad.Face
    seam: _Extension
    mouth: tuple[cad.Edge, ...]
    height: float
    reverse: bool


@dataclass(frozen=True)
class _Span:
    wall: cad.Face
    section: cad.Edge
    start: cad.Vertex
    stop: _Extension


@dataclass(frozen=True)
class _Strip:
    targets: tuple[cad.Face, ...]
    supports: tuple[cad.Face, ...]
    rails: tuple[tuple[cad.Edge, ...], ...]
    ends: tuple[cad.Face, ...]
    sections: tuple[cad.Edge, ...]
    corners: tuple[tuple[_Extension, ...], ...]
    bores: tuple[_Bore, ...] = ()
    groove: tuple[_Span, ...] = ()


def _surface(face):
    return BRep_Tool.Surface_s(face.wrapped)


def _curve(edge):
    return BRep_Tool.Curve_s(edge.wrapped, 0., 0.)


def _forward(edge):
    return TopoDS.Edge_s(edge.wrapped.Oriented(TopAbs_FORWARD))


def _first(edge, vertex):
    return TopExp.FirstVertex_s(edge.wrapped).IsSame(vertex.wrapped)


def _freeform(face):
    if face.geom_type in _SPLINES:
        return True
    if face.geom_type in (GeomType.EXTRUSION, GeomType.REVOLUTION):
        basis = BRepAdaptor_Surface(face.wrapped).BasisCurve()
        return basis.GetType() in (GeomAbs_BSplineCurve, GeomAbs_BezierCurve)
    return False


def _patches(graph, seed):
    """Cross splits on the strip, never the tangent chain of the whole part."""
    adjacent, faces = graph._edges_of_body(0), graph.faces
    group, pending = {seed}, [seed]
    while pending:
        i = pending.pop()
        for j, _, edge in adjacent[i]:
            if j in group or not _freeform(faces[j]):
                continue
            same = (faces[i].geom_type in _SPLINES
                    and advanced_same_domain(faces[i], faces[j], edge, _TOL))
            if not same:
                # STEP may put adjacent pieces on different spline bases.
                # Both must run between the very same two tangent supports.
                common = [{k for k, _, e in adjacent[n] if k not in (i, j)
                           and _tangent(e, faces[n], faces[k])} for n in (i, j)]
                if len(common[0] & common[1]) != 2 or not _tangent(edge, faces[i], faces[j]):
                    continue
            group.add(j)
            pending.append(j)
    return tuple(sorted(group))


def _extension(edge, start, other):
    """First intersection beyond this trim in the direction of the missing corner."""
    curve = _curve(edge)
    if curve is None or BRep_Tool.Degenerated_s(edge.wrapped):
        raise ValueError('Missing end curve.')
    hits = GeomAPI_IntCS(curve, _surface(other))
    if not hits.IsDone():
        raise ValueError('No support intersection.')
    low, high = BRep_Tool.Range_s(edge.wrapped)
    at, sign = (low, -1) if _first(edge, start) else (high, 1)
    choices = []
    for i in range(1, hits.NbPoints() + 1):
        t = hits.Parameters(i)[2]
        if curve.IsPeriodic():
            t = at + sign * ((sign * (t - at)) % curve.Period())
        if sign * (t - at) > 0:
            choices.append((sign * (t - at), t))
    _, t = min(choices)
    point = cad.Vector(curve.Value(t).Coord())
    if (point - start.center()).length <= _TOL:
        raise ValueError('Collapsed extension.')
    return _Extension(edge, start, t, point)


def _open_corner(sides, rails, terminal, boundary):
    tips = []
    vertices = {v for e in boundary for v in e.vertices()}
    contour = set(terminal.edges())
    for side, rail, opposite in zip(sides, rails, reversed(sides), strict=True):
        vertex, = vertices.intersection(v for e in rail for v in e.vertices())
        edge, = [e for e in side.edges() if e in contour and vertex in e.vertices()]
        tips.append(_extension(edge, vertex, opposite))
    a, b = tips
    if ((a.point - b.point).length > _TOL or
            max((t.point - t.start.center()).length for t in tips) > 4 * sum(e.length for e in boundary)):
        raise ValueError('The end edges do not meet at one local corner.')
    return tuple(tips)


def _cylinder_pcurve(edge, wall):
    pc = BRep_Tool.CurveOnSurface_s(edge.wrapped, wall.wrapped, 0., 0.)
    if pc is None:
        raise ValueError('Missing cylindrical trim.')
    return pc


def _cut_cylinder(wall, section):
    cylinder = BRepAdaptor_Surface(wall.wrapped).Cylinder()
    p = section.position_at(.5)
    if (p - cad.Vector(cylinder.Location().Coord())).dot(wall.normal_at(p)) >= 0:
        raise ValueError('A boss is not a bore.')
    return cylinder


def _bore(wall, sections, supports):
    """Prove that the cut has a complete cylindrical mouth on just one side."""
    cylinder = _cut_cylinder(wall, sections[0])
    axis = cad.Vector(cylinder.Axis().Direction().Coord())
    planes = [f for f in supports if f.geom_type == GeomType.PLANE]
    axial = [f for f in planes if axis.cross(f.normal_at()).length < 1.e-10]
    if axial:
        side, = axial
    else:
        # Distinguish the interrupted lip from an exit on the other support.
        # An oblique drill requires a surviving ellipse touching this strip.
        tips = {v for e in sections for v in e.vertices()}
        lips = {e for e in wall.edges() if e.geom_type == GeomType.ELLIPSE and tips.intersection(e.vertices())}
        side, = [f for f in planes if abs(axis.dot(f.normal_at())) > 1.e-5 and lips.intersection(f.edges())]

    # Use the orientations on the wall. The two arcs meeting a seam can
    # belong to the plane, to the strip, or one to each.
    edges = wall.edges()
    seam, = [e for e in edges if BRep_Tool.IsClosed_s(e.wrapped, wall.wrapped)]
    arcs = set(edges).intersection(side.edges())
    mouth = tuple(e for e in edges if e in sections) + tuple(e for e in edges if e in arcs)
    vertices = {v for e in mouth for v in e.vertices()}
    start, = vertices.intersection(seam.vertices())
    if seam.geom_type != GeomType.LINE or any(
            vertices.intersection(e.vertices()) for e in edges if e != seam and e not in mouth):
        raise ValueError('Other trims reach the mouth of the bore.')
    if any(start in arc.vertices() for arc in arcs):
        # The seam already reaches the plane. Rebuild its near vertex so
        # making a new circle cannot change tolerances on the source solid.
        t = BRep_Tool.Range_s(seam.wrapped)[0 if _first(seam, start) else 1]
        tip = _Extension(seam, start, t, cad.Vector(_curve(seam).Value(t).Coord()))
    else:
        tip = _extension(seam, start, side)
    height = (tip.point - cad.Vector(cylinder.Location().Coord())).dot(axis)
    turn = 0.
    for edge in mouth:
        pc = _cylinder_pcurve(edge, wall)
        lo, hi = BRep_Tool.Range_s(edge.wrapped)
        delta = pc.Value(hi).X() - pc.Value(lo).X()
        turn += delta if edge.wrapped.Orientation() == TopAbs_FORWARD else -delta
    if not isclose(abs(turn), tau, abs_tol=_TOL):
        raise ValueError('The bore does not span a full turn.')
    return _Bore(wall, side, tip, mouth, height, turn < 0)


def _profile_rail(faces, entries, neighbor):
    # Interpolating a free profile through points need not give exact G1
    # joins. Require each side of the profile to follow its own plane more
    # closely than a 45-degree bevel, along the complete run of rail edges.
    for i, edge in entries:
        for t in (.05, .25, .5, .75, .95):
            point = edge.position_at(t)
            if faces[i].normal_at(point).dot(faces[neighbor].normal_at()) <= 2 ** -.5:
                return False
    return True


def _corner_sign(sides, tips):
    # The two extensions must both approach an external corner or both
    # approach an internal one. Reject a fold or almost parallel supports.
    normals = [side.normal_at(tip.start.center()) for side, tip in zip(sides, tips, strict=True)]
    directions = [(tip.point - tip.start.center()).normalized() for tip in tips]
    a, b = [axis.dot(normal) for axis, normal in zip(directions, reversed(normals), strict=True)]
    if a * b <= 0 or min(abs(a), abs(b)) < .01:
        raise ValueError('Inconsistent extension directions.')
    return 1 if a > 0 else -1


def _groove(faces, group, border, sides):
    """Follow a transverse slot that also cuts the future sharp edge.

    One rail is continuous. The other may be on several distinct pieces
    of the same plane. In between, every corner of the slot must supply
    a straight edge that can be continued normally to the first plane.
    """
    if any(faces[i].geom_type != GeomType.PLANE for i in sides):
        raise ValueError('Expected planar groove supports.')
    planes = {i: BRepAdaptor_Surface(faces[i].wrapped).Plane() for i in sides}

    def coplanar(indices):
        a, *others = indices
        return all((faces[a].normal_at() - faces[b].normal_at()).length < 1.e-10
                   and planes[a].Distance(planes[b].Location()) <= _TOL for b in others)

    primary, = [i for i in sides if len(border[i]) == 1 and coplanar([j for j in sides if i != j])]
    side, rail = faces[primary], border[primary][0][1]
    start, finish = rail.vertices()
    incident = defaultdict(list)
    remaining = {}
    for j, entries in border.items():
        if j != primary:
            for _, edge in entries:
                remaining[edge] = j
                for vertex in edge.vertices():
                    incident[vertex].append(edge)
    path = []
    vertex = start
    while vertex != finish:
        edge, = [e for e in incident[vertex] if e in remaining]
        path.append((remaining.pop(edge), edge, vertex))
        vertex, = [v for v in edge.vertices() if v != vertex]
    if (remaining or len(path) < 5 or path[0][0] in sides or path[-1][0] in sides
            or path[1][0] not in sides or path[-2][0] not in sides):
        raise ValueError('Ambiguous interrupted rail.')

    corners = []
    for (end, section, _), (wall, edge, _) in ((path[0], path[1]), (path[-1], path[-2])):
        pair = side, faces[wall]
        corner = _open_corner(pair, ((rail,), (edge,)), faces[end], (section,))
        if _corner_sign(pair, corner) < 0:
            raise ValueError('Expected an external groove.')
        corners.append(corner)
    profile = path[1:-1]
    spans = []
    for (i, section, origin), (j, _, vertex) in zip(profile, profile[1:]):
        common = set(faces[i].edges()).intersection(faces[j].edges())
        edge, = [e for e in common if vertex in e.vertices()]
        if (edge.geom_type != GeomType.LINE or
                edge.tangent_at(.5).cross(side.normal_at()).length > 1.e-10):
            raise ValueError('The slot walls do not lead to the same plane.')
        spans.append(_Span(faces[i], section, origin, _extension(edge, vertex, side)))
    last, section, origin = profile[-1]
    spans.append(_Span(faces[last], section, origin, corners[-1][1]))
    for span in spans:
        if span.wall.geom_type == GeomType.CYLINDER:
            cylinder = _cut_cylinder(span.wall, span.section)
            if not cylinder.Axis().Direction().IsParallel(planes[primary].Axis().Direction(), 1.e-10):
                raise ValueError('Oblique cylindrical groove.')
        elif span.wall.geom_type != GeomType.PLANE:
            raise ValueError('Expected a polygonal or round groove.')
    ends = faces[path[0][0]], faces[path[-1][0]]
    sections = path[0][1], path[-1][1]
    rails = (rail,), tuple(e for j, e, _ in profile if j in sides)
    return _Strip(tuple(faces[i] for i in group), (side, spans[0].wall), rails, ends,
                  sections, tuple(corners), groove=tuple(spans))


def _strip(graph, group):
    faces, adjacent = graph.faces, graph._edges_of_body(0)
    border = defaultdict(list)
    for i in group:
        for j, _, edge in adjacent[i]:
            if j not in group:
                border[j].append((i, edge))
    sides = [j for j in sorted(border) if all(_tangent(e, faces[i], faces[j]) for i, e in border[j])]
    if len(sides) < 2 and len(border) == 4 and all(faces[j].geom_type == GeomType.PLANE for j in border):
        sides = [j for j in sorted(border) if _profile_rail(faces, border[j], j)]
    if len(sides) > 2 and len(border) > 4:
        return _groove(faces, group, border, sides)
    if len(sides) != 2:
        raise ValueError('Ambiguous transition rails.')
    supports = tuple(faces[j] for j in sides)
    rails = tuple(tuple(e for _, e in border[j]) for j in sides)
    ends = {faces[j]: tuple(e for _, e in entries) for j, entries in border.items() if j not in sides}
    bores = []
    if ends:
        # A true end connects both rails. A full-turn opening can touch
        # one rail or neither, including on an otherwise periodic strip.
        rail_vertices = [{v for e in rail for v in e.vertices()} for rail in rails]
        for wall, sections in tuple(ends.items()):
            vertices = {v for e in sections for v in e.vertices()}
            if not all(vertices & rail for rail in rail_vertices):
                if wall.geom_type != GeomType.CYLINDER or not any(
                        BRep_Tool.IsClosed_s(e.wrapped, wall.wrapped) for e in wall.edges()):
                    return _groove(faces, group, border, sides)
                bores.append(_bore(wall, sections, supports))
                del ends[wall]
        if len(ends) not in (0, 2):
            raise ValueError('Expected a periodic strip or two transverse end sections.')
    if ends:
        corners = tuple(_open_corner(supports, rails, terminal, edges) for terminal, edges in ends.items())
        signs = {_corner_sign(supports, tips) for tips in corners}
        if len(signs) != 1:
            raise ValueError('The strip changes sides between its ends.')
        if bores and -1 in signs:
            raise ValueError('Expected an external drilled strip.')
    else:
        # A turned wall has two uses of a single seam. Its new end vertex
        # anchors the closed edge on both the wall and the annular support.
        tips = []
        for side, rail, opposite, other_rail in zip(supports, rails, reversed(supports), reversed(rails), strict=True):
            vertices = {v for e in rail for v in e.vertices()}
            for edge in side.edges():
                if BRep_Tool.IsClosed_s(edge.wrapped, side.wrapped) and vertices.intersection(edge.vertices()):
                    vertex, = vertices.intersection(edge.vertices())
                    tip = _extension(edge, vertex, opposite)
                    if (tip.point - vertex.center()).length > 4 * min(e.distance_to(vertex) for e in other_rail):
                        raise ValueError('The seam meets the other support outside the local rim.')
                    tips.append(tip)
        if not tips or any((tip.point - tips[0].point).length > _TOL for tip in tips):
            raise ValueError('No common seam.')
        corners = (tuple(tips),)
    return _Strip(tuple(faces[i] for i in group), supports, rails, tuple(ends),
                  tuple(e for edges in ends.values() for e in edges), corners, tuple(bores))


def _plan(body, selected):
    if (not isinstance(body, cad.Solid) or not selected
            or any(not isinstance(f, cad.Face) or not _freeform(f) for f in selected)
            or len(set(selected)) != len(selected) or len(body.shells()) != 1):
        return None
    graph = TangentFaceGraph(body)
    picks = {graph.faces.index(f) for f in selected}
    group = _patches(graph, min(picks))
    if not picks.issubset(group):
        return None
    return _strip(graph, group)


def _extend(rewrite, tip, vertex):
    # Keep the original curve and *both* pcurves on a periodic seam.
    # Change only its finite range and the vertex at the removed rail.
    old = _forward(tip.edge)
    edge = TopoDS.Edge_s(old.EmptyCopied())
    a, b = TopExp.FirstVertex_s(old), TopExp.LastVertex_s(old)
    lo, hi = BRep_Tool.Range_s(old)
    if _first(tip.edge, tip.start):
        a, lo = vertex.wrapped, tip.parameter
    else:
        b, hi = vertex.wrapped, tip.parameter
    builder = BRep_Builder()
    builder.Add(edge, a.Oriented(TopAbs_FORWARD))
    builder.Add(edge, b.Oriented(TopAbs_REVERSED))
    builder.Range(edge, lo, hi)
    rewrite.Replace(old, edge)


def _rim(wall, height, start, finish, low, high):
    curve = _surface(wall).VIso(height)
    if isinstance(curve, Geom_TrimmedCurve):
        curve = curve.BasisCurve()
    maker = BRepBuilderAPI_MakeEdge(curve, start.wrapped, finish.wrapped, low, high)
    if not maker.IsDone():
        raise ValueError('Cannot close the cylindrical cut.')
    rim = maker.Edge()
    if BRep_Tool.Tolerance_s(rim) > 10 * _TOL:
        raise ValueError('Inconsistent cylindrical rim.')
    pc = Geom2d_Line(gp_Pnt2d(0., height), gp_Dir2d(1., 0.))
    BRep_Builder().UpdateEdge(rim, pc, wall.wrapped, _TOL)
    return rim


def _mouth_rim(bore, vertex):
    cylinder = BRepAdaptor_Surface(bore.wall.wrapped).Cylinder()
    axis = cad.Vector(cylinder.Axis().Direction().Coord())
    normal = bore.support.normal_at()
    if axis.cross(normal).length < 1.e-10:
        return _rim(bore.wall, bore.height, vertex, vertex, 0., tau)
    # The major direction is the drill axis projected into the support.
    # Orient the ellipse in the same angular sense as the cylinder, starting
    # at its actual seam so the wall needs no extra edge or vertex.
    if axis.dot(normal) < 0:
        normal = -normal
    cosine = axis.dot(normal)
    origin = cad.Vector(cylinder.Location().Coord())
    center = origin + axis * ((vertex.center() - origin).dot(normal) / cosine)
    major = axis - normal * cosine
    ellipse = Geom_Ellipse(gp_Ax2(gp_Pnt(*center), gp_Dir(*normal), gp_Dir(*major)),
                           cylinder.Radius() / cosine, cylinder.Radius())
    hit = GeomAPI_ProjectPointOnCurve(gp_Pnt(*vertex.center()), ellipse)
    if not hit.NbPoints() or hit.LowerDistance() > _TOL:
        raise ValueError('The drill seam misses the elliptical rim.')
    start = hit.LowerDistanceParameter()
    maker = BRepBuilderAPI_MakeEdge(ellipse, vertex.wrapped, vertex.wrapped, start, start + tau)
    if not maker.IsDone():
        raise ValueError('Cannot close the inclined bore.')
    rim = maker.Edge()
    fix = ShapeFix_Edge()
    fix.FixAddPCurve(rim, bore.wall.wrapped, False, _TOL)
    fix.FixSameParameter(rim, _TOL)
    if BRep_Tool.Tolerance_s(rim) > 10 * _TOL:
        raise ValueError('Inconsistent elliptical rim.')
    return rim


def _restore_bores(rewrite, bores):
    openings = defaultdict(list)
    builder = BRep_Builder()
    for bore in bores:
        vertex = cad.Vertex(*bore.seam.point)
        _extend(rewrite, bore.seam, vertex)
        rim = _mouth_rim(bore, vertex)
        if bore.reverse:
            rim.Reverse()
        rewrite.Replace(bore.mouth[0].wrapped, rim)
        for edge in bore.mouth[1:]:
            rewrite.Remove(edge.wrapped)
        openings[bore.support].append(rim.Reversed())

    for side, rims in openings.items():
        # Removing the partial arcs frees the outer wire to follow the new
        # sharp edge. Each bore now uses a separate inner wire on this face.
        changed = cad.Face(TopoDS.Face_s(rewrite.Apply(side.wrapped)))
        face = TopoDS.Face_s(side.wrapped.EmptyCopied())
        for wire in changed.wires():
            builder.Add(face, wire.wrapped)
        for rim in rims:
            wire = TopoDS_Wire()
            builder.MakeWire(wire)
            builder.Add(wire, rim)
            wire.Closed(True)
            builder.Add(face, wire)
        rewrite.Replace(side.wrapped, face)


def _generator(rewrite, wall, tip):
    # STEP can encode a straight generator with a bounded 2D B-spline.
    # Its old parameter interval is too short for the restored edge.
    surface = BRepAdaptor_Surface(wall.wrapped).Cylinder()
    axis = cad.Vector(surface.Axis().Direction().Coord())
    origin = cad.Vector(surface.Location().Coord())
    line = _curve(tip.edge)
    t = sum(BRep_Tool.Range_s(tip.edge.wrapped)) / 2
    direction = cad.Vector(line.DN(t, 1).Coord())
    if direction.cross(axis).length > 1.e-10:
        raise ValueError('Expected an axial generator.')
    u = _cylinder_pcurve(tip.edge, wall).Value(t).X()
    offset = (cad.Vector(line.Value(t).Coord()) - origin - direction * t).dot(axis)
    pc = Geom2d_Line(gp_Pnt2d(u, offset), gp_Dir2d(0., direction.dot(axis)))
    edge = TopoDS.Edge_s(rewrite.Apply(tip.edge.wrapped))
    if edge.IsSame(tip.edge.wrapped):
        raise ValueError('Missing generator extension.')
    BRep_Builder().UpdateEdge(edge, pc, wall.wrapped, _TOL)
    return pc.Value(tip.parameter)


def _restore_groove(rewrite, plan, vertices):
    # Replace the continuous rail by the same ordered edges that now
    # bound the individual walls. Interior corners remain separate vertices.
    builder, wire = BRep_Builder(), TopoDS_Wire()
    builder.MakeWire(wire)
    start = vertices[0]
    previous = plan.corners[0][1]
    for span in plan.groove:
        if span is plan.groove[-1]:
            finish = vertices[-1]
        else:
            finish = cad.Vertex(*span.stop.point)
            _extend(rewrite, span.stop, finish)
        if span.wall.geom_type == GeomType.PLANE:
            edge = BRepBuilderAPI_MakeEdge(start.wrapped, finish.wrapped).Edge()
        else:
            # Use both native angular parameters, including arcs over 180°.
            a, b = (_generator(rewrite, span.wall, tip) for tip in (previous, span.stop))
            if abs(a.Y() - b.Y()) > _TOL:
                raise ValueError('The generators reach different sections.')
            if a.X() < b.X():
                edge = _rim(span.wall, a.Y(), start, finish, a.X(), b.X())
            else:
                edge = _rim(span.wall, b.Y(), finish, start, b.X(), a.X()).Reversed()
        rewrite.Replace(_forward(span.section), edge if _first(span.section, span.start) else edge.Reversed())
        builder.Add(wire, edge)
        start, previous = finish, span.stop
    rail = plan.rails[0][0]
    rewrite.Replace(_forward(rail), wire if _first(rail, plan.corners[0][0].start) else wire.Reversed())


def _parameter(curve, point):
    p = point.to_pnt()
    project = GeomAPI_ProjectPointOnCurve(p, curve)
    if project.NbPoints() and project.LowerDistance() <= _TOL:
        return project.LowerDistanceParameter()
    for t in (curve.FirstParameter(), curve.LastParameter()):
        if abs(t) < 1.e50 and curve.Value(t).Distance(p) <= _TOL:
            return t
    raise ValueError('Sharp edge misses an end vertex.')


def _isolines(plan, wall):
    tips = [t for t in plan.corners[0] if t.edge in wall.edges()]
    if len(tips) != 1:
        return ()
    tip, = tips
    pcurve = BRep_Tool.CurveOnSurface_s(tip.edge.wrapped, wall.wrapped, 0., 0.)
    if pcurve is None:
        return ()
    uv = pcurve.Value(tip.parameter)
    surface = _surface(wall)
    return surface.VIso(uv.Y()), surface.UIso(uv.X())


def _shared_iso(plan):
    # Two lofted walls can retain exactly the same spline along their
    # untrimmed boundaries, even after transfer through STEP.
    if all(side.geom_type == GeomType.BSPLINE for side in plan.supports):
        left, right = (_isolines(plan, wall) for wall in plan.supports)
        for a in left:
            for b in right:
                if (isinstance(a, Geom_BSplineCurve) and isinstance(b, Geom_BSplineCurve)
                        and (a.IsEqual(b, _TOL) or a.IsEqual(b.Reversed(), _TOL))):
                    return a
    # Intersecting an extruded spline with its end plane numerically can
    # yield a high-degree approximation even when the exact curve is an
    # isoparametric section. Prove planarity on the complete control net.
    for wall, cap in zip(plan.supports, reversed(plan.supports), strict=True):
        if cap.geom_type != GeomType.PLANE or wall.geom_type == GeomType.PLANE:
            continue
        plane = BRepAdaptor_Surface(cap.wrapped).Plane()
        for curve in _isolines(plan, wall):
            if isinstance(curve, (Geom_BezierCurve, Geom_BSplineCurve)):
                if all(plane.Distance(curve.Pole(i)) <= _TOL for i in range(1, curve.NbPoles() + 1)):
                    return curve
            elif isinstance(curve, (Geom_Circle, Geom_Ellipse)):
                if (plane.Distance(curve.Location()) <= _TOL
                        and plane.Axis().Direction().IsParallel(curve.Axis().Direction(), 1.e-10)):
                    return curve
    return None


def _intersections(plan):
    iso = _shared_iso(plan)
    if iso is not None:
        yield iso
        return
    a, b = plan.supports
    section = GeomAPI_IntSS(_surface(a), _surface(b), _TOL)
    if not section.IsDone():
        raise ValueError('Cannot intersect the two supports.')
    for i in range(1, section.NbLines() + 1):
        curve = section.Line(i)
        yield curve.BasisCurve() if isinstance(curve, Geom_TrimmedCurve) else curve


def _sharp_curve(plan):
    curves = []
    for curve in _intersections(plan):
        try:
            parameters = [_parameter(curve, tips[0].point) for tips in plan.corners]
        except ValueError:
            continue
        curves.append((curve, parameters))
    (curve, params), = curves
    if not plan.ends:
        if curve.IsPeriodic():
            params.append(params[0] + curve.Period())
        elif curve.IsClosed() and curve.Value(curve.FirstParameter()).Distance(
                plan.corners[0][0].point.to_pnt()) <= _TOL:
            params = [curve.FirstParameter(), curve.LastParameter()]
        else:
            raise ValueError('Expected a closed intersection.')
    elif curve.IsPeriodic():
        # The retained contour can cover more than half of a circle.
        # Choose the arc followed by the rail leaving the first corner.
        start = plan.corners[0][0].start
        first, = [e for e in plan.rails[0] if start in e.vertices()]
        point = first.position_at(.5)
        projected = GeomAPI_ProjectPointOnCurve(point.to_pnt(), curve)
        if not projected.NbPoints():
            raise ValueError('Cannot identify the trimmed branch.')
        t = projected.LowerDistanceParameter()
        period = curve.Period()
        arc = (params[1] - params[0]) % period
        params[1] = params[0] + (arc if (t - params[0]) % period < arc else arc - period)
    return curve, params


def _sharp_edge(plan, vertices):
    curve, parameters = _sharp_curve(plan)
    a, b = vertices[0], vertices[-1]
    if parameters[0] > parameters[1]:
        a, b = b, a
        parameters.reverse()
    maker = BRepBuilderAPI_MakeEdge(curve, a.wrapped, b.wrapped, *parameters)
    if not maker.IsDone():
        raise ValueError('Cannot trim the support intersection.')
    edge = maker.Edge()
    fix = ShapeFix_Edge()
    for side in plan.supports:
        if side.geom_type != GeomType.PLANE:
            fix.FixAddPCurve(edge, side.wrapped, False, _TOL)
    fix.FixSameParameter(edge, _TOL)
    if BRep_Tool.Tolerance_s(edge) > 10 * _TOL:
        raise ValueError('Inconsistent support curves.')
    return cad.Edge(edge)


def _closed_reversed(first, sharp):
    # STEP may break the rail into several edges. Compare derivatives at
    # corresponding points rather than assuming a common start parameter.
    rail = _curve(first)
    t = sum(BRep_Tool.Range_s(first.wrapped)) / 2
    curve = _curve(sharp)
    projected = GeomAPI_ProjectPointOnCurve(rail.Value(t), curve)
    if not projected.NbPoints():
        raise ValueError('No matching point on the sharp rim.')
    return rail.DN(t, 1).Dot(curve.DN(projected.LowerDistanceParameter(), 1)) < 0


def _restore_rails(rewrite, plan, vertices):
    sharp = _sharp_edge(plan, vertices)
    for i, rail in enumerate(plan.rails):
        if plan.ends:
            start = plan.corners[0][i].start
            first, = [e for e in rail if start in e.vertices()]
            reverse = _first(first, start) != _first(sharp, vertices[0])
        else:
            first = rail[0]
            reverse = _closed_reversed(first, sharp)
        rewrite.Replace(_forward(first), sharp.wrapped.Reversed() if reverse else sharp.wrapped)
        for edge in rail:
            if edge != first:
                rewrite.Remove(edge.wrapped)
    if plan.bores:
        _restore_bores(rewrite, plan.bores)


def _covered(small, large):
    # Both trims come from the same carrier. Filling identical inner loops
    # in both planar witnesses preserves inclusion and avoids intersecting
    # every unrelated hole with its own copy. Keep the actual solid intact
    # for the validity and self-intersection checks.
    if (small.geom_type == GeomType.PLANE and small.wrapped.NbChildren() > 1
            and large.wrapped.NbChildren() > 1):
        holes = {(w, w.wrapped.Orientation()) for w in small.inner_wires()}
        fill = BRepTools_ReShape()
        for wire in large.inner_wires():
            if (wire, wire.wrapped.Orientation()) in holes:
                fill.Remove(wire.wrapped)
        small, large = (cad.Face(TopoDS.Face_s(fill.Apply(f.wrapped))) for f in (small, large))
    return _area_covered(small, large, _TOL, advanced=True)


def _rebuild(body, plan):
    # Substitution is copy-on-write. The only native mutations are on fresh
    # vertices, the new sharp edge and EmptyCopied() edge representations.
    # Copying the whole stock here would duplicate pcurves even on untouched
    # STEP faces. Keep those faces (and their exact edge uses) by identity.
    rewrite = BRepTools_ReShape()
    for removed in (*plan.targets, *plan.sections):
        rewrite.Remove(removed.wrapped)
    vertices = []
    for tips in plan.corners:
        vertex = cad.Vertex(*tips[0].point)
        vertices.append(vertex)
        for tip in tips:
            _extend(rewrite, tip, vertex)
    if plan.groove:
        _restore_groove(rewrite, plan, vertices)
    else:
        _restore_rails(rewrite, plan, vertices)
    result = cad.Solid(TopoDS.Solid_s(rewrite.Apply(body.wrapped)))
    if (len(result.faces()) != len(body.faces()) - len(plan.targets)
            or not has_closed_edges(result) or not result.is_valid):
        raise ValueError('Invalid reconstructed solid.')
    volume = result.volume
    delta = volume - body.volume
    if (not isfinite(volume) or not isfinite(delta) or volume <= 1.e-8 or abs(delta) <= 1.e-8
            or (plan.bores and delta < 0.)
            or not BRepAlgoAPI_Check(BRepBuilderAPI_Copy(result.wrapped, True, False).Shape(),
                                     False, True).IsValid()):
        raise ValueError('Invalid or intersecting reconstructed solid.')
    walls = [feature.wall for feature in (*plan.bores, *plan.groove)]
    for side in dict.fromkeys((*plan.supports, *walls)):
        grown = cad.Face(TopoDS.Face_s(rewrite.Apply(side.wrapped)))
        if grown.area <= side.area or not _covered(side, grown):
            raise ValueError('Repair would trim an existing support.')
    if plan.ends:
        sign = _corner_sign(plan.supports, plan.corners[0])
        if sign * delta <= 0:
            raise ValueError('Unexpected direction of the volume change.')
        for end in plan.ends:
            changed = cad.Face(TopoDS.Face_s(rewrite.Apply(end.wrapped)))
            # At a blind recess the bottom grows while the opening in the
            # outer skin gets larger too, so that face loses area.
            small, large = sorted((end, changed), key=lambda face: face.area)
            if not _covered(small, large):
                raise ValueError('Unexpected change to the terminal surface.')
    return result


def transition_targets(body: cad.Solid, selected: tuple[cad.Face, ...]) -> tuple[cad.Face, ...]:
    """Return only the selected strip and its inseparable spline pieces."""
    try:
        plan = _plan(body, selected)
        return plan.targets if plan else ()
    except _ERRORS:
        return ()


def try_remove_transition(body: cad.Solid, selected: tuple[cad.Face, ...]) -> cad.Solid | None:
    """Reconstruct only the explicitly reviewed strip, preserving the stock."""
    try:
        if not isinstance(body, cad.Solid) or not selected or any(
                not isinstance(f, cad.Face) or not _freeform(f) for f in selected):
            return None
        body, = body.solids()
        # A world-space projection near U=0 can land one period away from
        # the native seam. Work in the body's frame and restore its pose.
        pose = body.wrapped.Location()
        stock = cad.Solid(TopoDS.Solid_s(body.wrapped.Located(TopLoc_Location())))
        picks = tuple(cad.Face(TopoDS.Face_s(f.wrapped.Moved(pose.Inverted()))) for f in selected)
        plan = _plan(stock, picks)
        if plan and len(plan.targets) == len(picks):
            result = _rebuild(stock, plan)
            restored = cad.Solid(TopoDS.Solid_s(result.wrapped.Moved(pose)))
            return remember_repair(body, selected, restored)
    except _ERRORS:
        pass
    return None


def verify_transition(before: cad.Solid, selected: tuple[cad.Face, ...], after: cad.Solid) -> bool:
    """Compare every oriented native patch, including unrelated face splits."""
    if not isinstance(after, cad.Solid):
        return False
    try:
        expected = try_remove_transition(before, selected)
        return (expected is not None and after.is_valid and has_closed_edges(after)
                and len(after.shells()) == 1 and isclose(after.volume, expected.volume, rel_tol=1.e-10)
                and Counter(encode(f.wrapped) for f in after.faces())
                == Counter(encode(f.wrapped) for f in expected.faces()))
    except _ERRORS:
        return False
