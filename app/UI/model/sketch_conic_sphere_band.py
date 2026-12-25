"""Directed native closest arcs on the latitude rims of a spherical patch."""
import math

import build123d as cad

from UI.model.round_surface_thicken import round_wall
from UI.model.sketch_central_conic_sphere import central_conic_arc_frame
from UI.model.sketch_conic_sphere_sector import _depth_range, _partition, _piece, _ray
from UI.model.sketch_ellipse_cylinder_closest import (
    azimuth_clamp_with_positive_depth, conic_azimuth_coverage, monotonic_azimuth, transverse_conic_coordinates,
)
from UI.model.sketch_piecewise_cylinder_closest import RoundClosestPath, RoundClosestPiece
from UI.model.sketch_trimmed_round_closest import NativeAxes, _curve_arc, _trig_extrema, _trig_zeroes, _verify_face

CONIC_SPHERE_BAND_CLOSEST = 'closest_latitude_conic_sphere'
CONIC_SPHERE_BAND_ARCHIVE = 594
SPHERE_LOWER_RIM_COVERAGE = 'closest_conic_sphere_lower_rim_coverage'
SPHERE_UPPER_RIM_COVERAGE = 'closest_conic_sphere_upper_rim_coverage'
SPHERE_FULL_RIM_COVERAGE_MODES = (SPHERE_LOWER_RIM_COVERAGE, SPHERE_UPPER_RIM_COVERAGE)
SPHERE_CONIC_RIM_COVERAGE_ARCHIVE = 635
SPHERE_SECTOR_LOWER_RIM_COVERAGE = 'closest_conic_sphere_sector_lower_rim_coverage'
SPHERE_SECTOR_UPPER_RIM_COVERAGE = 'closest_conic_sphere_sector_upper_rim_coverage'
SPHERE_SECTOR_RIM_COVERAGE_MODES = (SPHERE_SECTOR_LOWER_RIM_COVERAGE, SPHERE_SECTOR_UPPER_RIM_COVERAGE)
SPHERE_SECTOR_RIM_COVERAGE_ARCHIVE = 636
SPHERE_CONIC_RIM_COVERAGE_MODES = (*SPHERE_FULL_RIM_COVERAGE_MODES, *SPHERE_SECTOR_RIM_COVERAGE_MODES)
CONIC_SPHERE_BAND_MAX_PIECES = 9
CONIC_SPHERE_LATITUDE_ROLES = frozenset(('inside-bottom', 'inside-top'))
CONIC_SPHERE_BAND_CLOSED_ROLES = CONIC_SPHERE_LATITUDE_ROLES | {'inside-middle'}
CONIC_SPHERE_BAND_ROLES = CONIC_SPHERE_LATITUDE_ROLES | frozenset(('inside-middle', 'start-middle', 'end-middle'))
_MIN_ANGLE = 3.e-9


def _latitude_cuts(u_role, interval, chart, bounds, first, second, tol):
    a, b = interval
    u0, u1, v0, v1 = bounds
    side = None if u_role == 'inside' else chart.radial(u0 if u_role == 'start' else u1)
    if side is not None and _depth_range(side, first, second, a, b)[0] <= tol:
        raise ValueError('The conic meets a polar nearest point on the spherical side.')
    cuts = {a, b}
    z_coeff = first.dot(chart.normal), second.dot(chart.normal)
    for rim in (v0, v1):
        if abs(rim) >= math.pi/2.-_MIN_ANGLE:
            continue
        if side is None:
            coefficients = -math.sin(rim), *z_coeff
        else:
            c, s = math.cos(rim), math.sin(rim)
            coefficients = 0., c*z_coeff[0]-s*first.dot(side), c*z_coeff[1]-s*second.dot(side)
        # Equality is allowed at interval ends. Grazing events do not
        # change the choice and are merged after the midpoint classification.
        rounding = 8.*math.ulp(max(1., b))
        cuts.update(t for t in _trig_zeroes(coefficients, b) if a+rounding < t < b-rounding)
    ordered = sorted(cuts)
    for start, end in zip(ordered, ordered[1:]):
        if end-start <= _MIN_ANGLE:
            raise ValueError('Two spherical latitude transitions are too close to distinguish.')
        direction = _ray((start+end)*.5, first, second)
        z = direction.dot(chart.normal)
        depth = direction.dot(side) if side is not None else math.sqrt(max(0., 1.-z*z))
        angle = math.atan2(z, depth)
        latitude = 'bottom' if angle < v0-_MIN_ANGLE else 'top' if angle > v1+_MIN_ANGLE else 'middle'
        if u_role != 'inside' and latitude != 'middle':
            raise ValueError('The spherical closest path reaches a trim corner. Split the source before that corner.')
        yield start, end, u_role, latitude


def _parallel_piece(chart, rim, radius, tol, first, second, a, b, role):
    p, q = _ray(a, first, second), _ray(a+math.pi/2., first, second)
    cosine, sine = ((v.dot(chart.x), v.dot(chart.y)) for v in (p, q))
    trace = monotonic_azimuth((0., 0.), cosine, sine, b-a, closed=abs(b-a-math.tau) < _MIN_ANGLE)
    center = chart.center + chart.normal*(radius*math.sin(rim))
    edge = _curve_arc(center, chart.x, chart.y, radius*math.cos(rim), trace.start, trace.sweep, tol)
    return RoundClosestPiece(f'inside-{role}', (a, b), edge)


def _closest_central_on_sphere_band(edge, face):
    """Use analytics on regular trimmed spheres with at least one finite latitude."""
    chart, bounds, radius, tol, first, second, length = central_conic_arc_frame(edge, face)
    u0, u1, v0, v1 = bounds
    closed = edge.is_closed
    full_longitude = u1-u0 >= math.tau-_MIN_ANGLE
    if max(abs(v0+math.pi/2.), abs(v1-math.pi/2.)) <= _MIN_ANGLE:
        raise ValueError('Choose a spherical patch with a finite latitude rim.')
    if closed and not full_longitude:
        raise ValueError('A closed conic requires an uninterrupted longitude band.')
    angular_tolerance = max(_MIN_ANGLE, tol/radius)
    low, high = _depth_range(chart.normal, first, second, 0., length)
    if max(abs(low), abs(high)) >= 1.-angular_tolerance:
        raise ValueError('Split the conic before reaching a pole of the selected spherical sector.')
    angular = ((0., length, 'inside'),) if full_longitude else _partition(
        chart, u0, u1, first, second, length)
    segments = []
    for a, b, side in angular:
        for start, end, u_role, v_role in _latitude_cuts(side, (a, b), chart, bounds, first, second, angular_tolerance):
            role = u_role, v_role
            if segments and role == segments[-1][2:]:
                segments[-1] = segments[-1][0], end, *role
            else:
                segments.append((start, end, *role))
    if len(segments) > CONIC_SPHERE_BAND_MAX_PIECES or not any(v != 'middle' for _, _, _, v in segments):
        raise ValueError('The conic does not have a supported closest path with a latitude rim.')
    pieces = tuple(_piece(u, first, second, (a, b), chart, bounds, radius, tol) if v == 'middle'
                   else _parallel_piece(chart, v0 if v == 'bottom' else v1, radius, tol, first, second, a, b, v)
                   for a, b, u, v in segments)
    for row in pieces:
        _verify_face(row.edge, face, tol)
    # Retain the source seam even if its two adjacent arcs have the same
    # role: named pieces always start at the actual authored source vertex.
    successors = pieces[1:] + (pieces[:1] if closed else ())
    if any((left.edge.position_at(1.)-right.edge.position_at(0.)).length > 2.*tol
           for left, right in zip(pieces, successors)):
        raise ValueError('The exact spherical closest arcs do not join at the reviewed trim.')
    wire = cad.Wire(tuple(row.edge for row in pieces))
    if not wire.is_valid or wire.is_closed != closed:
        raise ValueError('The spherical closest arcs do not form the expected directed wire.')
    return RoundClosestPath(pieces)


def _squared_azimuth_radius_bounds(center, a, b, length):
    """Enclose |C + A cos(t) + B sin(t)|² analytically over the source trim."""
    def dot(p, q):
        return math.fsum(x*y for x, y in zip(p, q, strict=True))
    aa, bb = dot(a, a), dot(b, b)
    constant = dot(center, center) + (aa+bb)/2.
    terms = ((2.*dot(center, a), 2.*dot(center, b), 1.),
             ((aa-bb)/2., dot(a, b), 2.))
    # Each harmonic is bounded independently, including its stationary
    # points. Partition only to tighten the enclosure when both vary.
    power = max(1., abs(constant), *(math.hypot(c, s) for c, s, _ in terms))
    guard = 64.*math.ulp(power)
    cuts = 32 if all(math.hypot(c, s) > guard for c, s, _ in terms) else 1
    ranges = []
    for i in range(cuts):
        start, span = i*length/cuts, length/cuts
        low = high = constant
        for c, s, k in terms:
            ct, st = math.cos(k*start), math.sin(k*start)
            lower, upper = _trig_extrema((0., c*ct+s*st, -c*st+s*ct), k*span)
            low += lower
            high += upper
        ranges.append((low-guard, high+guard))
    return max(0., min(low for low, _ in ranges)), max(high for _, high in ranges)


def _certified_latitude_rim(center, a, b, length, height, axial_variation, v0, v1, radius, tolerance):
    radial_low, radial_high = _squared_azimuth_radius_bounds(center, a, b, length)
    candidate_latitudes = tuple(math.atan2(z, math.sqrt(r))
                                for r in (radial_low, radial_high)
                                for z in (height-axial_variation, height+axial_variation))
    low, high = min(candidate_latitudes), max(candidate_latitudes)
    padding = max(_MIN_ANGLE, tolerance/radius)
    if high < v0-padding and abs(v0) < math.pi/2.-padding:
        return v0, 'inside-bottom'
    elif low > v1+padding and abs(v1) < math.pi/2.-padding:
        return v1, 'inside-top'
    else:
        raise ValueError('The full conic trim is not proven to remain beyond one finite latitude rim.')


def closest_transverse_conic_on_sphere_rim(edge, face):
    """A displaced conic parallel to the equator whose entire nearest image is one rim."""
    if face.geom_type != cad.GeomType.SPHERE or edge.geom_type not in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE):
        raise ValueError('Choose a transverse conic and a native spherical latitude rim.')
    wall = round_wall(face)
    chart = NativeAxes.of(wall.adaptor.Sphere())
    u0, u1, v0, v1 = wall.limits
    radius = wall.radius
    tolerance = max(4.e-7, 3.e-9*radius)
    center, a, b, height, length, axial_variation = transverse_conic_coordinates(
        edge, chart, circle=edge.geom_type == cad.GeomType.CIRCLE)
    if abs(height) <= tolerance+axial_variation:
        raise ValueError('The displaced conic must lie above or below the equatorial plane.')
    trace = monotonic_azimuth(center, a, b, length, closed=edge.is_closed)
    if not wall.is_full:
        if edge.is_closed:
            raise ValueError('A closed conic requires an uninterrupted longitude band.')
        contained = trace.on_cylinder(u0, u1, full=False)
        if abs(trace.sweep-contained.sweep) > 8.*math.ulp(math.tau):
            raise ValueError('The conic longitude must remain inside this spherical rim.')
        trace = contained
    rim, role = _certified_latitude_rim(center, a, b, length, height, axial_variation,
                                        v0, v1, radius, tolerance)
    # For every source point, longitude already maximizes the radial dot
    # product. The remaining dot product on the meridian is maximized at
    # the certified clamp. This constructs that exact continuous locus.
    axis_point = chart.center + chart.normal*(radius*math.sin(rim))
    arc = _curve_arc(axis_point, chart.x, chart.y, radius*math.cos(rim), trace.start, trace.sweep, tolerance)
    _verify_face(arc, face, tolerance)
    for endpoint in (0., 1.):
        x, y, _ = chart.coords(edge.position_at(endpoint))
        expected = axis_point + radius*math.cos(rim)*chart.radial(math.atan2(y, x))
        if (arc.position_at(endpoint)-expected).length > tolerance:
            raise ValueError('The native rim arc does not preserve the source conic direction.')
    return RoundClosestPath((RoundClosestPiece(role, (0., length), arc),))


def closest_conic_on_sphere_band(edge, face):
    try:
        return _closest_central_on_sphere_band(edge, face)
    except ValueError as central_error:
        try:
            return closest_transverse_conic_on_sphere_rim(edge, face)
        except ValueError:
            raise central_error from None



def closest_conic_coverage_on_sphere_rim(edge, face, *, preserve_mode=None, sector=False):
    """One exact latitude arc for a transverse clamped conic with a reversing ray."""
    if face.geom_type != cad.GeomType.SPHERE or edge.geom_type not in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE):
        raise ValueError('Choose a transverse conic and a native spherical latitude rim.')
    wall = round_wall(face)
    if type(sector) is not bool:
        raise ValueError('Choose a valid spherical coverage scope.')
    if sector == wall.is_full:
        raise ValueError('Spherical sector rim coverage requires an angularly trimmed face.' if sector
                         else 'Spherical rim coverage requires an uninterrupted longitude band.')
    chart = NativeAxes.of(wall.adaptor.Sphere())
    radius = wall.radius
    u0, u1, v0, v1 = wall.limits
    tolerance = max(4.e-7, 3.e-9*radius)
    center, a, b, height, length, axial_variation = transverse_conic_coordinates(
        edge, chart, circle=edge.geom_type == cad.GeomType.CIRCLE)
    if abs(height) <= tolerance+axial_variation:
        raise ValueError('The displaced conic must lie above or below the equatorial plane.')
    if edge.distance_to(cad.Vertex(*(chart.center + chart.normal*height))) <= tolerance + axial_variation:
        raise ValueError('The conic touches the spherical polar axis. Split the source first.')
    rim, role = _certified_latitude_rim(center, a, b, length, height, axial_variation,
                                        v0, v1, radius, tolerance)
    modes = SPHERE_SECTOR_RIM_COVERAGE_MODES if sector else SPHERE_FULL_RIM_COVERAGE_MODES
    mode = modes[0 if role == 'inside-bottom' else 1]
    if preserve_mode is not None and mode != preserve_mode:
        raise ValueError('The conic no longer projects to the originally selected latitude rim.')
    trace = conic_azimuth_coverage(center, a, b, length)
    if sector:
        # A positive clamped radial dot product is no larger than the full
        # radial norm. With z's sign fixed, clamping longitude can only
        # increase |latitude|, so the already-proven rim remains optimal.
        trace, _ = azimuth_clamp_with_positive_depth(trace, u0, u1)
    rim_center = chart.center + chart.normal*(radius*math.sin(rim))
    edge = _curve_arc(rim_center, chart.x, chart.y, radius*math.cos(rim), trace.start, trace.sweep, tolerance)
    return _verify_face(edge, face, tolerance), mode
