"""Bounded Delete Face repairs for full rounds and individual fillet spans.

An ordinary bevel or variable round has intersecting supports and can use
the native defeaturer. A full round has lost its centre face altogether.
At a tangent junction, extending the neighbouring blend is also unsafe.
Derive the missing band from the actual rails and limit the edit to it.
"""
from collections import defaultdict
from dataclasses import dataclass
from math import degrees, isclose, pi, tau

import build123d as cad
from build123d import GeomType
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.BRepLib import BRepLib
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.Standard import Standard_Failure
from OCP.TopoDS import TopoDS_Face

from UI.model.solid_topology import has_closed_edges
from UI.model.full_round_oblique import _patch
from UI.model.heal_face_partitions import _area_covered
from UI.model.heal_worker import encode
from UI.model.offset_face_chain import TangentFaceGraph, _tangent
from UI.model.partial_edge_round import _same_patch
from UI.model.prismatic_face_offset import _solid_boolean
from UI.model.split_face_review import native_face_area, same_seam_locus


@dataclass(frozen=True)
class _Repair:
    tool: cad.Solid
    volume: float
    additions: tuple[cad.Face, ...]
    changes: tuple[tuple[cad.Face, float], ...] = ()
    continuations: tuple[cad.Face, ...] = ()


def _close(a, b):
    return isclose(a, b, rel_tol=5.e-8, abs_tol=1.e-8)


def _full_strip(face, rails, ends):
    # Opposite tangent planes uniquely determine the diameter. Project the
    # corners onto both end planes along the cylinder axis, so an oblique
    # cut stays oblique even at the crest of the restored cap.
    surface = BRepAdaptor_Surface(face.wrapped)
    if (not _close(surface.LastUParameter() - surface.FirstUParameter(), pi)
            or any(other.geom_type != GeomType.PLANE or edge.geom_type not in
                   (GeomType.CIRCLE, GeomType.ELLIPSE) for other, edge in ends)):
        return None
    cylinder = surface.Cylinder()
    origin = cad.Vector(cylinder.Location().Coord())
    axis = cad.Vector(cylinder.Axis().Direction().Coord())
    x = rails[0][0].normal_at()
    u = (surface.FirstUParameter() + surface.LastUParameter()) / 2
    radial = cad.Vector(surface.Value(u, 0.).Coord()) - origin
    r = cylinder.Radius()
    if ((x + rails[1][0].normal_at()).length > 1.e-8 or abs(x.dot(radial)) > 1.e-7
            or face.normal_at().dot(radial.normalized()) < 1. - 1.e-8):
        return None
    # Each oblique end may consist of two half-ellipses.
    first, last = sorted({f for f, _ in ends}, key=lambda f: f.normal_at().dot(axis))
    if first.normal_at().dot(axis) >= -.125 or last.normal_at().dot(axis) <= .125:
        return None

    def station(end, point):
        normal = end.normal_at()
        return (end.center() - point).dot(normal) / axis.dot(normal)

    def section(depth):
        points = []
        for side, end in ((1, first), (-1, first), (-1, last), (1, last)):
            p = origin + x * (r * side) + radial * depth
            if station(last, p) - station(first, p) <= 1.e-6:
                raise ValueError('Crossing end planes.')
            points.append(p + axis * station(end, p))
        return points

    foot, crest = section(0.), section(1.)
    cap = _patch(crest)
    if cap.normal_at().dot(radial) < 0:
        cap = -cap
    walls = [_patch((foot[i - 1], foot[i], crest[i], crest[i - 1])) for i in range(4)]
    tool = cad.Solid(cad.Shell([cap, _patch(foot), *walls]))
    if not BRepLib.OrientClosedSolid_s(tool.wrapped) or not tool.is_valid:
        return None

    # Integrate the affine length across the rectangle and the semicircle
    # at their respective centroids, including the tilt of each end.
    def length(depth):
        point = origin + radial * depth
        return station(last, point) - station(first, point)

    volume = 2 * r**2 * length(.5)
    gain = volume - pi * r**2 / 2 * length(4 / (3 * pi))
    if not _close(tool.volume, volume) or gain <= 0:
        return None
    changes = [(rails[0][0], walls[0].area), (rails[1][0], walls[2].area)]
    changes.extend((end, (2 - pi / 2) * r**2 / abs(end.normal_at().dot(axis)))
                   for end in (first, last))
    return _Repair(tool, gain, (cap,), tuple(changes))


def _full_ring(face, neighbors):
    surface = BRepAdaptor_Surface(face.wrapped)
    if (not _close(surface.LastUParameter() - surface.FirstUParameter(), tau)
            or not _close(surface.LastVParameter() - surface.FirstVParameter(), pi)
            or any(other.geom_type != GeomType.CYLINDER or edge.geom_type != GeomType.CIRCLE
                   or not _tangent(edge, face, other) for other, edge in neighbors)):
        return None
    torus = surface.Torus()
    major, r = torus.MajorRadius(), torus.MinorRadius()
    center = cad.Vector(torus.Location().Coord())
    axis = cad.Vector(torus.Axis().Direction().Coord())
    top = face.position_at(.5, .5)
    normal = face.normal_at(top)
    if (major <= r or not _close((top - center).dot(normal), r)
            or axis.cross(normal).length > 1.e-8
            or any((edge.arc_center - center).length > 1.e-7 for _, edge in neighbors)):
        return None
    # The seams of the torus and the tube may lie on opposite meridians,
    # splitting each contact circle into two native edges.
    lengths = defaultdict(float)
    for wall, edge in neighbors:
        lengths[wall] += edge.length
    inner, outer = sorted(lengths, key=lambda wall: wall.radius)
    if (not _close(inner.radius, major - r) or not _close(outer.radius, major + r)
            or any(not _close(lengths[wall], tau * wall.radius) for wall in lengths)):
        return None

    def sleeve(wall):
        # A sleeve with a displaced seam can leave a stair-step seam on
        # the healed cylinder, even when both solids have the same volume.
        cylinder = BRepAdaptor_Surface(wall.wrapped).Cylinder()
        plane = cad.Plane(center, x_dir=cylinder.Position().XDirection().Coord(), z_dir=normal)
        return cad.Solid.make_cylinder(wall.radius, r, plane)

    tool, = sleeve(outer).cut(sleeve(inner)).solids()
    cap, = [f for f in tool.faces() if f.geom_type == GeomType.PLANE and f.normal_at().dot(normal) > .999999]
    gain = tau * major * r**2 * (2 - pi / 2)
    changes = tuple((wall, length * r) for wall, length in lengths.items())
    return _Repair(tool, gain, (cap,), changes)


def _quarter_profile(a, middle, b, center):
    corner = a + b - center
    return cad.Face(cad.Wire([cad.Edge.make_three_point_arc(a, middle, b),
                              cad.Edge.make_line(b, corner), cad.Edge.make_line(corner, a)]))


def _span(face, tool, continuations, end_planes=()):
    # Only the selected patch can be the contact. Its orientation determines
    # whether the exact same section is waste in a pocket or missing stock.
    contact, = [f for f in tool.faces().filter_by(face.geom_type) if _same_patch(face, f)]
    point = face.position_at(.5, .5)
    sign = 1 if face.normal_at(point).dot(contact.normal_at(point)) < 0 else -1
    additions, changes = [], []
    for patch in tool.faces():
        if patch == contact:
            continue
        oriented = patch if sign > 0 else -patch
        # A span may run out through the planar mouth of a pocket. The end
        # then trims that support instead of leaving a new closing face.
        end = next((f for f in end_planes if oriented.normal_at().dot(f.normal_at()) < -.999999
                    and _area_covered(patch, f, 1.e-7, advanced=True)), None)
        if end is None:
            additions.append(oriented)
        else:
            changes.append((end, -patch.area))
    return _Repair(tool, sign * tool.volume, tuple(additions), tuple(changes), continuations)


def _setback(face, kind):
    # FluentCAD's six-sided junction alternates three arm sections with
    # three Bezier trims on the stock. A general spline is not a stop.
    if face.geom_type != GeomType.BSPLINE:
        return False
    kinds = [e.geom_type for e in face.edges()]
    return len(kinds) == 6 and kinds.count(kind) == kinds.count(GeomType.BEZIER) == 3


def _bevel(face, neighbors):
    if len(neighbors) != 4 or any(e.geom_type != GeomType.LINE for _, e in neighbors):
        return None
    stops = [(f, e) for f, e in neighbors if _setback(f, GeomType.LINE)]
    if len(stops) != 1:
        return None
    stop, section = stops[0]
    tangent = section.tangent_at(.5)
    rails = [(f, e) for f, e in neighbors if f.geom_type == GeomType.PLANE
             and abs(tangent.dot(e.tangent_at(.5))) < 1.e-8]
    if len(rails) != 2 or abs(rails[0][0].normal_at().dot(rails[1][0].normal_at())) > 1.e-8:
        return None
    # Recover the intersection of the perpendicular support lines. The
    # actual offsets can differ, so bisecting the face would be incorrect.
    a, b = section.start_point(), section.end_point()
    _, rail = rails[0]
    if min((p - a).length for p in (rail.start_point(), rail.end_point())) > 1.e-7:
        a, b = b, a
    normal = rails[1][0].normal_at()
    corner = a + normal * (b - a).dot(normal)
    direction = max((rail.start_point() - a, rail.end_point() - a), key=lambda p: p.length)
    profile = _patch([a, b, corner])
    return _span(face, cad.Solid.extrude(profile, direction), (stop,))


def _straight(face, neighbors):
    if len(neighbors) != len(face.edges()) or len({f for f, _ in neighbors}) != 4:
        return None
    rails = [(f, e) for f, e in neighbors if e.geom_type == GeomType.LINE]
    ends = [(f, e) for f, e in neighbors if e.geom_type != GeomType.LINE]
    if (len(rails) != 2 or any(f.geom_type != GeomType.PLANE or not _tangent(e, face, f)
                               for f, e in rails)):
        return None
    if rails[0][0].normal_at().dot(rails[1][0].normal_at()) < -.999999:
        return _full_strip(face, rails, ends)
    planes = [f for f, _ in ends if f.geom_type == GeomType.PLANE]
    if len(ends) != 2 or len(planes) == 2:
        return None
    for other, edge in ends:
        if (edge.geom_type != GeomType.CIRCLE or not _close(edge.radius, face.radius)
                or not _close(edge.length / edge.radius, pi / 2)):
            return None
        if (other not in planes and not _setback(other, GeomType.CIRCLE)
                and (other.geom_type != GeomType.TORUS or not _tangent(edge, face, other))):
            return None
    first, last = (edge for _, edge in ends)
    profile = _quarter_profile(first.start_point(), first.position_at(.5), first.end_point(), first.arc_center)
    tool = cad.Solid.extrude(profile, last.arc_center - first.arc_center)
    return _span(face, tool, tuple(f for f, _ in ends if f not in planes), planes)


def _corner(face, neighbors):
    if len({f for f, _ in neighbors}) == 2:
        return _full_ring(face, neighbors)
    if (len(neighbors) != 4 or len(face.edges()) != 4 or len({f for f, _ in neighbors}) != 4
            or sum(f.geom_type == GeomType.PLANE for f, _ in neighbors) != 1
            or any(f.geom_type not in (GeomType.PLANE, GeomType.CYLINDER)
                   or e.geom_type != GeomType.CIRCLE or not _tangent(e, face, f) for f, e in neighbors)):
        return None
    surface = BRepAdaptor_Surface(face.wrapped)
    torus = surface.Torus()
    u = surface.FirstUParameter()
    sweep = surface.LastUParameter() - u
    a, b = surface.FirstVParameter(), surface.LastVParameter()
    if not _close(b - a, pi / 2) or not 0 < sweep < tau:
        return None
    ends = tuple(f for f, e in neighbors if f.geom_type == GeomType.CYLINDER
                 and _close(e.radius, torus.MinorRadius()) and _close(f.radius, torus.MinorRadius()))
    if len(ends) != 2:
        return None

    def point(v):
        return cad.Vector(surface.Value(u, v).Coord())

    profile = _quarter_profile(point(a), point((a + b) / 2), point(b), (point(0) + point(pi)) / 2)
    axis = cad.Axis(torus.Location().Coord(), torus.Axis().Direction().Coord())
    # Imported and Boolean-created tori may have a left-handed UV frame.
    angle = degrees(sweep) * (1 if torus.Position().Direct() else -1)
    return _span(face, cad.Solid.revolve(profile, angle, axis), ends)


def _plan(body, selected):
    methods = {GeomType.CYLINDER: _straight, GeomType.TORUS: _corner, GeomType.PLANE: _bevel}
    if (not selected or not isinstance(body, cad.Solid)
            or any(not isinstance(f, cad.Face) or f.geom_type not in methods for f in selected)
            or len(set(selected)) != len(selected)):
        return None
    topology = TangentFaceGraph(body)
    faces = topology.faces
    if any(f.geom_type == GeomType.PLANE for f in selected) and not any(
            f.geom_type == GeomType.BSPLINE for f in faces):
        return None
    chosen = [i for i, face in enumerate(faces) if face in selected]
    if len(chosen) != len(selected):
        return None
    adjacent = topology._edges_of_body(0)
    # A closed chain can already be healed as one native edit.
    if all(sum(j in chosen for j, _, _ in adjacent[i]) == 2 for i in chosen):
        return None
    repairs = []
    for i in chosen:
        face = faces[i]
        neighbors = [(faces[j], edge) for j, _, edge in adjacent[i]]
        repair = methods[face.geom_type](face, neighbors)
        if repair is None:
            return None
        repairs.append(repair)
    # A span repair must have a neighbour to preserve. Keep it separate
    # from full caps, which require merging the new support extensions.
    ends = {f for plan in repairs for f in plan.continuations}
    if ends and (ends.issubset(selected) or not all(plan.continuations for plan in repairs)):
        return None
    return repairs


def _junction_key(face):
    # Boolean operations can copy a six-sided patch with changed vertex
    # tolerances. Compare every native coefficient and the actual trim edges
    # instead of repeatedly integrating and intersecting a large spline.
    surface = TopoDS_Face()
    BRep_Builder().MakeFace(surface, BRep_Tool.Surface_s(face.wrapped), 1.e-7)
    return encode(surface)


def _verify(before, selected, after, plans):
    # Native volume quadrature on a six-sided spline changes slightly with
    # the body's reference point. Still require every trimmed patch below.
    junctions = {f for p in plans for f in p.continuations if f.geom_type == GeomType.BSPLINE}
    if (not isinstance(after, cad.Solid) or not after.is_valid or not has_closed_edges(after)
            or len(before.shells()) != len(after.shells())
            or not isclose(after.volume - before.volume, sum(p.volume for p in plans),
                           rel_tol=1.e-5 if junctions else 5.e-8, abs_tol=1.e-8)):
        return False
    expected = set(before.faces()).difference(selected)
    changes = defaultdict(float)
    additions = []
    for plan in plans:
        for face, area in plan.changes:
            changes[face] += area
        for face in plan.additions:
            shared = next((f for f in additions if face.geom_type == f.geom_type == GeomType.PLANE
                           and f.normal_at().dot(face.normal_at()) < -.999999 and _same_patch(f, face)), None)
            if shared is None:
                additions.append(face)
            else:
                additions.remove(shared)
    expected.update(additions)
    actual = set(after.faces())
    if len(actual) != len(expected) or not actual.isdisjoint(changes):
        return False
    remaining = actual - expected
    by_shape = {encode(f.wrapped): f for f in remaining}
    areas = {}
    for old in expected - actual:
        exact = by_shape.get(encode(old.wrapped))
        if old not in changes and exact in remaining:
            remaining.remove(exact)
            continue
        if old in junctions:
            match, = [f for f in remaining if f.geom_type == GeomType.BSPLINE
                      and f.normal_at().dot(old.normal_at()) > .999999
                      and _junction_key(f) == _junction_key(old) and same_seam_locus(old.edges(), f.edges())]
            remaining.remove(match)
            continue
        area = native_face_area(old) + changes.get(old, 0.)
        for new in remaining:
            if old.geom_type != new.geom_type:
                continue
            if new not in areas:
                areas[new] = native_face_area(new)
            if not _close(areas[new], area):
                continue
            point = old.position_at(.5, .5)
            if old.normal_at(point).dot(new.normal_at(point)) < .999999:
                continue
            if old in changes:
                small, large = (old, new) if changes[old] > 0 else (new, old)
                if not _area_covered(small, large, 1.e-7, advanced=True):
                    continue
            elif not _same_patch(old, new):
                continue
            remaining.remove(new)
            break
        else:
            return False
    return not remaining


def try_remove_treatment(body: cad.Solid, selected: tuple[cad.Face, ...]) -> cad.Solid | None:
    """Return one verified local repair, or defer to the other Delete Face paths."""
    try:
        plans = _plan(body, selected)
        if not plans:
            return None
        result = cad.Solid(BRepBuilderAPI_Copy(body.wrapped, True, False).Shape())
        for plan in plans:
            operation = BRepAlgoAPI_Fuse if plan.volume > 0 else BRepAlgoAPI_Cut
            joined, = _solid_boolean(operation, result, plan.tool).solids()
            if plan.continuations:
                result = joined
                continue
            # Only unify the support extensions of the new cap. A global
            # cleanup would erase authored face divisions on distant stock.
            merge = ShapeUpgrade_UnifySameDomain(joined.wrapped, True, True, False)
            merge.SetSafeInputMode(True)
            for edge in set(joined.edges()).intersection(result.edges()):
                merge.KeepShape(edge.wrapped)
            merge.Build()
            result, = cad.Compound(merge.Shape()).solids()
        return result if _verify(body, selected, result, plans) else None
    except (ValueError, RuntimeError, Standard_Failure):
        return None


def verify_treatment(before: cad.Solid, selected: tuple[cad.Face, ...], after: cad.Solid) -> bool:
    """Re-derive the exact expected volume, new faces and support extensions."""
    try:
        plans = _plan(before, selected)
        return bool(plans) and _verify(before, selected, after, plans)
    except (ValueError, RuntimeError, Standard_Failure):
        return False


def prepare_treatment_removal(graph, part, indices):
    """Recover a tapered Full Round's missing centre plane from its recipe.

    The two inclined sides alone would extend to a spurious sharp peak.
    Suppress only a complete terminal operation, retaining the recipe and
    its references for a later edit. Never suppress a partially picked set.
    """
    if graph is None or part is None or graph.latest_solid is not part or not indices:
        return None
    step = graph.feature_step(graph.latest_solid_id)
    if (step is None or step.kind != 'fillet' or not step.parameters.get('tapered_full_round')
            or graph.solid_id_before(step.id) != step.input_id):
        return None
    sets = step.parameters.get('full_round_sets', [step.parameters.get('full_round')])
    if len(sets) != len(indices) or len(set(indices)) != len(indices):
        return None
    faces = tuple(part.faces())
    if any(type(i) is not int or not 0 <= i < len(faces) or faces[i].geom_type != GeomType.CYLINDER
           for i in indices):
        return None
    previous = graph.results[step.input_id]
    if (graph.body_names[step.input_id] != graph.body_names[step.id]
            or len(previous.solids()) != len(part.solids())):
        return None
    # Tapered bands have planar walls and ends. All previously present
    # curved faces (including unrelated holes) must survive on their own
    # original body when the picked cylinders are excluded.
    picks = {faces[i] for i in indices}
    try:
        for stock, rounded in zip(previous.solids(), part.solids(), strict=True):
            if picks.isdisjoint(rounded.faces()):
                if not stock.is_same(rounded):
                    return None
                continue
            kept = {f for f in rounded.faces() if f.geom_type != GeomType.PLANE and f not in picks}
            for old in stock.faces():
                if old.geom_type == GeomType.PLANE:
                    continue
                match, = [f for f in kept if f.is_same(old) or _same_patch(f, old)]
                kept.remove(match)
            if kept or not stock.volume > rounded.volume:
                return None
        candidate = graph.with_suppression([step.id], True)
        if (candidate.latest_solid is previous and candidate.latest_solid_id == step.input_id
                and candidate.blocked == {**graph.blocked, step.id: 'Suppressed'}
                and candidate.replay_errors == graph.replay_errors):
            return candidate
    except (ValueError, RuntimeError, Standard_Failure):
        pass
    return None
