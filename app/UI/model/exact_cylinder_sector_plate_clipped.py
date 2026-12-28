"""Finite plate cuts of the outer ellipse arcs of a native windowed sector."""
from dataclasses import dataclass
import math

import build123d as cad

from UI.model.convex_surface_stitch import convex_planar_boundary
from UI.model.exact_cross_cylinder_section import _clip_ellipse
from UI.model.exact_cylinder_opening_plane_section import (
    _LIMIT, _TOL, _NativeHeight, _height_law, _kept_native_intervals, _oriented_arc,
)
from UI.model.exact_cylinder_plane_section import _native_ellipse
from UI.model.exact_elliptical_face_section import _trim_intervals, validate_ellipse_support_bounds
from UI.model.sketch_cylindrical_opening_point import cylindrical_opening_support
from UI.model.surface_body import SurfaceBody


@dataclass(frozen=True, slots=True)
class PlateBoundSectorArc:
    role: str
    edge: cad.Edge
    # Native original plate boundary, not a transient copy from the boolean.
    plate_edge: cad.Edge | None
    clipped_end: str | None


@dataclass(frozen=True, slots=True)
class _PlateSide:
    edge: cad.Edge
    clearance: _NativeHeight

    def unique_crossing(self, lo, hi, *, tolerance, eps_u):
        law = self.clearance
        phase = math.atan2(law.sine, law.cosine)
        amplitude = law.amplitude
        if amplitude - abs(law.center) <= tolerance:
            raise ValueError('The plate cut must cross the selected sector arc transversely.')
        theta = math.acos(-law.center / amplitude)
        roots = tuple(lo + (angle - lo) % math.tau for angle in (phase-theta, phase+theta))
        actual = [u for u in roots if lo + eps_u < u < hi - eps_u]
        if len(actual) != 1:
            raise ValueError('Keep one transverse plate crossing on the outside of each trimmed sector arc.')
        u = actual[0]
        if abs(-law.cosine*math.sin(u)+law.sine*math.cos(u)) <= tolerance:
            raise ValueError('The plate cut must cross the selected sector arc transversely.')
        return u


def _plate_sides(plate, frame, cylinder, height):
    position = cylinder.Position()
    loc, x, y, z = (cad.Vector(item.Coord()) for item in
                    (position.Location(), position.XDirection(), position.YDirection(), position.Direction()))
    center = loc + z * height.center
    cosine = x*cylinder.Radius() + z*height.cosine
    sine = y*cylinder.Radius() + z*height.sine
    return _elliptic_plate_sides(plate,frame,center,cosine,sine)


def _elliptic_plate_sides(plate, frame, center, cosine, sine):
    _, boundary, vertices = convex_planar_boundary(SurfaceBody(plate))
    centroid = sum(vertices, cad.Vector()) / len(vertices)
    actual_edges = tuple(plate.edges())
    for edge, anchor in zip(boundary, vertices, strict=True):
        candidates = tuple(actual for actual in actual_edges if edge.is_same(actual))
        if len(candidates) != 1:
            raise ValueError('Could not identify the original straight edge of the cutting plate.')
        inward = frame.z_dir.cross(edge.position_at(1.) - anchor).normalized()
        if inward.dot(centroid-anchor) < 0.:
            inward = -inward
        yield _PlateSide(candidates[0], _NativeHeight(inward.dot(center-anchor), inward.dot(cosine), inward.dot(sine)))


def _trim_outer_arc(sides, native, height, lo, hi, *, start, tolerance, eps_u):
    return _trim_outer_ellipse(sides,lambda u:cad.Vector(native.Value(u,height.at(u)).Coord()),
                               lo,hi,start=start,tolerance=tolerance,eps_u=eps_u)


def _trim_outer_ellipse(sides, point_at, lo, hi, *, start, tolerance, eps_u):
    outside, inside = (lo,hi) if start else (hi,lo)
    candidates = []
    for side in sides:
        law = side.clearance
        if law.at(inside) <= tolerance:
            raise ValueError('The plate must leave both window crossings and the middle sector arc intact.')
        signed = law.at(outside)
        if signed < -tolerance:
            candidates.append((side, side.unique_crossing(lo,hi,tolerance=tolerance,eps_u=eps_u)))
        elif signed <= tolerance or law.bounds_on(lo,hi)[0] <= tolerance:
            raise ValueError('An untrimmed sector arc must stay clear of all plate edges.')
    if not candidates:
        return lo,hi,None
    if len(candidates) != 1:
        raise ValueError('The trimmed end must cross only one straight edge of the cutting plate.')
    side, u = candidates[0]
    point = point_at(u)
    vertex = cad.Vertex(*point)
    if side.edge.distance_to(vertex) > tolerance:
        raise ValueError('Could not verify the cut on the actual finite plate edge.')
    if any((v.center()-point).length <= 4.*tolerance for v in side.edge.vertices()):
        raise ValueError('A plate corner cannot own the trimmed end of a sector arc.')
    return (u,hi,side.edge) if start else (lo,u,side.edge)


def _verify_both_trims(parts, wall, plate, frame, major, minor, tolerance):
    ellipse = cad.Edge.make_ellipse(major, minor, plane=frame)
    wall_pieces = _clip_ellipse(ellipse, wall, tolerance)
    physical = tuple(p for piece in wall_pieces for p in _clip_ellipse(piece, plate, tolerance))
    actual = _trim_intervals(physical, ellipse, frame, major, minor, tolerance)
    computed = _trim_intervals(tuple(part.edge for part in parts), ellipse, frame, major, minor, tolerance)
    eps = tolerance / minor

    def match(a,b):
        return (abs(math.remainder(a[0]-b[0],math.tau)) <= eps
                and abs((a[1]-a[0])-(b[1]-b[0])) <= eps)

    if (len(actual) != 3 or len(computed) != 3
            or any(sum(match(a,b) for b in actual) != 1 for a in computed)
            or any(sum(match(a,b) for a in computed) != 1 for b in actual)):
        raise ValueError('The plate-clipped sector arcs do not match both original face trims.')


def exact_plate_clipped_sector_window(first, second):
    """Three native open ellipse arcs; one or both outer ends owned by the finite plate."""
    if (any(not isinstance(face,cad.Face) or not face.is_valid for face in (first,second))
            or {first.geom_type,second.geom_type} != {cad.GeomType.CYLINDER,cad.GeomType.PLANE}):
        raise ValueError('Choose a finite cylindrical sector with a window and an inclined polygon plate.')
    wall, plate = (first,second) if first.geom_type == cad.GeomType.CYLINDER else (second,first)
    validate_ellipse_support_bounds((wall,plate),_LIMIT)
    outer,native,cylinder,full,window = cylindrical_opening_support(wall)
    if full:
        raise ValueError('Plate-clipped window arcs require a finite cylindrical sector, not a full band.')
    frame,major,minor,support = _native_ellipse(outer,plate)
    tolerance = max(support.tolerance,_TOL)
    eps_u = 4.*tolerance/minor
    height = _height_law(cylinder,frame)
    angular = native.FirstUParameter(),native.LastUParameter()
    low,high = height.bounds_on(*angular)
    if low <= native.FirstVParameter()+tolerance or high >= native.LastVParameter()-tolerance:
        raise ValueError('The retained section must lie strictly between the sector rims.')
    raw = _kept_native_intervals(window,height,cylinder.Radius(),tolerance,angular)
    sides = tuple(_plate_sides(plate,frame,cylinder,height))
    parts = []
    for branch,(role,lo,hi) in enumerate(raw):
        owner = None
        if branch != 1:
            lo,hi,owner = _trim_outer_arc(sides,native,height,lo,hi,start=branch==0,tolerance=tolerance,eps_u=eps_u)
        elif any(side.clearance.bounds_on(lo,hi)[0] <= tolerance for side in sides):
            raise ValueError('The plate must leave both window crossings and the middle sector arc intact.')
        edge = _oriented_arc(native,height,frame,major,minor,lo,hi,tolerance)
        cut = ('start' if branch == 0 else 'end') if owner is not None else None
        parts.append(PlateBoundSectorArc(role,edge,owner,cut))
    if not any(item.plate_edge is not None for item in parts):
        raise ValueError('This mode requires the plate to trim at least one outer sector arc.')
    _verify_both_trims(parts,wall,plate,frame,major,minor,tolerance)
    return tuple(parts)
