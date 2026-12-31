"""Recover interrupted thread walls from the solid's machining planes and cylinders."""
from dataclasses import dataclass, replace

import build123d as cad
from build123d import GeomType as G
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.TopoDS import TopoDS

from UI.model.heal_face_partitions import _area_covered, _same_domain
from UI.model.round_surface_support import round_band


_TOL = 1.e-6


def _bore_branch(support, middle, fixed):
    """Extend just one side of a cross-hole from its outer mouth into a bore."""
    (outer, rim), = fixed
    if (outer.geom_type != G.PLANE or rim.geom_type not in (G.CIRCLE, G.ELLIPSE)
            or not rim.is_closed):
        raise ValueError('Missing closed cross-hole mouth.')
    # A through drill leaves two separate cylinders on the same axis. Use
    # each side's own end plane, even when only one side was ever drilled.
    direction = support.axis.dot(outer.normal_at())
    if direction > _TOL and support.start > middle:
        lo, hi = middle, support.end + support.base_radius
    elif direction < -_TOL and support.end < middle:
        lo, hi = support.start - support.base_radius, middle
    else:
        raise ValueError('Ambiguous side of a cross-hole.')
    tool = round_band(support, lo, hi).split(cad.Plane(outer), keep=cad.Keep.BOTTOM)
    if not isinstance(tool, cad.Solid):
        raise ValueError('Could not retain the cross-hole mouth.')
    return tool


def cross_drill(face, drill, spindle, limits, targets, adjacent):
    """Continue a skew cross-drill up to the shaft, retaining any fixed floor."""
    a, b = spindle.frame.z_dir, drill.frame.z_dir
    sine, cosine = a.cross(b).length, a.dot(b)
    if spindle.slope or not drill.internal or drill.slope or sine < _TOL:
        raise ValueError('Unsupported crossing of the thread wall.')
    # Work at the closest points of the two axes. The native origin of a
    # tilted tool may be well outside the shaft's length, especially on STEP.
    support = drill.support
    delta = support.center - spindle.frame.origin
    middle = -delta.dot(b - a * cosine) / sine**2
    z = spindle.station(support.point(middle))
    offset = abs(delta.dot(a.cross(b))) / sine
    if offset + drill.radius >= spindle.radius - _TOL:
        raise ValueError('The drill grazes the wall.')
    fixed = [(other, e) for other, edges in adjacent[face].items() if other not in targets for e in edges]
    # In a section parallel to both axes the drill has half-height r/sin.
    # Its centre moves by at most R*cot across either half of the shaft.
    reach = (drill.radius + spindle.radius * abs(cosine)) / sine
    bottom, top = z - reach, z + reach
    extension = 2. * spindle.radius / sine
    lo, hi = middle - extension, middle + extension
    if not spindle.internal and fixed:
        (_, rim), = fixed
        if not rim.is_closed:
            raise ValueError('Incomplete drill floor.')
        stop = drill.check_circle(rim)
        if abs(stop - support.start) < _TOL:
            lo = stop
        elif abs(stop - support.end) < _TOL:
            hi = stop
        else:
            raise ValueError('Ambiguous drill direction.')
        # A steep blind drill may stop well before its axis would reach
        # the opposite side. Bound it also by its two actual end disks.
        first, last = sorted((spindle.station(support.point(lo)), spindle.station(support.point(hi))))
        bottom = max(bottom, first - drill.radius * sine)
        top = min(top, last + drill.radius * sine)
    elif not spindle.internal and not support.start < middle < support.end:
        raise ValueError('Missing opposite drill opening.')
    if not limits[0] < bottom < top < limits[1]:
        raise ValueError('The drill can break through a shaft end.')
    if spindle.internal:
        return _bore_branch(support, middle, fixed)
    return round_band(support, lo, hi)


def _axial_flute(face, drill, spindle, limits, targets, adjacent):
    """Rebuild a parallel cylindrical notch only between witnessed end arcs."""
    axis = spindle.frame.z_dir
    offset = (drill.frame.origin - spindle.frame.origin).cross(axis).length
    if (spindle.internal or spindle.slope or not drill.internal or drill.slope
            or not abs(spindle.radius - drill.radius) + _TOL < offset < spindle.radius + drill.radius - _TOL):
        raise ValueError('Not an open cylindrical notch.')
    ends = set()
    for cap, edges in adjacent[face].items():
        if cap in targets:
            continue
        if cap.geom_type != G.PLANE or cap.normal_at().cross(axis).length > _TOL:
            raise ValueError('Unexpected boundary of a cylindrical notch.')
        # A stopped flute can also have two partial circles. Its bottom
        # faces the tool and is not on the opposite end of the shaft.
        end = limits[1 if cap.normal_at().dot(axis) > 0. else 0]
        for edge in edges:
            drill.check_circle(edge)
            if edge.is_closed or abs(spindle.station(edge.arc_center) - end) > _TOL:
                raise ValueError('Unresolved stop of a cylindrical notch.')
        ends.add(end)
    if len(ends) != 2:
        raise ValueError('Missing end arc of a cylindrical notch.')
    support = drill.support
    return round_band(support, support.start - drill.radius, support.end + drill.radius)


@dataclass(frozen=True)
class InterruptedSpan:
    internal: bool
    depth: float
    limits: tuple[float, float]
    floor: cad.Face | None

    @classmethod
    def of(cls, spindle, depth, core, adjacent):
        stations = [spindle.station(v.center()) for f in core for v in f.vertices()]
        limits = min(stations), max(stations)
        floor = None
        # A blind bore floor faces into the bore at an extremity of the
        # carrier. Unlike a tool stop it survives, with a smaller outline.
        if spindle.internal:
            axis = spindle.frame.z_dir
            for face in {f for t in core for f in adjacent[t] if f.geom_type == G.PLANE}:
                normal = face.normal_at()
                limit = limits[0 if normal.dot(axis) > 0 else 1]
                if normal.cross(axis).length < _TOL and abs(spindle.station(face.center()) - limit) < _TOL:
                    if floor is not None:
                        raise ValueError('Ambiguous blind thread floor.')
                    floor = face
        return cls(spindle.internal, depth, limits, floor)


def _same_plane(plane, face):
    normal = face.normal_at()
    return (normal.dot(plane.z_dir) > 0. and normal.cross(plane.z_dir).length < 1.e-9
            and abs((face.center() - plane.origin).dot(normal)) < _TOL)


def _corners(face, adjacent):
    """Find the adjacent walls of the same cut, including a buried slot floor."""
    local = {e: e for e in face.edges()}
    for other, shared in adjacent[face].items():
        if other.geom_type == G.PLANE:
            cross = face.normal_at().cross(other.normal_at())
            if any(cross.dot(local[e].tangent_at(.5)) < -_TOL for e in shared):
                yield other


def _planes(targets, drills, adjacent, floor, has_flute):
    """Keep distinct islands of a flat together, but preserve authored seams."""
    boundary = {f for t in targets for f in adjacent[t]} - targets - drills.keys() - {floor}
    if any(f.geom_type != G.PLANE for f in boundary):
        raise ValueError('Unresolved boundary of the interrupted thread.')
    corners = {f: set(_corners(f, adjacent)) - targets - {floor} for f in boundary}
    # A keyway can be deeper than the entire groove. Use its intact
    # floor to bound the tool when it connects two of the exposed sides.
    floors = {}
    for face, sides in corners.items():
        for side in sides - boundary:
            floors.setdefault(side, set()).add(face)
    corners.update((f, sides) for f, sides in floors.items() if len(sides) >= 2)
    planes, owners = [], {}
    for face in adjacent:
        if face not in corners:
            continue
        index = next((i for i, p in enumerate(planes) if _same_plane(p, face)), len(planes))
        if index == len(planes):
            planes.append(cad.Plane(face))
        owners[face] = index
    if len(planes) < (2 if floor is not None or has_flute else 3):
        raise ValueError('Insufficient machining planes for an interrupted wall.')

    # A shoulder and a flat meeting at a re-entrant edge describe one
    # bounded cut. Independent half-space cuts would erase the shoulders.
    neighbors = [set() for _ in planes]
    for face, i in owners.items():
        for other in adjacent[face].keys() & owners.keys():
            j = owners[other]
            if i == j:
                raise ValueError('Cannot merge a partition of the interrupted wall.')
            if other in corners[face]:
                neighbors[i].add(j)
                neighbors[j].add(i)
    cuts = []
    seen = set()
    for i in range(len(planes)):
        if i in seen:
            continue
        group, pending = [], [i]
        while pending:
            j = pending.pop()
            if j not in seen:
                seen.add(j)
                group.append(planes[j])
                pending.extend(neighbors[j])
        cuts.append(group)
    return planes, {face: owners[face] for face in owners if face in boundary}, cuts


def _solid_pieces(result):
    shape = cad.Compound(result) if isinstance(result, list) else result
    if not shape or not shape.solids():
        raise ValueError('The machining planes leave no thread support.')
    return shape


def _collar(support, span, cuts, drills, *, complete):
    """Extend just past the deepest native rail into the retained material."""
    sign = 1 if span.internal else -1
    overlap = max(support.base_radius * 5.e-4, .01 * span.depth)
    root = support.base_radius + sign * span.depth
    other = replace(support, base_radius=root + sign * overlap)
    inner, outer = (support, other) if span.internal else (other, support)
    margin = max(support.base_radius, span.limits[1] - span.limits[0])
    lo, hi = span.limits[0] - margin, span.limits[1] + margin
    floor = span.floor
    if floor is not None:
        # Also stop the trimming tool here so that the exposed side of
        # the plate below a blind hole remains one continuous face.
        if floor.normal_at().dot(support.axis) > 0.:
            lo = support.station(floor.center())
        else:
            hi = support.station(floor.center())
    band = round_band(outer, lo, hi)
    bounds = band.bounding_box()
    for cut in cuts:
        if len(cut) == 1:
            band = band.split(cut[0], keep=cad.Keep.BOTTOM)
        else:
            # Intersect the outward half-spaces of a slot or stopped flat.
            size = bounds.size + cad.Vector(margin, margin, margin) * 2.
            tool = cad.Solid.make_box(*size).translate(bounds.center() - size * .5)
            for plane in cut:
                tool = tool.split(plane, keep=cad.Keep.TOP)
                if not isinstance(tool, cad.Solid):
                    raise ValueError('Could not reconstruct a bounded cut.')
            band = band.cut(tool)
        band = _solid_pieces(band)
    repaired = {}
    if drills:
        band = _solid_pieces(band.cut(*drills.values()))
        # A drill crosses the collar twice. Keep its continuous wall and
        # the exact opening on a flat before hollowing out the collar.
        for old in drills:
            edge = old.edges()[0]
            repaired[old], = (face for face in band.faces().filter_by(G.CYLINDER)
                              if _same_domain(old, face, edge, _TOL))
            if not _area_covered(old, repaired[old], _TOL, advanced=True):
                raise ValueError('The interrupted wall would shorten a drill.')
    if complete:
        if not band.is_valid:
            raise ValueError('Invalid interrupted shaft.')
        return band, None, repaired
    core = round_band(inner, lo, hi)
    if floor is not None:
        base = cad.Plane(floor.center(), z_dir=-floor.normal_at())
        end, = (f for f in band.faces().filter_by(G.PLANE) if _same_plane(base, f))
        disk = end.intersect(core)
        if not disk:
            raise ValueError('The blind bore has lost its floor.')
        patch, = disk.faces()
        if not _area_covered(patch, floor, _TOL, advanced=True):
            raise ValueError('The recovered floor would extend past the blind bore.')
        repaired[floor] = -patch
    band = _solid_pieces(band.cut(core))
    if not band.is_valid:
        raise ValueError('Invalid interrupted band.')
    # Trim the old faces between the root and the back of the collar.
    # An untrimmed spline/plane intersection can leave dozens of minute
    # edges along a new ellipse and corrupt the shared wire on sewing.
    trim = replace(support, base_radius=root + .5 * sign * overlap)
    return band, round_band(trim, lo, hi), repaired


def _cover(old, patches):
    """Each replacement contains entire original patches on its own support."""
    replacements, seen = {}, set()
    for face in old:
        match = next((p for p in patches if _area_covered(face, p, _TOL, advanced=True)), None)
        if match is None:
            raise ValueError('Restoring the wall would trim surviving stock.')
        replacements[face] = None if match in seen else match
        seen.add(match)
    if len(seen) != len(patches):
        raise ValueError('An extension has no corresponding original support.')
    return replacements


def _extend(old, additions, trim, internal):
    # Only fuse on a shared support. No solid boolean against the helical
    # flanks is needed. This retains the rest of each cap and unrelated holes.
    if not additions:
        raise ValueError('A thread support would disappear.')
    patches = additions
    if trim is not None:
        pieces = list(additions)
        for face in old:
            copy = cad.Face(TopoDS.Face_s(BRepBuilderAPI_Copy(face.wrapped, True, False).Shape()))
            remainder = copy.cut(trim) if internal else copy.intersect(trim)
            if remainder:
                pieces.extend(remainder.faces())
        merged = pieces[0].fuse(*pieces[1:]) if len(pieces) > 1 else pieces[0]
        patches = merged if isinstance(merged, list) else [merged]
    if not 0 < len(patches) <= len(old) or any(not isinstance(f, cad.Face) or not f.is_valid for f in patches):
        raise ValueError('Could not join the interrupted support.')
    return _cover(old, patches)


def restore_interrupted_wall(crest, crests, targets, span, drill_faces, adjacent, spindle):
    """Return analytic wall patches and the local extensions of retained stock."""
    # A cross-drill can open directly on the flat as well as on the helix.
    # A longitudinal cut must instead be bounded by two separate cap arcs.
    trims = {f for t in targets for f in adjacent[t] if f.geom_type == G.PLANE}
    drills, has_flute = {}, False
    for face, drill in drill_faces.items():
        if spindle.support.axis.cross(drill.support.axis).length < 1.e-9:
            drills[face] = _axial_flute(face, drill, spindle, span.limits, targets, adjacent)
            has_flute = True
        else:
            drills[face] = cross_drill(face, drill, spindle, span.limits, targets | trims, adjacent)
    planes, owners, cuts = _planes(targets, drills, adjacent, span.floor, has_flute)
    # When every shaft face is accounted for, the clipped outer cylinder
    # already carries the complete planes. Avoid hollowing it out and then
    # trimming and fusing the same caps back in. A pilot, buried slot floor
    # or other unrelated face still requires the local collar below.
    complete = not span.internal and adjacent.keys() == targets | drills.keys() | owners.keys()
    band, trim, repaired = _collar(spindle.support, span, cuts, drills, complete=complete)
    base = cad.Plane(span.floor.center(), z_dir=-span.floor.normal_at()) if span.floor is not None else None
    walls = []
    planar = [[] for _ in planes]
    edge = crest.edges()[0]
    for face in band.faces():
        if face.geom_type == G.PLANE:
            if base is not None and _same_plane(base, face):
                continue
            # Every end of the temporary band must have been cut away.
            index, = (i for i, p in enumerate(planes) if _same_plane(p, face))
            planar[index].append(face)
        elif face.geom_type in (G.CYLINDER, G.CONE):
            if _same_domain(crest, face, edge, _TOL):
                walls.append(face)
            elif complete and face not in repaired.values():
                raise ValueError('Unexpected round face on the restored shaft.')
        else:
            raise ValueError('Unexpected interruption of a thread wall.')
    # In particular, never infer a full-length flat from a few patches
    # if another turn still contains stock beyond the inferred plane.
    _cover(crests, walls)
    for i, additions in enumerate(planar):
        old = [f for f, owner in owners.items() if owner == i]
        if old or additions:
            repaired.update(_extend(old, additions, trim, span.internal))
    return tuple(walls), repaired
