"""Recover a smooth turned wall from the native crests of a helical cut."""
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import math

import build123d as cad
from build123d import GeomType as G
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_MakeFace
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_IN
from OCP.TopoDS import TopoDS, TopoDS_Shell
from OCP.TopLoc import TopLoc_Location

from UI.model.advanced_seam_domains import _native_same_spline
from UI.model.damaged_thread import InterruptedSpan, cross_drill, restore_interrupted_wall
from UI.model.heal_blind_pockets import _incidence, _make_solid
from UI.model.heal_face_partitions import _area_covered
from UI.model.heal_worker import encode
from UI.model.repair_review import remember_repair
from UI.model.round_surface_support import RoundSupport, round_band, support_of
from UI.model.solid_topology import has_closed_edges
from UI.model.split_face_review import same_patch_locus


_ROUND = (G.CYLINDER, G.CONE)
_TOL = 1.e-6
_FAILURES = (ValueError, RuntimeError, Standard_Failure)
_pending_plans = ContextVar('pending_thread_plans', default=None)


@contextmanager
def thread_review_scope():
    """Share recognition only within one immutable selection transaction."""
    token = _pending_plans.set({})
    try:
        yield
    finally:
        _pending_plans.reset(token)


@dataclass(frozen=True)
class _Spindle:
    support: RoundSupport
    frame: cad.Plane
    internal: bool

    @classmethod
    def of(cls, face):
        support = support_of(face)
        p = face.position_at(.5, .5)
        radial = p - support.point(support.station(p))
        return cls(support, support.plane(0.), face.normal_at(p).dot(radial) < 0.)

    @property
    def radius(self):
        return self.support.base_radius

    @property
    def slope(self):
        return self.support.slope

    def station(self, point):
        return (point - self.frame.origin).dot(self.frame.z_dir)

    def coincides(self, other):
        axis = self.frame.z_dir
        return (self.internal == other.internal
                and axis.cross(other.frame.z_dir).length < 1.e-9
                and (other.frame.origin - self.frame.origin).cross(axis).length < _TOL
                and abs(self.slope - other.slope * axis.dot(other.frame.z_dir)) < 1.e-9
                and abs(self.radius + self.slope * self.station(other.frame.origin) - other.radius) < _TOL)

    def check_circle(self, edge):
        if edge.geom_type != G.CIRCLE:
            raise ValueError('Interrupted thread support.')
        z = self.station(edge.arc_center)
        center = self.frame.origin + self.frame.z_dir * z
        axis = cad.Vector(BRepAdaptor_Curve(edge.wrapped).Circle().Axis().Direction())
        if ((edge.arc_center - center).length > _TOL
                or abs(edge.radius - self.radius - self.slope * z) > _TOL
                or axis.cross(self.frame.z_dir).length > _TOL):
            raise ValueError('Non-coaxial thread boundary.')
        return z


def _winding(edge, spindle, *, lip=False):
    """Check that the groove rails follow the spindle at constant pitch and depth."""
    curve = BRepAdaptor_Curve(edge.wrapped)
    a, b = curve.FirstParameter(), curve.LastParameter()
    # Apply the same world-to-spindle transform directly to the native
    # points. Long threads can have thousands of samples across split lips.
    local = spindle.frame.forward_transform.wrapped.Trsf()
    first = curve.Value(a).Transformed(local)
    radius = math.hypot(first.X(), first.Y())
    # Sample the native curve parameter, with enough points to unwrap each
    # revolution. A swept B-spline approximates the mathematically exact helix.
    count = max(16, math.ceil(2. * edge.length / max(radius, _TOL)))
    if count > 4096:
        raise ValueError('Too many turns to review.')
    rows = []
    angle = 0.
    for i in range(count + 1):
        x, y, z = curve.Value(a + (b - a) * i / count).Transformed(local).Coord()
        angle += math.remainder(math.atan2(y, x) - angle, math.tau)
        depth = math.hypot(x, y) - spindle.radius - spindle.slope * z
        rows.append((z, angle, depth if spindle.internal else -depth))
    if rows[-1][0] < rows[0][0]:
        rows.reverse()
    z0, angle0, depth0 = rows[0]
    z1, angle1, _ = rows[-1]
    turn = angle1 - angle0
    error = .003 if lip else 2.e-4
    tolerance = max(_TOL, radius * 2.e-4)
    wrong_depth = abs(depth0) > tolerance if lip else depth0 <= _TOL
    if (z1 - z0 <= _TOL or wrong_depth
            or any(abs(theta - angle0 - turn * (z - z0) / (z1 - z0)) > error
                   or abs(depth - depth0) > tolerance
                   for z, theta, depth in rows)):
        raise ValueError('Not a helical groove.')
    return z0, angle0, z1 - z0, turn, depth0


def _same_sweep(a, b):
    # A Boolean can leave disjoint trims of one flank. STEP can give each
    # trim its own copy of the same knot vectors and control net.
    left, right = TopLoc_Location(), TopLoc_Location()
    if (BRep_Tool.Surface_s(a.wrapped, left) == BRep_Tool.Surface_s(b.wrapped, right)
            and left.IsEqual(right)):
        return True
    return _native_same_spline(a, b, _TOL)


def _phases(rows, origin, rate, tolerance):
    phases = []
    for z, angle, dz, sweep, _ in rows:
        if abs(sweep - rate * dz) > tolerance:
            raise ValueError('Inconsistent pitch.')
        phase = angle - rate * (z - origin)
        if not any(abs(math.remainder(phase - p, math.tau)) < 2. * tolerance for p in phases):
            phases.append(phase)
    return phases


def _check_rails(flanks, crests, adjacent, spindle):
    # Exclude partition seams. Actual root rails need not start or finish
    # together after trimming, but must have the same signed angular rate.
    rails = {edge for f in flanks for other, edges in adjacent[f].items()
             if other in flanks and not _same_sweep(f, other) for edge in edges}
    if len(rails) < 2:
        raise ValueError('Missing thread root.')
    rows = [_winding(e, spindle) for e in rails]
    origin, _, height, turn, _ = max(rows, key=lambda row: row[2])
    rate = turn / height
    phases = _phases(rows, origin, rate, 4.e-4)
    if len(phases) < 2 or sum(abs(row[3]) for row in rows) < math.pi / 4.:
        raise ValueError('Insufficient distinct helical rails.')
    # Check the two helical lips independently. Their intersection splines
    # are less accurate than the native rails of the sweep.
    lips = (_winding(edge, spindle, lip=True) for face in flanks
            for other, edges in adjacent[face].items() if other in crests for edge in edges)
    if len(_phases(lips, origin, rate, .003)) != 2:
        raise ValueError('Ambiguous thread opening.')
    return max(row[4] for row in rows)


@dataclass(frozen=True)
class _Thread:
    targets: frozenset
    walls: tuple
    rims: dict
    repaired: dict


def _swept_faces(seed, adjacent):
    flanks, frontier = {seed}, [seed]
    while frontier:
        face = frontier.pop()
        # A detached piece must also share a crest, cap or intervening
        # drill. Never jump across a separate turned shoulder.
        pieces = {f for f in adjacent[face] if f.geom_type == G.BSPLINE and f not in flanks}
        for support in adjacent[face]:
            if support.geom_type in (*_ROUND, G.PLANE):
                pieces.update(f for f in adjacent[support] if f not in flanks and f.geom_type == G.BSPLINE
                              and _same_sweep(face, f))
        flanks.update(pieces)
        frontier.extend(pieces)
    return flanks


def _end_loop(face, core, flanks, adjacent, spindle):
    """Distinguish a shaft/bore end around the axis from a stop inside the groove."""
    shared = {e for other, edges in adjacent[face].items() if other in core for e in edges}
    wire, = (w for w in face.wires() if shared.intersection(w.edges()))
    normal = face.normal_at()
    axial = normal.dot(spindle.frame.z_dir)
    if abs(axial) > _TOL and shared == set(wire.edges()):
        center = spindle.frame.origin
        z = (face.center() - center).dot(normal) / axial
        # Classify on the native cap plane. Fitting a fresh plane through
        # imported spline edges can put the axis point just off the face.
        disk = face.wrapped
        if face.inner_wires():
            loop = TopoDS.Wire_s(BRepBuilderAPI_Copy(wire.wrapped, True, False).Shape())
            plane = BRepAdaptor_Surface(face.wrapped).Plane()
            disk = BRepBuilderAPI_MakeFace(plane, loop, True).Face()
        point = (center + spindle.frame.z_dir * z).to_pnt()
        if BRepClass_FaceClassifier(disk, point, _TOL).State() == TopAbs_IN:
            return z, wire
    # The cap of a clipped *tool* meets the groove re-entrantly. A flat
    # machined across an already threaded shaft must never be filled in.
    if not _tool_stop(face, flanks, adjacent):
        raise ValueError('Transverse cut through the thread.')
    return None


def _tool_stop(face, flanks, adjacent):
    if face.inner_wires():
        return False
    normal = face.normal_at()
    oriented = {e: e for e in face.edges()}
    for other, edges in adjacent[face].items():
        if other in flanks:
            for edge in edges:
                local = oriented[edge]
                p = local.position_at(.5)
                if normal.cross(other.normal_at(p)).dot(local.tangent_at(.5)) >= -_TOL:
                    return False
    return True


def _divided_end(face, core, adjacent, spindle):
    """Recognize a solid end disk partitioned by a single straight seam."""
    normal = face.normal_at()
    if spindle.internal or normal.cross(spindle.frame.z_dir).length > _TOL or face.inner_wires():
        return None
    outside = adjacent[face].keys() - core
    if len(outside) != 1:
        return None
    other, = outside
    seam = adjacent[face][other]
    if (other.geom_type != G.PLANE or normal.dot(other.normal_at()) < 1. - 1.e-9
            or other.inner_wires() or adjacent[other].keys() - core != {face}
            or len(seam) != 1 or seam[0].geom_type != G.LINE):
        return None
    z = spindle.station(face.center())
    center = spindle.frame.origin + spindle.frame.z_dir * z
    if not (face.is_inside(center) or other.is_inside(center)):
        return None
    edge, = seam
    plane = cad.Plane(edge.position_at(.5), z_dir=normal.cross(edge.tangent_at(.5)))
    return z, (face, other), plane


def _restore_division(wire, pair, plane):
    halves = cad.Face(wire).split(plane, keep=cad.Keep.BOTH)
    repaired = {}
    for old in pair:
        positive = (old.center() - plane.origin).dot(plane.z_dir) > 0.
        new = halves[0 if positive else 1]
        if not isinstance(new, cad.Face):
            raise ValueError('Invalid end partition.')
        repaired[old] = new if new.normal_at().dot(old.normal_at()) > 0. else -new
    if len(set(repaired.values())) != 2:
        raise ValueError('Ambiguous end partition.')
    return repaired


def _drilled_wall(solid, spindle, drills, drill_faces):
    # For an internal thread this band represents the void. Extend only
    # witnessed branches into it, then turn their surfaces back inwards.
    result = solid.fuse(*drills.values()) if spindle.internal else solid.cut(*drills.values())
    body, = result.solids()
    if not body.is_valid:
        raise ValueError('Invalid drill intersection.')
    cylinders = body.faces().filter_by(G.CYLINDER)
    if spindle.internal:
        cylinders = [-face for face in cylinders]
    sides = {f: _Spindle.of(f) for f in cylinders}
    wall, = (face for face, s in sides.items() if spindle.coincides(s))
    del sides[wall]
    repaired = {}
    for old, bore in drill_faces.items():
        # Two sides of the same hole can have identical analytic supports.
        # Also check every skew opening against its original trimmed wall.
        check_area = spindle.internal or abs(spindle.support.axis.dot(bore.support.axis)) > 1.e-9
        new, = (face for face, s in sides.items() if bore.coincides(s)
                and (not check_area or _area_covered(old, face, _TOL, advanced=True)))
        del sides[new]
        repaired[old] = new
    if sides:
        raise ValueError('Unexpected drill intersection.')
    return wall, repaired


def _restore_wall(crest, spindle, limits, caps, drills, drill_faces):
    lo, hi = limits
    scale = math.hypot(1., spindle.slope)
    inclined = {z: face for z, (face, _) in caps.items()
                if face.normal_at().cross(spindle.frame.z_dir).length > _TOL}
    if inclined or drills:
        if spindle.slope:
            raise ValueError('Unsupported oblique cone rim.')
        # Clip a full band. Reuse its exact planar wires, including any
        # ellipse arcs separated by the periodic seam.
        axis = spindle.frame.z_dir
        extent = sum(spindle.radius * face.normal_at().cross(axis).length / abs(face.normal_at().dot(axis))
                     for face in inclined.values())
        if extent >= hi - lo - _TOL:
            raise ValueError('Overlapping end trims.')
        margin = hi - lo
        solid = round_band(spindle.support, lo - (margin if lo in inclined else 0.),
                          hi + (margin if hi in inclined else 0.))
        for z, cap in inclined.items():
            plane = cad.Plane(cap)
            keep_top = (z == lo) == (plane.z_dir.dot(spindle.frame.z_dir) > 0.)
            solid = solid.split(plane, keep=cad.Keep.TOP if keep_top else cad.Keep.BOTTOM)
            if not isinstance(solid, cad.Solid):
                raise ValueError('Invalid mitered band.')
        wires = {}
        for face in solid.faces().filter_by(G.PLANE):
            n = face.normal_at()
            z = (face.center() - spindle.frame.origin).dot(n) / n.dot(spindle.frame.z_dir)
            wires[min(limits, key=lambda t: abs(z - t))] = face.outer_wire()
        repaired = {}
        if drills:
            wall, repaired = _drilled_wall(solid, spindle, drills, drill_faces)
        else:
            wall, = solid.faces().filter_by(G.CYLINDER)
            if spindle.internal:
                wall = -wall
        return wall, wires, repaired

    # Extend the actual analytic carrier. Cone V measures distance along
    # the generator. Preserve the native seam, axis placement and orientation.
    maker = BRepBuilderAPI_MakeFace(BRep_Tool.Surface_s(crest.wrapped),
                                    0., math.tau, lo * scale, hi * scale, _TOL)
    if not maker.IsDone():
        raise ValueError('Could not restore the analytic wall.')
    wall = cad.Face(TopoDS.Face_s(maker.Face().Oriented(crest.wrapped.Orientation())))
    return wall, {min(limits, key=lambda z: abs(z - spindle.station(e.arc_center))): cad.Wire(e)
                  for e in wall.edges() if e.geom_type == G.CIRCLE}, {}


def _thread(seed, adjacent):
    flanks = _swept_faces(seed, adjacent)
    outside = {other for f in flanks for other in adjacent[f]} - flanks
    ends = {face for face in outside if face.geom_type == G.PLANE}
    crests = outside - ends
    if not ends or not crests or any(f.geom_type not in _ROUND for f in crests):
        raise ValueError('No complete groove.')
    supports = {face: _Spindle.of(face) for face in adjacent if face in crests}
    # An internal thread and its cross-drills all face inward. A supported
    # cross-drill is strictly smaller than the bore it intersects.
    crest = max(supports, key=lambda f: (not supports[f].internal, supports[f].radius))
    spindle = supports[crest]
    crests = {f for f, s in supports.items() if spindle.coincides(s)}
    depth = _check_rails(flanks, crests, adjacent, spindle)

    core = crests | flanks
    drill_faces = {f: s for f, s in supports.items() if f not in crests}
    # A cross-drill can also lie entirely on the smooth part of a crest.
    for face in crests:
        for other, edges in adjacent[face].items():
            if (other not in core and other not in drill_faces and other.geom_type == G.CYLINDER
                    and any(edge.geom_type == G.BSPLINE for edge in edges)):
                drill_faces[other] = _Spindle.of(other)
    try:
        return _complete_rims(crest, spindle, core, flanks, ends, drill_faces, adjacent)
    except _FAILURES:
        # A flat may be split into islands with no contact at all with
        # either end disk. Retain every convex trim of the groove.
        if spindle.internal and drill_faces:
            # Branches on the two sides of an internal hole need a complete
            # bore. The interrupted collar cannot prove both outer mouths.
            raise
        span = InterruptedSpan.of(spindle, depth, core, adjacent)
        targets = core | {face for face in ends if face != span.floor and _tool_stop(face, flanks, adjacent)}
        walls, repaired = restore_interrupted_wall(crest, crests, targets, span, drill_faces, adjacent, spindle)
        return _Thread(frozenset(targets), walls, {}, repaired)


def _complete_rims(crest, spindle, core, flanks, ends, drill_faces, adjacent):
    targets, caps, divisions = set(core), {}, {}
    divided = set()
    for face in ends:
        if face in divided:
            continue
        if division := _divided_end(face, core, adjacent, spindle):
            z, pair, plane = division
            divisions[z] = pair, plane
            divided.update(pair)
            continue
        rim = _end_loop(face, core, flanks, adjacent, spindle)
        if rim is None:
            targets.add(face)
        else:
            z, wire = rim
            if z in caps:
                raise ValueError('Ambiguous thread cap.')
            caps[z] = face, wire

    # Every remaining edge must belong to one of two complete end loops.
    # This rejects foreign trims, including another groove on this crest.
    retained = {face for face, _ in caps.values()} | drill_faces.keys() | divided
    free = [(spindle.check_circle(e), e) for face in targets for other, edges in adjacent[face].items()
            if other not in targets and other not in retained for e in edges]
    ends_at = caps.keys() | divisions.keys()
    stations = list(ends_at) + [z for z, _ in free]
    limits = min(stations), max(stations)
    if limits[1] - limits[0] <= _TOL or not ends_at <= set(limits) or caps.keys() & divisions.keys():
        raise ValueError('Missing thread boundary.')
    lengths = defaultdict(float)
    for z, edge in free:
        limit = min(limits, key=lambda t: abs(z - t))
        if abs(z - limit) > _TOL:
            raise ValueError('Unexpected boundary in the thread span.')
        lengths[limit] += edge.length

    drills = {face: cross_drill(face, drill, spindle, limits, targets, adjacent)
              for face, drill in drill_faces.items()}
    wall, wires, repaired = _restore_wall(crest, spindle, limits, caps, drills, drill_faces)
    if len(wires) != 2 or not wall.is_valid:
        raise ValueError('The restored wall needs two complete rims.')
    for z, wire in wires.items():
        if abs(lengths[z] - (0. if z in ends_at else wire.length)) > _TOL:
            raise ValueError('Incomplete circular boundary.')
    for z, (pair, plane) in divisions.items():
        repaired.update(_restore_division(wires[z], pair, plane))
    rims = {face: (old, wires[z]) for z, (face, old) in caps.items()}
    return _Thread(frozenset(targets), (wall,), rims, repaired)


def _adjacency(faces):
    adjacent = defaultdict(lambda: defaultdict(list))
    for edge, pair in _incidence(faces).items():
        if len(pair) == 2:
            a, b = (faces[i] for i in pair)
            adjacent[a][b].append(edge)
            adjacent[b][a].append(edge)
    return adjacent


def _review(body, selected):
    # Keep ordinary Delete Face inexpensive, even on a large assembly.
    if (not selected or len(set(selected)) != len(selected)
            or not any(f.geom_type == G.BSPLINE or any(e.geom_type == G.BSPLINE for e in f.edges())
                       for f in selected)):
        raise ValueError('No thread selected.')
    faces = tuple(body.faces())
    if not set(selected).issubset(faces):
        raise ValueError('The thread does not belong to this body.')
    pending = _pending_plans.get()
    adjacent = None
    plans = []
    covered, replaced, caps, rims = set(), set(), set(), set()
    for pick in sorted(selected, key=lambda face: face.geom_type != G.BSPLINE):
        if pick in covered:
            continue
        plan = pending.get((body, pick)) if pending is not None else None
        if plan is None:
            if adjacent is None:
                adjacent = _adjacency(faces)
            seed = pick if pick.geom_type == G.BSPLINE else next(
                (f for f in adjacent[pick] if f.geom_type == G.BSPLINE), None)
            if seed is None:
                raise ValueError('No adjacent helix.')
            plan = _thread(seed, adjacent)
        # Two independent bores may share an end plane, never a loop or
        # a support that one of the plans would replace in its entirety.
        changed = plan.targets | plan.repaired.keys()
        loops = {wire for wire, _ in plan.rims.values()}
        if (pick not in plan.targets or not changed.isdisjoint(replaced | caps)
                or not replaced.isdisjoint(plan.rims) or not loops.isdisjoint(rims)):
            raise ValueError('The selected support is not part of this thread.')
        plans.append(plan)
        if pending is not None:
            for face in plan.targets:
                pending[body, face] = plan
        covered.update(plan.targets)
        replaced.update(changed)
        caps.update(plan.rims)
        rims.update(loops)
    return plans


def thread_targets(graph, part, indices: tuple[int, ...]) -> tuple[int, ...]:
    """Expand a physical thread pick in part-global topology, including after import."""
    if part is None or not indices or not hasattr(part, 'solids'):
        return ()
    faces = tuple(part.faces())
    if any(type(i) is not int or not 0 <= i < len(faces) for i in indices):
        return ()
    try:
        picks = tuple(faces[i] for i in indices)
        targets, owned = set(), set()
        for body in part.solids():
            members = set(body.faces())
            chosen = tuple(f for f in picks if f in members)
            if chosen:
                if not owned.isdisjoint(chosen):
                    return ()
                owned.update(chosen)
                for plan in _review(body, chosen):
                    targets.update(plan.targets)
        if len(owned) != len(indices):
            return ()
        return tuple(i for i, face in enumerate(faces) if face in targets)
    except _FAILURES:
        return ()


def interrupted_helix(faces, selected):
    """Keep an unresolved thread out of the generic cavity filler.

    Two flanks may survive a flat or an oblique cut even if there is
    no longer enough stock to determine an exact replacement wall.
    """
    if not any(f.geom_type in _ROUND for f in faces):
        return False
    splines = {f for f in faces if f.geom_type == G.BSPLINE}
    if len(splines) < 3 or not any(f in splines or (f.geom_type in _ROUND and
            any(e.geom_type == G.BSPLINE for e in f.edges())) for f in selected):
        return False
    adjacent = _adjacency(faces)
    remaining = set(selected) & splines
    for face in selected:
        if face.geom_type in _ROUND:
            remaining.update(splines.intersection(adjacent[face]))
    while remaining:
        swept = _swept_faces(remaining.pop(), adjacent)
        remaining.difference_update(swept)
        if len(swept) < 3:
            continue
        neighbors = {f for flank in swept for f in adjacent[flank] if f.geom_type in _ROUND}
        for wall in neighbors:
            try:
                spindle = _Spindle.of(wall)
                crests = {f for f in neighbors if spindle.coincides(_Spindle.of(f))}
                _check_rails(swept, crests, adjacent, spindle)
                return True
            except _FAILURES:
                continue
    return False


def _patches(body, selected):
    plans = _review(body, selected)
    # Sewing can touch the generated wires. Consume the plan before any
    # builder sees it, so verification always reconstructs independently.
    pending = _pending_plans.get()
    if pending is not None:
        for plan in plans:
            for face in plan.targets:
                pending.pop((body, face), None)
    targets, rims = set(), defaultdict(dict)
    for plan in plans:
        targets.update(plan.targets)
        for cap, (wire, replacement) in plan.rims.items():
            rims[cap][wire] = replacement
    # Face construction and sewing can update edge p-curves. Isolate the
    # complete shared topology so even a failed attempt leaves the source alone.
    copy = BRepBuilderAPI_Copy(body.wrapped, True, False)

    def wire_for(cap, wire):
        if wire in rims[cap]:
            return rims[cap][wire]
        return cad.Wire(TopoDS.Wire_s(copy.ModifiedShape(wire.wrapped)))

    # Key each replacement by a source face to keep it on its own shell.
    # Sealed internal cavities need their original separate, inward shell.
    faces = tuple(body.faces())
    patches = {}
    for plan in plans:
        patches.update(zip((f for f in faces if f in plan.targets), plan.walls))
        # A flat can have many disconnected islands before the groove is
        # removed. Its owners stay out of the selected thread group.
        targets.update(plan.repaired)
        patches.update((old, new) for old, new in plan.repaired.items() if new is not None)
    for face in faces:
        if face in targets or face in patches:
            continue
        if face in rims:
            new = cad.Face(wire_for(face, face.outer_wire()),
                           [wire_for(face, w) for w in face.inner_wires()])
            patches[face] = new if new.normal_at().dot(face.normal_at()) > 0 else -new
        else:
            copied = copy.ModifiedShape(face.wrapped).Oriented(face.wrapped.Orientation())
            patches[face] = cad.Face(TopoDS.Face_s(copied))
    return patches


def _same_patch(old, new):
    if old.geom_type != new.geom_type:
        return False
    if old.geom_type in (*_ROUND, G.PLANE) and len(old.edges()) < len(new.edges()):
        # A pilot, countersink or periodic seam can split a restored rim.
        if (len(old.inner_wires()) != len(new.inner_wires())
                or not _area_covered(old, new, 1.e-7, advanced=True)
                or not _area_covered(new, old, 1.e-7, advanced=True)):
            return False
    elif not same_patch_locus(old, new):
        return False
    point = old.position_at(.5, .5)
    return old.normal_at(point).dot(new.normal_at(point)) > 1. - 1.e-8


def _matches(before, patches, after):
    if (not after.is_valid or not has_closed_edges(after) or len(after.shells()) != len(before.shells())
            or not after.volume > before.volume):
        return False
    remaining = set(after.faces())
    if len(remaining) != len(patches):
        return False
    # Sewing usually reuses most patches. A replay or a worker can also
    # supply independent copies. Compare exact native encodings once per
    # face before the more expensive geometric checks at the edited rims.
    changed = set(patches.values()) - remaining
    remaining.difference_update(patches.values())
    exact = defaultdict(list)
    for face in remaining:
        exact[encode(face.wrapped)].append(face)
    for patch in tuple(changed):
        if matches := exact.get(encode(patch.wrapped)):
            remaining.remove(matches.pop())
            changed.remove(patch)
    for patch in changed:
        match = next((f for f in remaining if _same_patch(patch, f)), None)
        if match is None:
            return False
        remaining.remove(match)
    return not remaining


def try_remove_thread(body: cad.Solid, selected: tuple[cad.Face, ...]) -> cad.Solid | None:
    """Fill just the helical cuts, retaining the smooth bore or shaft and all other faces."""
    try:
        patches = _patches(body, selected)
        shells = [cad.Shell([patches[f] for f in s.faces() if f in patches]) for s in body.shells()]
        if any(not isinstance(s.wrapped, TopoDS_Shell) for s in shells):
            return None
        after = _make_solid(shells)
        if _matches(body, patches, after):
            return remember_repair(body, selected, after)
        return None
    except _FAILURES:
        return None


def verify_thread_removal(before: cad.Solid, selected: tuple[cad.Face, ...], after: cad.Solid) -> bool:
    """Independently compare every reconstructed and untouched native patch."""
    if not isinstance(after, cad.Solid):
        return False
    try:
        return _matches(before, _patches(before, selected), after)
    except _FAILURES:
        return False
