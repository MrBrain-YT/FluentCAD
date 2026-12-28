"""Exact oriented sections crossing a rectangular cylindrical window twice."""
from dataclasses import dataclass
import math

import build123d as cad

from UI.model.convex_surface_stitch import convex_planar_boundary
from UI.model.exact_cross_cylinder_section import _clip_ellipse, _ellipse_angle
from UI.model.exact_cylinder_plane_section import _native_ellipse
from UI.model.exact_elliptical_face_section import _trim_intervals, validate_ellipse_support_bounds
from UI.model.sketch_cylindrical_opening_point import cylindrical_opening_support
from UI.model.surface_body import SurfaceBody


CYLINDER_OPENING_PLANE_SECTION = 'intersection_exact_cylinder_opening_plane'
CYLINDER_OPENING_PLANE_ARCHIVE = 821
CYLINDER_SECTOR_OPENING_PLANE_SECTION = 'intersection_exact_cylinder_sector_opening_plane'
CYLINDER_SECTOR_OPENING_PLANE_ARCHIVE = 823
_CYLINDER_OPENING_PLANE_ROLES = (
    ('top-island', 'bottom-around'),
    ('bottom-island', 'top-around'),
)


def valid_cylinder_opening_plane_roles(roles, topology):
    return (isinstance(roles, list) and tuple(roles) in _CYLINDER_OPENING_PLANE_ROLES
            and topology == [{'closed': False, 'types': ['ELLIPSE']}] * 2)


def valid_cylinder_sector_opening_plane_roles(roles, topology):
    return (isinstance(roles, list)
            and tuple(roles) in (('sector-start-to-bottom', 'top-island', 'bottom-to-sector-end'),
                                 ('sector-start-to-top', 'bottom-island', 'top-to-sector-end'))
            and topology == [{'closed': False, 'types': ['ELLIPSE']}] * 3)


_LIMIT = 100_000.
_TOL = 2.e-6
_GAP_ERROR = 'The cylindrical opening must remove two separate transverse runs from the exact ellipse.'


class CylinderSectorPlateClearance(ValueError):
    """The selected plate touched or cut a previously reviewed sector arc."""

    def __init__(self):
        super().__init__('The finite planar plate must strictly contain all three retained sector arcs.')


@dataclass(frozen=True)
class CylinderOpeningSection:
    role: str
    edge: cad.Edge


def _plate_halfplanes(plate, frame):
    _, _, vertices = convex_planar_boundary(SurfaceBody(plate))
    centroid = sum(vertices, cad.Vector()) / len(vertices)
    for a, b in zip(vertices, (*vertices[1:], vertices[0]), strict=True):
        inward = frame.z_dir.cross(b - a).normalized()
        if inward.dot(centroid - a) < 0.:
            inward = -inward
        yield a, inward


def _prove_convex_plate_covers_ellipse(plate, frame, major, minor, tolerance):
    for anchor, inward in _plate_halfplanes(plate, frame):
        excursion = math.hypot(major * inward.dot(frame.x_dir), minor * inward.dot(frame.y_dir))
        if inward.dot(frame.origin - anchor) - excursion <= tolerance:
            raise ValueError('The finite planar plate must strictly contain the complete section ellipse.')


@dataclass(frozen=True)
class _NativeHeight:
    center: float
    cosine: float
    sine: float

    @property
    def amplitude(self):
        return math.hypot(self.cosine, self.sine)

    def at(self, u):
        return self.center + self.cosine * math.cos(u) + self.sine * math.sin(u)

    def bounds_on(self, u0, u1):
        """Range on the actual angular wall, including interior extrema."""
        phase = math.atan2(self.sine, self.cosine)
        critical = (u0 + (angle - u0) % math.tau for angle in (phase, phase + math.pi))
        values = (self.at(u0), self.at(u1), *(self.at(u) for u in critical if u0 < u < u1))
        return min(values), max(values)

    def transverse_roots(self, height, u0, tolerance):
        amplitude = self.amplitude
        relative = height - self.center
        if amplitude - abs(relative) <= tolerance:
            raise ValueError(_GAP_ERROR)
        phase = math.atan2(self.sine, self.cosine)
        span = math.acos(relative / amplitude)
        return tuple(u0 + (phase + d - u0) % math.tau for d in (-span, span))



def _prove_convex_plate_covers_retained_arcs(plate, frame, major, minor, windows, tolerance):
    """Minimum signed plate clearance over every native interval, not endpoint sampling."""
    for anchor, inward in _plate_halfplanes(plate, frame):
        distance = _NativeHeight(inward.dot(frame.origin - anchor),
                                 major * inward.dot(frame.x_dir), minor * inward.dot(frame.y_dir))
        for lower, upper in windows:
            clearance, _ = distance.bounds_on(lower, upper)
            if not math.isfinite(clearance) or clearance <= tolerance:
                raise CylinderSectorPlateClearance()

def _height_law(cylinder, frame):
    native = cylinder.Position()
    origin, x, y, axis = (cad.Vector(item.Coord()) for item in
                         (native.Location(), native.XDirection(), native.YDirection(), native.Direction()))
    normal = frame.z_dir
    scale = cylinder.Radius() / normal.dot(axis)
    return _NativeHeight((frame.origin - origin).dot(normal) / normal.dot(axis),
                         -scale * x.dot(normal), -scale * y.dot(normal))


def _window_crossings(window, height, radius, tolerance):
    events = sorted(
        (root, level)
        for v, level in ((window.v0, 'bottom'), (window.v1, 'top'))
        for root in height.transverse_roots(v, window.u0, tolerance)
    )
    angles = tuple(pair[0] for pair in events)
    a, b, c, d = angles
    angular_tolerance = max(tolerance / radius, tolerance / height.amplitude)
    if (min(a - window.u0, window.u1 - d, b - a, c - b, d - c) <= angular_tolerance
            or events[0][1] != events[-1][1] or events[1][1] != events[2][1]
            or events[0][1] == events[1][1]):
        raise ValueError(_GAP_ERROR)
    # Four transverse boundary crossings within the opening's angular span
    # are the only possible intersections with the removed set. Angular
    # side contacts are excluded: before the first and after the fourth
    # root the sinusoid is outside the removed axial interval.
    if (any(not window.contains((lo + hi) * .5, height.at((lo + hi) * .5)) for lo, hi in ((a, b), (c, d)))
            or window.contains((b + c) * .5, height.at((b + c) * .5))):
        raise ValueError(_GAP_ERROR)
    return angles, events[0][1], events[1][1]


def _kept_native_intervals(window, height, radius, tolerance, angular_sector=None):
    (a,b,c,d), around, island = _window_crossings(window,height,radius,tolerance)
    retained_island = (f'{island}-island', b, c)
    if angular_sector is None:
        return (retained_island, (f'{around}-around', d, a + math.tau))
    lo, hi = angular_sector
    if min(a-lo, hi-d) <= tolerance / radius:
        raise ValueError('The opening section cannot change or touch a cylindrical sector side.')
    # Both outer generators are actual boundary owners, unlike a
    # periodic seam. Never join the before/after arcs over absent material.
    return ((f'sector-start-to-{around}',lo,a), retained_island, (f'{around}-to-sector-end',d,hi))


def _oriented_arc(native, height, frame, major, minor, lo, hi, tolerance):
    def point(u):
        return cad.Vector(native.Value(u, height.at(u)).Coord())

    start = _ellipse_angle(point(lo), frame, major, minor)
    quarter = _ellipse_angle(point(lo + math.pi / 2.), frame, major, minor)
    forward = (quarter - start) % math.tau < math.pi
    end = start + (hi - lo) * (1 if forward else -1)
    lower, upper = sorted((start, end))
    edge = cad.Edge.make_ellipse(major, minor, plane=frame, start_angle=math.degrees(lower),
                                end_angle=math.degrees(upper))
    edge = edge if forward else edge.reversed()
    if (not edge.is_valid or edge.is_closed or edge.length <= tolerance
            or any((edge.position_at(fraction) - point(u)).length > tolerance for fraction, u in ((0., lo), (1., hi)))):
        raise ValueError('Could not retain an oriented native ellipse arc across the cylindrical window.')
    return edge


def exact_cylinder_opening_plane_sections(first, second):
    """The original periodic branch pair, separate from sector arcs."""
    return _exact_window_sections(first, second, sector=False)


def exact_cylinder_sector_opening_plane_sections(first, second):
    """Three exact independent branches between native angular sides and the window."""
    return _exact_window_sections(first, second, sector=True)


def _exact_window_sections(first, second, *, sector):
    if (any(not isinstance(face, cad.Face) or not face.is_valid for face in (first, second))
            or {first.geom_type, second.geom_type} != {cad.GeomType.PLANE, cad.GeomType.CYLINDER}):
        raise ValueError('Choose one cylindrical window wall and one bounded inclined planar plate.')
    wall, plate = (first, second) if first.geom_type == cad.GeomType.CYLINDER else (second, first)
    validate_ellipse_support_bounds((wall, plate), _LIMIT)
    outer, native, cylinder, full, window = cylindrical_opening_support(wall)
    if sector == full:
        raise ValueError('The three-arc split requires a finite cylindrical sector with a window.' if sector
                         else 'The split ellipse requires a complete cylindrical band around the window.')
    frame, major, minor, support = _native_ellipse(outer, plate)
    tolerance = max(_TOL, support.tolerance)
    if not sector:
        _prove_convex_plate_covers_ellipse(plate, frame, major, minor, tolerance)
    height = _height_law(cylinder, frame)
    angular = (native.FirstUParameter(), native.LastUParameter()) if sector else None
    low, high = height.bounds_on(*angular) if sector else (
        height.center-height.amplitude,height.center+height.amplitude)
    if low <= native.FirstVParameter() + tolerance or high >= native.LastVParameter() - tolerance:
        raise ValueError('The retained section must lie strictly between the sector rims.' if sector
                         else 'The section ellipse must lie strictly between the outer cylindrical rims.')
    intervals = _kept_native_intervals(window,height,cylinder.Radius(),tolerance,angular)
    result = tuple(CylinderOpeningSection(role, _oriented_arc(native, height, frame, major, minor, lo, hi, tolerance))
                   for role, lo, hi in intervals)

    # Independently clip the full exact ellipse against the actual BREP.
    # Compare canonical parameter endpoints, not just total length or a
    # finite collection of samples. Kernel seam fragments are normalized.
    whole = cad.Edge.make_ellipse(major, minor, plane=frame)
    computed = _trim_intervals([item.edge for item in result], whole, frame, major, minor, tolerance)
    wall_pieces = _clip_ellipse(whole, wall, tolerance)
    if sector:
        _prove_convex_plate_covers_retained_arcs(plate, frame, major, minor, computed, tolerance)
        # First trim by the actual cylindrical sector. Intersections of the
        # plate with the discarded part of the infinite ellipse are irrelevant.
        both = tuple(on_plate for piece in wall_pieces for on_plate in _clip_ellipse(piece, plate, tolerance))
    else:
        both = wall_pieces
    clipped = _trim_intervals(both, whole, frame, major, minor, tolerance)
    eps = tolerance / minor
    def match(a, b):
        return (abs(math.remainder(a[0] - b[0], math.tau)) <= eps
                and abs((a[1] - a[0]) - (b[1] - b[0])) <= eps)

    if (len(clipped) != len(intervals) or len(computed) != len(intervals)
            or any(sum(match(a, b) for b in clipped) != 1 for a in computed)
            or any(sum(match(a, b) for a in computed) != 1 for b in clipped)):
        raise ValueError('The three ellipse arcs could not be verified against the actual sector trim.' if sector
                         else 'The two ellipse arcs could not be verified against the original cylindrical trim.')
    return result
