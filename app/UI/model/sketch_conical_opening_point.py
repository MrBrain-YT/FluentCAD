"""Unique metric nearest point on a native conical side with one UV window."""
import math

import build123d as cad

from UI.model.conical_surface_offset import conical_sector
from UI.model.restore_spline_domain import _outer_only
from UI.model.sketch_conical_point_projection import ConicalPointFoot, closest_conical_point
from UI.model.sketch_cylindrical_opening_point import _native_window


CONICAL_OPENING_NAMED_CLOSEST = 'closest_conical_opening_named_point'
CONICAL_OPENING_DATUM_CLOSEST = 'closest_conical_opening_datum_point'
CONICAL_OPENING_CLOSEST_MODES = (CONICAL_OPENING_NAMED_CLOSEST, CONICAL_OPENING_DATUM_CLOSEST)
CONICAL_OPENING_CLOSEST_ARCHIVE = 824

CONICAL_TWO_OPENING_NAMED_CLOSEST = 'closest_conical_two_opening_named_point'
CONICAL_TWO_OPENING_DATUM_CLOSEST = 'closest_conical_two_opening_datum_point'
CONICAL_TWO_OPENING_CLOSEST_MODES = (CONICAL_TWO_OPENING_NAMED_CLOSEST, CONICAL_TWO_OPENING_DATUM_CLOSEST)
CONICAL_TWO_OPENING_ARCHIVE = 826

_CERTIFY_ERROR = 'Choose a conical side with one strictly internal native rectangular UV opening.'
_METRIC_TOL = 2.e-7


_TWO_CERTIFY_ERROR = 'Choose a conical side with two separate internal native rectangular UV openings.'
_MIN_SEPARATOR_MM = 1.e-5


def _conical_opening_supports(face, count, error, *, with_wires=False):
    if not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.CONE or not face.is_valid:
        raise ValueError(error)
    holes = tuple(face.inner_wires())
    if len(holes) != count:
        raise ValueError(error)
    outer = _outer_only(face)
    cone, _, radii, _, full, _ = conical_sector(outer)
    sine = math.sin(cone.SemiAngle())

    def radius_at(station):
        return cone.RefRadius() + station * sine

    evidence = [_native_window(face, outer, wire, min(radii), radius_at=radius_at,
                               certify_error=error, check_area=count == 1) for wire in holes]
    pairs = tuple(sorted(((window, wire) for (_,window),wire in zip(evidence,holes,strict=True)),
                         key=lambda item: (item[0].u0,item[0].v0,item[0].u1,item[0].v1)))
    windows = tuple(window for window,_ in pairs)
    if count == 2:
        a, b = windows
        # A positive separator in either axis suffices, regardless of the
        # relative areas. Check the periodic image too: the real 3D material
        # around the seam cannot be thinner just because it cross-wraps.
        du = max(a.u0-b.u1, b.u0-a.u1)
        if full:
            du = min(du, a.u0 + math.tau - b.u1)
        dv = max(a.v0-b.v1, b.v0-a.v1)
        if max(du * min(radii), dv) <= _MIN_SEPARATOR_MM:
            raise ValueError('The conical openings require a positive native material separator.')
        removed = math.fsum((w.u1-w.u0) * (w.v1-w.v0) * (radius_at(w.v0)+radius_at(w.v1))*.5 for w in windows)
        if not math.isclose(outer.area-face.area, removed, abs_tol=1.e-8, rel_tol=1.e-8):
            raise ValueError('The conical openings do not account for the actual removed face area.')
    return outer, evidence[0][0], cone, full, pairs if with_wires else windows


def conical_opening_support(face):
    outer, native, cone, full, (window,) = _conical_opening_supports(face, 1, _CERTIFY_ERROR)
    return outer, native, cone, full, window


def conical_two_opening_support(face):
    return _conical_opening_supports(face, 2, _TWO_CERTIFY_ERROR)


def conical_openings_with_wires(face, count):
    """Keep the original inner wire beside each independently certified UV window."""
    if type(count) is not int or count not in (1,2):
        raise ValueError('Choose one or two reviewed native conical openings.')
    return _conical_opening_supports(face,count,_CERTIFY_ERROR if count == 1 else _TWO_CERTIFY_ERROR,
                                     with_wires=True)


def _point(native, u, v):
    return cad.Vector(native.Value(u, v).Coord())


def _verify(face, source, foot):
    expected = (foot.point - source).length
    measured = face.distance_to(cad.Vertex(*source))
    residual = face.distance_to(cad.Vertex(*foot.point))
    if (not all(map(math.isfinite, (expected, measured, residual)))
            or abs(expected-measured) > _METRIC_TOL or residual > _METRIC_TOL):
        raise ValueError('Could not verify the metric foot on the original conical opening face.')
    return foot


def _role(window, u, v):
    angular = ('opening-start' if u == window.u0 else 'opening-end' if u == window.u1 else 'inside')
    generator = ('opening-first-rim' if v == window.v0 else
                 'opening-last-rim' if v == window.v1 else 'interior')
    return angular, generator


def _rim_candidates(native, window, u, x, y, z, radius, sine, cosine):
    # The best azimuth on either circular rim is u: positive radii away
    # from the apex make the radial dot product the same maximization.
    for station in (window.v0, window.v1):
        yield ConicalPointFoot(_point(native, u, station), *_role(window, u, station))
    # On each generator recompute its own orthogonal station and clamp
    # to the finite interval. Keeping v unchanged (as on a cylinder)
    # would produce a non-metric answer whenever the cone is inclined.
    for side in (window.u0, window.u1):
        radial = math.fsum((x * math.cos(side), y * math.sin(side)))
        station = min(window.v1, max(window.v0, (radial - radius) * sine + z * cosine))
        yield ConicalPointFoot(_point(native, side, station), *_role(window, side, station))


def _closest_with_openings(source, face, outer, native, cone, windows):
    """Keep the uncut optimum if it survives, otherwise compare the containing hole's rims."""
    foot = closest_conical_point(source, outer)
    if foot.role != 'inside-interior':
        return _verify(face, source, foot)
    frame = cone.Position()
    relative = source - cad.Vector(frame.Location().Coord())
    x, y, z = (relative.dot(cad.Vector(direction.Coord()))
               for direction in (frame.XDirection(), frame.YDirection(), frame.Direction()))
    u0 = native.FirstUParameter()
    u = u0 + (math.atan2(y, x) - u0) % math.tau
    slope = cone.SemiAngle()
    sine, cosine = math.sin(slope), math.cos(slope)
    radius = cone.RefRadius()
    v = (math.hypot(x, y) - radius) * sine + z * cosine
    eps_u, eps_v = 2.e-10, 2.e-9
    # Preserve rim ownership also for points whose unconstrained solution is
    # already on that rim. Snap only within numerical uncertainty and only
    # when the original BREP and its independent metric check agree.
    contained = None
    for window in windows:
        a = next((bound for bound in (window.u0, window.u1) if abs(u-bound) <= eps_u), u)
        b = next((bound for bound in (window.v0, window.v1) if abs(v-bound) <= eps_v), v)
        if window.u0 <= a <= window.u1 and window.v0 <= b <= window.v1 and not window.contains(a, b):
            boundary = _point(native, a, b)
            if (boundary - foot.point).length <= _METRIC_TOL:
                return _verify(face, source, ConicalPointFoot(boundary, *_role(window, a, b)))
        if window.contains(u, v):
            contained = window
    if contained is None:
        return _verify(face, source, foot)

    # At a proven excluded interior optimum only this hole can obstruct the
    # metric foot. The disjoint second aperture cannot cut any candidate rim.
    # Check the final distance and membership against the whole actual face.
    base = foot.point - source

    def extra_cost(candidate):
        delta = candidate.point - foot.point
        return math.fsum(d * (d + 2.*off) for d, off in zip(delta, base, strict=True))

    candidates = sorted(((extra_cost(candidate), candidate) for candidate in
                         _rim_candidates(native, contained, u, x, y, z, radius, sine, cosine)),
                        key=lambda key: key[0])
    cost, closest = candidates[0]
    epsilon = max(2.e-12, 2.e-11 * abs(cost))
    if any(other - cost <= epsilon and (candidate.point - closest.point).length > _METRIC_TOL
           for other, candidate in candidates[1:]):
        raise ValueError('Closest Point is ambiguous between distinct conical opening boundaries.')
    return _verify(face, source, closest)



def closest_conical_opening_point(source, face):
    outer, native, cone, _, window = conical_opening_support(face)
    return _closest_with_openings(source, face, outer, native, cone, (window,))


def closest_conical_two_opening_point(source, face):
    outer, native, cone, _, windows = conical_two_opening_support(face)
    return _closest_with_openings(source, face, outer, native, cone, windows)
