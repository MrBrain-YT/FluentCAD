"""One exact interior cylindrical foot of a polynomial quadratic spline."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.Standard import Standard_Failure

from UI.model.cylindrical_surface_offset import cylindrical_rectangle
from UI.model.parallel_sweep_native import _convert_edge
from UI.model.sketch_piecewise_cylinder_closest import RoundClosestPath, RoundClosestPiece
from UI.model.sketch_spline_cylinder_closest import RadialSplineSpan
from UI.model.sketch_spline_polygon_closest import SPLINE_KINDS
from UI.model.sketch_trimmed_round_closest import NativeAxes, _curve_arc, _verify_face

CYLINDER_SPATIAL_SPLINE_CLOSEST = 'closest_cylinder_spatial_quadratic_spline'
CYLINDER_SPATIAL_SPLINE_ARCHIVE = 728
CYLINDER_WEIGHTED_SPATIAL_SPLINE = 'closest_cylinder_spatial_rational_quadratic_spline'
CYLINDER_WEIGHTED_SPATIAL_SPLINE_ARCHIVE = 744
CYLINDER_SPATIAL_SPLINE_INTERIOR_MODES = (CYLINDER_SPATIAL_SPLINE_CLOSEST, CYLINDER_WEIGHTED_SPATIAL_SPLINE)
CYLINDER_SPATIAL_SPLINE_CLAMP = 'closest_cylinder_spatial_quadratic_axial_clamp'
CYLINDER_SPATIAL_SPLINE_CLAMP_ARCHIVE = 729
CYLINDER_SPATIAL_SPLINE_TWO_RIMS = 'closest_cylinder_spatial_quadratic_both_axial_rims'
CYLINDER_SPATIAL_SPLINE_TWO_RIMS_ARCHIVE = 730
CYLINDER_SPATIAL_SPLINE_SIDE = 'closest_cylinder_spatial_quadratic_azimuth_clamp'
CYLINDER_SPATIAL_SPLINE_SIDE_ARCHIVE = 737
CYLINDER_SPATIAL_SPLINE_TWO_SIDES = 'closest_cylinder_spatial_quadratic_both_azimuth_sides'
CYLINDER_SPATIAL_SPLINE_TWO_SIDES_ARCHIVE = 738
CYLINDER_SPATIAL_SPLINE_SIDE_RIM = 'closest_cylinder_spatial_quadratic_azimuth_and_axial_rim'
CYLINDER_SPATIAL_SPLINE_SIDE_RIM_ARCHIVE = 739
CYLINDER_SPATIAL_SPLINE_CORNER = 'closest_cylinder_spatial_quadratic_endpoint_corner'
CYLINDER_SPATIAL_SPLINE_CORNER_ARCHIVE = 740
CYLINDER_SPATIAL_SPLINE_TWO_CORNERS = 'closest_cylinder_spatial_quadratic_both_endpoint_corners'
CYLINDER_SPATIAL_SPLINE_TWO_CORNERS_ARCHIVE = 741
CYLINDER_SPATIAL_SPLINE_CORNER_TWO_SIDES = 'closest_cylinder_spatial_quadratic_corner_and_both_azimuth_sides'
CYLINDER_SPATIAL_SPLINE_CORNER_TWO_SIDES_ARCHIVE = 742
CYLINDER_SPATIAL_SPLINE_CORNER_TWO_RIMS = 'closest_cylinder_spatial_quadratic_corner_and_both_axial_rims'
CYLINDER_SPATIAL_SPLINE_CORNER_TWO_RIMS_ARCHIVE = 743
CYLINDER_WEIGHTED_SPATIAL_CLAMP = 'closest_cylinder_spatial_rational_quadratic_axial_clamp'
CYLINDER_WEIGHTED_SPATIAL_CLAMP_ARCHIVE = 745
CYLINDER_WEIGHTED_SPATIAL_TWO_RIMS = 'closest_cylinder_spatial_rational_quadratic_both_axial_rims'
CYLINDER_WEIGHTED_SPATIAL_TWO_RIMS_ARCHIVE = 746
CYLINDER_WEIGHTED_SPATIAL_SIDE = 'closest_cylinder_spatial_rational_quadratic_azimuth_clamp'
CYLINDER_WEIGHTED_SPATIAL_SIDE_ARCHIVE = 747
CYLINDER_WEIGHTED_SPATIAL_TWO_SIDES = 'closest_cylinder_spatial_rational_quadratic_both_azimuth_sides'
CYLINDER_WEIGHTED_SPATIAL_TWO_SIDES_ARCHIVE = 748
CYLINDER_WEIGHTED_SPATIAL_SIDE_RIM = 'closest_cylinder_spatial_rational_quadratic_azimuth_and_axial_rim'
CYLINDER_WEIGHTED_SPATIAL_SIDE_RIM_ARCHIVE = 758
CYLINDER_WEIGHTED_SPATIAL_CORNER = 'closest_cylinder_spatial_rational_quadratic_endpoint_corner'
CYLINDER_WEIGHTED_SPATIAL_CORNER_ARCHIVE = 759
CYLINDER_WEIGHTED_SPATIAL_TWO_CORNERS = 'closest_cylinder_spatial_rational_quadratic_both_endpoint_corners'
CYLINDER_WEIGHTED_SPATIAL_CORNER_TWO_SIDES = 'closest_cylinder_spatial_rational_quadratic_corner_and_both_azimuth_sides'
CYLINDER_WEIGHTED_SPATIAL_CORNER_TWO_RIMS = 'closest_cylinder_spatial_rational_quadratic_corner_and_both_axial_rims'
CYLINDER_WEIGHTED_EXTENDED_CORNER_ARCHIVE = 760
CYLINDER_WEIGHTED_EXTENDED_CORNER_MODES = (
    CYLINDER_WEIGHTED_SPATIAL_TWO_CORNERS, CYLINDER_WEIGHTED_SPATIAL_CORNER_TWO_SIDES,
    CYLINDER_WEIGHTED_SPATIAL_CORNER_TWO_RIMS,
)
CYLINDER_TWO_CORNER_MODES = (CYLINDER_SPATIAL_SPLINE_TWO_CORNERS, CYLINDER_WEIGHTED_SPATIAL_TWO_CORNERS)
CYLINDER_CORNER_OPPOSITE_SIDE_MODES = (
    CYLINDER_SPATIAL_SPLINE_CORNER_TWO_SIDES, CYLINDER_WEIGHTED_SPATIAL_CORNER_TWO_SIDES,
)
CYLINDER_CORNER_OPPOSITE_RIM_MODES = (
    CYLINDER_SPATIAL_SPLINE_CORNER_TWO_RIMS, CYLINDER_WEIGHTED_SPATIAL_CORNER_TWO_RIMS,
)
CYLINDER_CORNER_MODES = (
    CYLINDER_SPATIAL_SPLINE_CORNER, CYLINDER_WEIGHTED_SPATIAL_CORNER,
    *CYLINDER_TWO_CORNER_MODES, *CYLINDER_CORNER_OPPOSITE_SIDE_MODES, *CYLINDER_CORNER_OPPOSITE_RIM_MODES,
)
CYLINDER_SPATIAL_SPLINE_MIXED_MODES = (
    CYLINDER_SPATIAL_SPLINE_CLAMP, CYLINDER_SPATIAL_SPLINE_TWO_RIMS, CYLINDER_SPATIAL_SPLINE_SIDE,
    CYLINDER_SPATIAL_SPLINE_TWO_SIDES, CYLINDER_SPATIAL_SPLINE_SIDE_RIM, *CYLINDER_CORNER_MODES,
    CYLINDER_WEIGHTED_SPATIAL_CLAMP, CYLINDER_WEIGHTED_SPATIAL_TWO_RIMS,
    CYLINDER_WEIGHTED_SPATIAL_SIDE, CYLINDER_WEIGHTED_SPATIAL_TWO_SIDES, CYLINDER_WEIGHTED_SPATIAL_SIDE_RIM,
)
CYLINDER_SPATIAL_SPLINE_SIDE_TYPES = {
    'cylinder-spatial-rail': 'BEZIER', 'cylinder-azimuth-start': 'LINE', 'cylinder-azimuth-end': 'LINE',
}
CYLINDER_SPATIAL_SPLINE_CLAMP_TYPES = {
    'cylinder-spatial-rail': 'BEZIER',
    'cylinder-upper-rim': 'CIRCLE',
    'cylinder-lower-rim': 'CIRCLE',
}
_TOL = 1.e-7


@dataclass(frozen=True)
class CylinderSpatialSpline:
    axes: NativeAxes
    radius: float
    xy: np.ndarray
    heights: np.ndarray
    denominator: np.ndarray
    axial_limits: tuple
    angular_limits: tuple


def _quadratic_power(poles):
    first, middle, last = poles
    return np.array([first, 2. * (middle - first), first - 2. * middle + last])


def _bernstein(power, degree):
    return np.array([math.fsum(float(power[k]) * math.comb(i, k) / math.comb(degree, k)
                               for k in range(min(i, len(power)-1) + 1))
                     for i in range(degree + 1)])


def _positive_radial_square(xy, radius):
    x, y = xy.T
    squared = np.convolve(x, x) + np.convolve(y, y)
    first = math.hypot(float(x[0]), float(y[0]))
    if first < 1.e-4:
        raise ValueError('The spatial spline radial certificate cannot approach the cylinder axis.')
    linear = squared[1] / (2. * first)
    quadratic = (squared[2] - linear**2) / (2. * first)
    denominator = np.array([first, linear, quadratic])
    lower = float(_bernstein(denominator, 2).min())
    if lower < 1.e-4:
        raise ValueError('The spatial spline radial certificate cannot approach the cylinder axis.')
    residual = squared - np.convolve(denominator, denominator)
    # First three coefficients determine a positive quadratic square
    # root; independently verify the whole degree-four identity. The
    # Bernstein hull of the residual bounds every parameter value.
    error = float(np.max(np.abs(_bernstein(residual, 4))))
    if (not math.isfinite(error) or error > 5.e-13
            or radius * error / lower**2 > .05 * _TOL):
        raise ValueError('The squared radial distance is not a certified positive quadratic square.')
    return denominator


def _spatial_sector(source, face):
    if (source.geom_type not in SPLINE_KINDS or not source.is_valid or source.is_closed
            or source.length <= _TOL or face.geom_type != cad.GeomType.CYLINDER):
        raise ValueError('Choose an open quadratic spline and one finite cylindrical sector.')
    cylinder, _, full, _, _ = cylindrical_rectangle(face)
    support = BRepAdaptor_Surface(face.wrapped, True)
    low, high = support.FirstUParameter(), support.LastUParameter()
    bottom, top = support.FirstVParameter(), support.LastVParameter()
    radius = cylinder.Radius()
    if (full or not all(math.isfinite(x) and abs(x) <= 1.e6 for x in (low, high, bottom, top, radius))
            or not 1.e-7 < high-low < math.pi-1.e-7 or top-bottom <= 2.*_TOL or radius <= _TOL):
        raise ValueError('Choose one finite cylindrical sector narrower than half a turn.')
    return NativeAxes.of(cylinder), radius, (low, high), (bottom, top)


def _verify_common_angular_half_turn(planar, low, high):
    middle = (low+high)*.5
    forward = math.cos(middle)*planar[:, 0] + math.sin(middle)*planar[:, 1]
    # The sector and every control share an open hemisphere. Positive
    # rational weights preserve this hull, so neither wrapping nor a tie
    # between opposite boundary generators is possible.
    if high-low >= math.pi or float(forward.min()) <= _TOL:
        raise ValueError('The source and cylinder sector must stay in one common angular half turn.')


def _spatial_certificate(source, face, *, mixed=False, angular_clamp=False):
    axes, radius, (low, high), (bottom, top) = _spatial_sector(source, face)
    spans = _convert_edge(source)
    if len(spans) != 1 or len(spans[0].poles) != 3 or any(weight != 1. for weight in spans[0].weights):
        raise ValueError('Interior spatial cylinder projection needs one polynomial quadratic spline span.')
    poles = np.array([axes.coords(point) for point in spans[0].poles])
    if not np.isfinite(poles).all() or np.max(np.abs(poles)) > 1.e6:
        raise ValueError('The spatial spline has coordinates outside the certified range.')
    heights = poles[:, 2]
    dz = float(heights[-1] - heights[0])
    if abs(dz) <= _TOL or np.any(np.diff(heights) * dz < 0.):
        raise ValueError('The spline heights must keep one directed order.')
    if not mixed and (heights.min() <= bottom+_TOL or heights.max() >= top-_TOL):
        raise ValueError('The spline heights must stay strictly inside both rims and keep one directed order.')
    planar = poles[:, :2]

    def left(angle):
        return math.cos(angle) * planar[:, 1] - math.sin(angle) * planar[:, 0]

    if angular_clamp:
        _verify_common_angular_half_turn(planar, low, high)
    else:
        # Legacy exact modes do not clamp an azimuth boundary.
        if not (np.all(left(low) > _TOL) and np.all(left(high) < -_TOL)):
            raise ValueError('The spatial spline must stay strictly between both sector sides.')
        _, excursion = RadialSplineSpan(planar, np.ones(3), 0.).angular_certificate()
        if abs(excursion) * radius <= _TOL:
            raise ValueError('Use the native meridian projection for a spline on a single radial plane.')
    xy = _quadratic_power(planar / np.max(np.abs(planar)))
    denominator = _positive_radial_square(xy, radius)
    return CylinderSpatialSpline(axes, radius, xy, _quadratic_power(heights), denominator,
                                 (bottom, top), (low, high))


def matches_cylinder_spatial_spline(source, face):
    try:
        _spatial_certificate(source, face)
    except (ValueError, RuntimeError, Standard_Failure):
        return False
    return True


def _restrict_power(coefficients, domain):
    start, end = domain
    span = end-start
    return np.array([math.fsum(float(coefficients[j]) * math.comb(j, k) * start**(j-k) * span**k
                               for j in range(k, len(coefficients))) for k in range(len(coefficients))])


def _native_rational_rail(proof, domain):
    frame, radius = proof.axes, proof.radius
    # The angle is that of (x,y) and nearest z is unchanged on this piece.
    # Restrict homogeneous polynomials before converting to poles so the
    # split uses the source parameter, not a fraction of 3D arc length.
    x, y = (_restrict_power(radius*a, domain) for a in proof.xy.T)
    z = _restrict_power(np.convolve(proof.heights, proof.denominator), domain)
    d = _restrict_power(proof.denominator, domain)
    degree = 4
    if abs(z[-1]) <= 1.e-14:
        degree = 3
        z = z[:-1]
    weights = _bernstein(d, degree)
    if not np.isfinite(weights).all() or weights.min() <= 0.:
        raise ValueError('Could not retain the positive weights of the spatial cylindrical rail.')
    coordinates = np.column_stack((_bernstein(x, degree), _bernstein(y, degree), _bernstein(z, degree)))
    poles = tuple(frame.center + frame.x*float(x) + frame.y*float(y) + frame.normal*float(h)
                  for x, y, h in coordinates / weights[:, None])
    result = cad.Edge.make_bezier(*poles, weights=list(weights / weights.max()))
    if (result.geom_type != cad.GeomType.BEZIER or not result.is_valid or result.is_closed
            or result.length <= _TOL):
        raise ValueError('Could not retain the open native rational cylindrical rail.')
    return result


def _axial_joint(height, first, last, level):
    if (first-level)*(last-level) >= 0.:
        raise ValueError('The axial crossing must be strictly bracketed.')
    # The control-height certificate proves a single crossing for this
    # height. Check both its parameter and residual deterministically.
    increasing = last > first
    lo, hi = 0., 1.
    for _ in range(60):
        middle = (lo+hi)*.5
        if (height(middle) < level) == increasing:
            lo = middle
        else:
            hi = middle
    joint = (lo+hi)*.5
    if not 1.e-7 < joint < 1.-1.e-7 or abs(height(joint)-level) > .05*_TOL:
        raise ValueError('Could not certify a nondegenerate axial cylinder crossing.')
    return joint


def _axial_partition(proof, *, two_rims=False, height_at=None):
    bottom, top = proof.axial_limits

    def height(u):
        return (height_at(u) if height_at is not None
                else float(np.polynomial.polynomial.polyval(u, proof.heights)))

    def role(z):
        if z < bottom-_TOL:
            return 'cylinder-lower-rim', bottom
        if z > top+_TOL:
            return 'cylinder-upper-rim', top
        if bottom+_TOL < z < top-_TOL:
            return 'cylinder-spatial-rail', None
        raise ValueError('A source endpoint is too close to a cylindrical axial rim.')

    first, last = height(0.), height(1.)
    roles = (role(first), role(last))
    if two_rims:
        if {rim for _, rim in roles} != {bottom, top}:
            raise ValueError('The exact spatial spline must cross both opposite axial cylinder rims.')
        first_joint, last_joint = (_axial_joint(height, first, last, rim) for _, rim in roles)
        if last_joint - first_joint <= 1.e-7:
            raise ValueError('The two cylindrical rim crossings must stay distinct and directed.')
        roles = (roles[0], ('cylinder-spatial-rail', None), roles[1])
        domains = ((0., first_joint), (first_joint, last_joint), (last_joint, 1.))
    else:
        if sum(rim is None for _, rim in roles) != 1:
            raise ValueError('The spatial spline must cross exactly one axial cylinder rim.')
        level = next(rim for _, rim in roles if rim is not None)
        joint = _axial_joint(height, first, last, level)
        domains = ((0., joint), (joint, 1.))
    return tuple((label, rim, domain) for (label, rim), domain in zip(roles, domains, strict=True))


def matches_cylinder_spatial_clamp(source, face, *, two_rims=False):
    try:
        _axial_partition(_spatial_certificate(source, face, mixed=True), two_rims=two_rims)
    except (ValueError, RuntimeError, Standard_Failure):
        return False
    return True


def nearest_spatial_spline_with_rim(source, face, *, two_rims=False):
    """Emit the exact directed rational rail and its adjacent circular rims."""
    try:
        proof = _spatial_certificate(source, face, mixed=True)
        frame, radius = proof.axes, proof.radius
        pieces = []

        def angle(u):
            x, y = np.polynomial.polynomial.polyval(u, proof.xy)
            return math.atan2(y, x)

        for role, rim, interval in _axial_partition(proof, two_rims=two_rims):
            if rim is None:
                edge = _native_rational_rail(proof, interval)
            else:
                start, stop = map(angle, interval)
                sweep = math.remainder(stop-start, math.tau)
                if abs(sweep)*radius <= _TOL:
                    raise ValueError('The closest cylindrical rim arc has collapsed.')
                edge = _curve_arc(frame.center + frame.normal*rim, frame.x, frame.y, radius,
                                  start, sweep, _TOL)
            for u, station in zip(interval, (0., 1.), strict=True):
                z = float(np.polynomial.polynomial.polyval(u, proof.heights))
                h = min(proof.axial_limits[1], max(proof.axial_limits[0], z))
                expected = frame.center + frame.radial(angle(u))*radius + frame.normal*h
                if (edge.position_at(station)-expected).length > _TOL:
                    raise ValueError('The cylindrical rail or rim did not retain its directed endpoints.')
            pieces.append(RoundClosestPiece(role, interval, _verify_face(edge, face, _TOL)))
        if any((left.edge.position_at(1.)-right.edge.position_at(0.)).length > _TOL
               for left, right in zip(pieces, pieces[1:])):
            raise ValueError('The cylindrical spatial rail and rim did not join at the exact trim.')
        return RoundClosestPath(tuple(pieces))
    except Standard_Failure as exc:
        raise ValueError('Could not construct the exact cylindrical rail and rim.') from exc


def _azimuth_partition(proof, *, two_sides=False):
    low, high = proof.angular_limits
    mid = (low+high)*.5
    x, y = proof.xy.T
    # Positive radius was certified before this step. The Bernstein hull
    # of x y' - y x' proves one strictly oriented azimuth throughout.
    determinant = (x[0]*y[1]-y[0]*x[1], 2.*(x[0]*y[2]-y[0]*x[2]), x[1]*y[2]-y[1]*x[2])
    coefficients = _bernstein(determinant, 2)
    increasing = float(coefficients.min()) > 1.e-10
    if not increasing and float(coefficients.max()) >= -1.e-10:
        raise ValueError('The spatial spline must keep a strictly directed cylinder azimuth.')

    def angle(u):
        a, b = np.polynomial.polynomial.polyval(u, proof.xy)
        return mid + math.remainder(math.atan2(b, a)-mid, math.tau)

    def role(theta):
        gap = _TOL / proof.radius
        if theta < low-gap:
            return 'cylinder-azimuth-start', low
        if theta > high+gap:
            return 'cylinder-azimuth-end', high
        if low+gap < theta < high-gap:
            return 'cylinder-spatial-rail', None
        raise ValueError('A source endpoint is too close to a cylindrical angular side.')

    def crossing(boundary):
        a, b = 0., 1.
        for _ in range(60):
            station = (a+b)*.5
            if (angle(station) < boundary) == increasing:
                a = station
            else:
                b = station
        joint = (a+b)*.5
        if not 1.e-7 < joint < 1.-1.e-7 or abs(angle(joint)-boundary)*proof.radius > .05*_TOL:
            raise ValueError('Could not certify a nondegenerate angular cylinder crossing.')
        return joint

    ends = tuple(map(role, map(angle, (0., 1.))))
    if two_sides:
        if {value for _, value in ends} != {low, high}:
            raise ValueError('The spatial spline must cross both opposite angular cylinder sides.')
        enter, leave = (crossing(value) for _, value in ends)
        if leave-enter <= 1.e-7:
            raise ValueError('The angular cylinder crossings must stay distinct and directed.')
        roles = (ends[0], ('cylinder-spatial-rail', None), ends[1])
        domains = ((0., enter), (enter, leave), (leave, 1.))
    else:
        if sum(value is None for _, value in ends) != 1:
            raise ValueError('The spatial spline must cross exactly one angular cylinder side.')
        joint = crossing(next(value for _, value in ends if value is not None))
        roles, domains = ends, ((0., joint), (joint, 1.))
    return angle, tuple((name, value, interval) for (name, value), interval in
                        zip(roles, domains, strict=True))


def matches_cylinder_spatial_side(source, face, *, two_sides=False):
    try:
        _azimuth_partition(_spatial_certificate(source, face, angular_clamp=True), two_sides=two_sides)
    except (ValueError, RuntimeError, Standard_Failure):
        return False
    return True


def nearest_spatial_spline_with_side(source, face, *, two_sides=False):
    """Emit the exact rational rail and reviewed finite axial generators."""
    try:
        proof = _spatial_certificate(source, face, angular_clamp=True)
        return _path_with_angular_side(
            proof, face, _native_rational_rail,
            lambda u: float(np.polynomial.polynomial.polyval(u, proof.heights)), two_sides=two_sides,
        )
    except Standard_Failure as exc:
        raise ValueError('Could not construct the exact cylindrical rail and angular side.') from exc


def _path_with_angular_side(proof, face, native_rail, height_at, *, two_sides=False):
    angle, partition = _azimuth_partition(proof, two_sides=two_sides)
    frame, radius = proof.axes, proof.radius
    low, high = proof.angular_limits
    pieces = []

    def foot(u):
        theta = min(high, max(low, angle(u)))
        height = height_at(u)
        return frame.center + frame.radial(theta)*radius + frame.normal*height

    for name, boundary, interval in partition:
        ends = tuple(map(foot, interval))
        edge = (native_rail(proof, interval) if boundary is None
                else cad.Edge.make_line(*ends))
        if (edge.length <= _TOL or not edge.is_valid or any(
                (edge.position_at(t)-expected).length > _TOL
                for t, expected in zip((0., 1.), ends, strict=True))):
            raise ValueError('The rail and angular cylinder side did not retain their directed endpoints.')
        pieces.append(RoundClosestPiece(name, interval, _verify_face(edge, face, _TOL)))
    if any((left.edge.position_at(1.)-right.edge.position_at(0.)).length > _TOL
           for left, right in zip(pieces, pieces[1:])):
        raise ValueError('The rail and angular cylinder side did not join at the exact trim.')
    return RoundClosestPath(tuple(pieces))


def _opposite_side_rim_partition(proof, *, height_at=None):
    angle, side_parts = _azimuth_partition(proof)
    axial_parts = _axial_partition(proof, height_at=height_at)
    if (side_parts[0][1] is None) == (axial_parts[0][1] is None):
        raise ValueError('The angular side and axial rim must clamp opposite ends of the spatial spline.')
    side_index = 0 if side_parts[0][1] is not None else 1
    rim_index = 1-side_index
    side = (*side_parts[side_index], 'side')
    rim = (*axial_parts[rim_index], 'rim')
    first, last = (side, rim) if side_index == 0 else (rim, side)
    enter, leave = first[2][1], last[2][0]
    # The independent directed certificates pin one crossing of each
    # boundary. Only separated stations can give a true interior rail;
    # reject overlaps rather than silently discarding a collapsed corner.
    if leave-enter <= 1.e-7:
        raise ValueError('The angular side and axial rim must leave a finite interior rail between them.')
    return angle, (first, ('cylinder-spatial-rail', None, (enter, leave), 'rail'), last)


def matches_cylinder_spatial_side_rim(source, face):
    try:
        _opposite_side_rim_partition(_spatial_certificate(source, face, mixed=True, angular_clamp=True))
    except (ValueError, RuntimeError, Standard_Failure):
        return False
    return True


def _native_spatial_mixed_path(proof, angle, partition, face, *, height_at=None,
                               rail_builder=_native_rational_rail):
    frame, radius = proof.axes, proof.radius
    low, high = proof.angular_limits
    bottom, top = proof.axial_limits
    pieces = []

    def foot(u):
        yaw = min(high, max(low, angle(u)))
        raw_height = (np.polynomial.polynomial.polyval(u, proof.heights) if height_at is None else height_at(u))
        h = min(top, max(bottom, float(raw_height)))
        return frame.center + frame.radial(yaw)*radius + frame.normal*h

    for name, boundary, interval, kind in partition:
        ends = tuple(map(foot, interval))
        if kind == 'side':
            edge = cad.Edge.make_line(*ends)
        elif kind == 'rim':
            start, stop = map(angle, interval)
            sweep = stop-start
            if abs(sweep)*radius <= _TOL:
                raise ValueError('The closest cylindrical rim arc has collapsed.')
            edge = _curve_arc(frame.center + frame.normal*boundary, frame.x, frame.y, radius,
                              start, sweep, _TOL)
        else:
            edge = rail_builder(proof, interval)
        if (not edge.is_valid or edge.length <= _TOL or any(
                (edge.position_at(t)-expected).length > _TOL
                for t, expected in zip((0., 1.), ends, strict=True))):
            raise ValueError('The angular side, rail and rim did not retain their directed endpoints.')
        pieces.append(RoundClosestPiece(name, interval, _verify_face(edge, face, _TOL)))
    if any((left.edge.position_at(1.)-right.edge.position_at(0.)).length > _TOL
           for left, right in zip(pieces, pieces[1:])):
        raise ValueError('The angular side, rail and rim did not join at both exact trims.')
    return RoundClosestPath(tuple(pieces))


def nearest_spatial_spline_with_side_rim(source, face):
    """Emit a native generator, rail and axial-rim arc in the source order."""
    try:
        proof = _spatial_certificate(source, face, mixed=True, angular_clamp=True)
        angle, partition = _opposite_side_rim_partition(proof)
        return _native_spatial_mixed_path(proof, angle, partition, face)
    except Standard_Failure as exc:
        raise ValueError('Could not construct the exact angular side, cylindrical rail and axial rim.') from exc


@dataclass(frozen=True)
class CylinderSpatialCorner:
    path: RoundClosestPath
    plateau: tuple
    corner: tuple


def _corner_owner(side, rim):
    corner_side = 'start' if side == 'cylinder-azimuth-start' else 'end'
    corner_rim = 'bottom' if rim == 'cylinder-lower-rim' else 'top'
    return f'{corner_side}-{corner_rim}'


def _one_corner_partition(proof, *, height_at=None):
    angle, angular = _azimuth_partition(proof)
    axial = _axial_partition(proof, height_at=height_at)
    end = 0 if angular[0][1] is not None else 1
    if (axial[0][1] is not None) != (end == 0):
        raise ValueError('The angular side and axial rim must clamp the same endpoint for a cylinder corner.')
    side, rim = (*angular[end], 'side'), (*axial[end], 'rim')
    crossings = side[2][1-end], rim[2][1-end]
    first, last = sorted(crossings)
    if last-first <= 1.e-7:
        raise ValueError('The cylinder corner needs two distinct departures from its side and rim.')
    # The joint affecting the image first does not determine the corner
    # position: both coordinates are fixed over a nonzero source interval.
    boundary = (side if crossings[0] > crossings[1] else rim) if end == 0 else (
        side if crossings[0] < crossings[1] else rim)
    transition = (boundary[0], boundary[1], (first, last), boundary[3])
    rail = ('cylinder-spatial-rail', None, (last, 1.) if end == 0 else (0., first), 'rail')
    plateau = (0., first) if end == 0 else (last, 1.)
    corner = (0 if end == 0 else 2, _corner_owner(side[0], rim[0]))
    return angle, (transition, rail) if end == 0 else (rail, transition), plateau, corner


def matches_cylinder_spatial_corner(source, face):
    try:
        _one_corner_partition(_spatial_certificate(source, face, mixed=True, angular_clamp=True))
    except (ValueError, RuntimeError, Standard_Failure):
        return False
    return True


def nearest_spatial_spline_with_corner(source, face):
    """Record the stationary parameter interval without adding a degenerate edge."""
    try:
        proof = _spatial_certificate(source, face, mixed=True, angular_clamp=True)
        angle, partition, plateau, corner = _one_corner_partition(proof)
        path = _native_spatial_mixed_path(proof, angle, partition, face)
        return CylinderSpatialCorner(path, plateau, corner)
    except Standard_Failure as exc:
        raise ValueError('Could not construct the exact spatial spline at the cylinder corner.') from exc


@dataclass(frozen=True)
class CylinderSpatialCornerPair:
    path: RoundClosestPath
    plateaus: tuple
    corners: tuple


def _two_corner_partition(proof, *, height_at=None):
    angle, angular = _azimuth_partition(proof, two_sides=True)
    axial = _axial_partition(proof, two_rims=True, height_at=height_at)
    launch = [(*angular[0], 'side'), (*axial[0], 'rim')]
    land = [(*angular[-1], 'side'), (*axial[-1], 'rim')]
    launch.sort(key=lambda member: member[2][1])
    land.sort(key=lambda member: member[2][0])
    a, b = (member[2][1] for member in launch)
    c, d = (member[2][0] for member in land)
    stations = (0., a, b, c, d, 1.)
    if any(stop-start <= 1.e-7 for start, stop in zip(stations, stations[1:])):
        raise ValueError('Both cylinder corners need separate boundary pieces and a finite interior rail.')
    leading = (launch[1][0], launch[1][1], (a, b), launch[1][3])
    trailing = (land[0][0], land[0][1], (c, d), land[0][3])
    plateaus = ((0., a), (d, 1.))
    corners = ((0, _corner_owner(angular[0][0], axial[0][0])),
               (3, _corner_owner(angular[-1][0], axial[-1][0])))
    return angle, (leading, ('cylinder-spatial-rail', None, (b, c), 'rail'), trailing), plateaus, corners


def matches_cylinder_spatial_two_corners(source, face):
    try:
        _two_corner_partition(_spatial_certificate(source, face, mixed=True, angular_clamp=True))
    except (ValueError, RuntimeError, Standard_Failure):
        return False
    return True


def nearest_spatial_spline_with_two_corners(source, face):
    """Keep both stationary endpoints and only three positive-length edges."""
    try:
        proof = _spatial_certificate(source, face, mixed=True, angular_clamp=True)
        angle, partition, plateaus, corners = _two_corner_partition(proof)
        path = _native_spatial_mixed_path(proof, angle, partition, face)
        return CylinderSpatialCornerPair(path, plateaus, corners)
    except Standard_Failure as exc:
        raise ValueError('Could not construct the exact spatial spline at both cylinder corners.') from exc


def _corner_and_opposite_partition(proof, *, opposite_rim=False, height_at=None):
    angle, angular = _azimuth_partition(proof, two_sides=not opposite_rim)
    axial = _axial_partition(proof, two_rims=opposite_rim, height_at=height_at)
    if opposite_rim:
        leading = angular[0][1] is not None
        corner_side = angular[0 if leading else -1]
        rim, opposite = (axial[0], axial[-1]) if leading else (axial[-1], axial[0])
    else:
        leading = axial[0][1] is not None
        corner_side, opposite = (angular[0], angular[-1]) if leading else (angular[-1], angular[0])
        rim = axial[0] if leading else axial[-1]
    opposite_kind = 'rim' if opposite_rim else 'side'
    all_boundaries = ((*corner_side, 'side'), (*rim, 'rim'))
    index = 1 if leading else 0
    early, late = sorted(all_boundaries, key=lambda member: member[2][index])
    a, b = early[2][index], late[2][index]
    other = opposite[2][1-index]

    if leading:
        stations = (0., a, b, other, 1.)
        plateau = (0., a)
        boundary = (late[0], late[1], (a, b), late[3])
        rail = ('cylinder-spatial-rail', None, (b, other), 'rail')
        partition = (boundary, rail, (*opposite, opposite_kind))
    else:
        stations = (0., other, a, b, 1.)
        plateau = (b, 1.)
        boundary = (early[0], early[1], (a, b), early[3])
        rail = ('cylinder-spatial-rail', None, (other, a), 'rail')
        partition = ((*opposite, opposite_kind), rail, boundary)
    if any(stop-start <= 1.e-7 for start, stop in zip(stations, stations[1:])):
        raise ValueError('The corner and opposite axial rim need separate boundaries and a finite interior rail.'
                         if opposite_rim else
                         'The corner and opposite angular side need separate boundaries and a finite interior rail.')
    return angle, partition, plateau, (0 if leading else 3, _corner_owner(corner_side[0], rim[0]))


def _matches_corner_and_opposite(source, face, *, opposite_rim=False):
    try:
        proof = _spatial_certificate(source, face, mixed=True, angular_clamp=True)
        _corner_and_opposite_partition(proof, opposite_rim=opposite_rim)
    except (ValueError, RuntimeError, Standard_Failure):
        return False
    return True


def matches_cylinder_spatial_corner_two_sides(source, face):
    return _matches_corner_and_opposite(source, face)


def matches_cylinder_spatial_corner_two_rims(source, face):
    return _matches_corner_and_opposite(source, face, opposite_rim=True)


def _nearest_corner_and_opposite(source, face, *, opposite_rim=False):
    try:
        proof = _spatial_certificate(source, face, mixed=True, angular_clamp=True)
        angle, partition, plateau, corner = _corner_and_opposite_partition(proof, opposite_rim=opposite_rim)
        return CylinderSpatialCorner(_native_spatial_mixed_path(proof, angle, partition, face), plateau, corner)
    except Standard_Failure as exc:
        raise ValueError('Could not construct the exact cylindrical corner and opposite axial rim.'
                         if opposite_rim else
                         'Could not construct the exact cylindrical corner and opposite angular side.') from exc


def nearest_spatial_spline_with_corner_two_sides(source, face):
    """Keep one stationary endpoint and the opposite finite angular side."""
    return _nearest_corner_and_opposite(source, face)


def nearest_spatial_spline_with_corner_two_rims(source, face):
    """Keep one stationary endpoint and the opposite finite axial rim."""
    return _nearest_corner_and_opposite(source, face, opposite_rim=True)


def nearest_spatial_spline_on_cylinder(source, face):
    """Emit the exact rational Bezier, not a sampled approximation to a rail."""
    try:
        proof = _spatial_certificate(source, face)
        frame, radius = proof.axes, proof.radius
        result = _native_rational_rail(proof, (0., 1.))
        for station in (0., 1.):
            a, b, height = frame.coords(source.position_at(station))
            expected = frame.center + (frame.x*a+frame.y*b).normalized()*radius + frame.normal*height
            if (result.position_at(station)-expected).length > _TOL:
                raise ValueError('The spatial cylindrical rail did not keep its directed source endpoints.')
        return _verify_face(result, face, _TOL)
    except Standard_Failure as exc:
        raise ValueError('Could not construct the exact rational cylindrical rail.') from exc


@dataclass(frozen=True)
class CylinderWeightedSpatialSpline:
    axes: NativeAxes
    radius: float
    xy: np.ndarray
    heights: np.ndarray
    weights: np.ndarray
    radial: np.ndarray
    axial_limits: tuple
    angular_limits: tuple


def _directed_ratio(a, b):
    # Derivative numerator of b/a, with the cubic terms cancelling.
    control = _bernstein((a[0]*b[1]-b[0]*a[1], 2.*(a[0]*b[2]-b[0]*a[2]),
                          a[1]*b[2]-b[1]*a[2]), 2)
    return bool(float(control.min()) > 1.e-10 or float(control.max()) < -1.e-10)


def weighted_spatial_spline_certificate(source, face, *, axial_clamp=False, angular_clamp=False):
    axes, radius, (low, high), (bottom, top) = _spatial_sector(source, face)
    spans = _convert_edge(source)
    if len(spans) != 1 or len(spans[0].poles) != 3:
        raise ValueError('Weighted spatial cylinder projection needs one rational quadratic span.')
    weights = np.asarray(spans[0].weights, dtype=float)
    if (len(weights) != 3 or not np.isfinite(weights).all() or float(weights.max()) <= 0.):
        raise ValueError('The weighted spatial spline must have bounded positive non-uniform weights.')
    weights = weights/weights.max()
    if float(weights.min()) < 1.e-4 or float(np.ptp(weights)) <= 1.e-9:
        raise ValueError('The weighted spatial spline must have bounded positive non-uniform weights.')
    controls = np.asarray([axes.coords(point) for point in spans[0].poles], dtype=float)
    if not np.isfinite(controls).all() or np.max(np.abs(controls)) > 1.e6:
        raise ValueError('The spatial spline has coordinates outside the certified range.')
    heights = controls[:, 2]
    if not axial_clamp and (float(heights.min()) <= bottom+_TOL or float(heights.max()) >= top-_TOL):
        raise ValueError('The weighted spatial spline must stay strictly inside both axial cylinder rims.')
    planar = controls[:, :2]

    def left(theta):
        return math.cos(theta)*planar[:, 1] - math.sin(theta)*planar[:, 0]

    if angular_clamp:
        _verify_common_angular_half_turn(planar, low, high)
    elif not (np.all(left(low) > _TOL) and np.all(left(high) < -_TOL)):
        raise ValueError('The spatial spline must stay strictly between both sector sides.')
    planar = planar*weights[:, None]
    xy = _quadratic_power(planar / np.max(np.abs(planar)))
    if not _directed_ratio(*xy.T):
        raise ValueError('The spatial spline must keep a strictly directed cylinder azimuth.')
    radial = _positive_radial_square(xy, radius)
    w = _quadratic_power(weights)
    if not _directed_ratio(w, _quadratic_power((heights-heights[0])*weights)):
        raise ValueError('The weighted spatial spline heights must keep a strictly directed order.')
    return CylinderWeightedSpatialSpline(axes, radius, xy, _quadratic_power(heights*weights), w, radial,
                                         (bottom, top), (low, high))


def matches_weighted_spatial_spline(source, face):
    try:
        weighted_spatial_spline_certificate(source, face)
    except (ValueError, RuntimeError, Standard_Failure):
        return False
    return True


def _native_weighted_cylinder_rail(proof, domain=(0., 1.)):
    frame, radius = proof.axes, proof.radius
    x, y = proof.xy.T
    z, w, s = proof.heights, proof.weights, proof.radial
    # r X/S, r Y/S and Z/W share the positive product S W.
    # Since both factors have positive Bernstein hulls, the product does too.
    def restricted_bernstein(coefficient):
        if domain != (0., 1.):
            coefficient = _restrict_power(coefficient, domain)
        return _bernstein(coefficient, 4)

    denominator = restricted_bernstein(np.convolve(s, w))
    if not np.isfinite(denominator).all() or float(denominator.min()) <= 0.:
        raise ValueError('Could not retain the positive weights of the spatial cylindrical rail.')
    coordinates = np.column_stack(tuple(restricted_bernstein(coefficient) for coefficient in (
        radius*np.convolve(x, w), radius*np.convolve(y, w), np.convolve(z, s),
    )))
    poles = tuple(frame.center + frame.x*float(a) + frame.y*float(b) + frame.normal*float(h)
                  for a, b, h in coordinates / denominator[:, None])
    edge = cad.Edge.make_bezier(*poles, weights=list(denominator / denominator.max()))
    if edge.geom_type != cad.GeomType.BEZIER or edge.is_closed or not edge.is_valid or edge.length <= _TOL:
        raise ValueError('Could not retain the open native rational cylindrical rail.')
    return edge


def nearest_weighted_spatial_spline_on_cylinder(source, face):
    """Emit the exact homogeneous rail, without sampling or fitting."""
    try:
        proof = weighted_spatial_spline_certificate(source, face)
        frame, radius = proof.axes, proof.radius
        edge = _native_weighted_cylinder_rail(proof)
        for t in (0., 1.):
            a, b, h = frame.coords(source.position_at(t))
            expected = frame.center + (frame.x*a+frame.y*b).normalized()*radius + frame.normal*h
            if (edge.position_at(t)-expected).length > _TOL:
                raise ValueError('The spatial cylindrical rail did not keep its directed source endpoints.')
        return _verify_face(edge, face, _TOL)
    except Standard_Failure as exc:
        raise ValueError('Could not construct the exact weighted cylindrical rail.') from exc


def _weighted_height(proof, u):
    z = np.polynomial.polynomial.polyval(u, proof.heights)
    w = np.polynomial.polynomial.polyval(u, proof.weights)
    return float(z/w)


def _weighted_axial_partition(proof, *, two_rims=False):
    return _axial_partition(proof, two_rims=two_rims, height_at=lambda u: _weighted_height(proof, u))


def matches_weighted_spatial_clamp(source, face, *, two_rims=False):
    try:
        proof = weighted_spatial_spline_certificate(source, face, axial_clamp=True)
        _weighted_axial_partition(proof, two_rims=two_rims)
    except (ValueError, RuntimeError, Standard_Failure):
        return False
    return True


def nearest_weighted_spatial_spline_with_rim(source, face, *, two_rims=False):
    """Emit one restricted homogeneous rail and its exact owned rim arcs."""
    try:
        proof = weighted_spatial_spline_certificate(source, face, axial_clamp=True)
        frame, radius = proof.axes, proof.radius
        bottom, top = proof.axial_limits
        pieces = []

        def angle(u):
            x, y = np.polynomial.polynomial.polyval(u, proof.xy)
            return math.atan2(y, x)

        for role, rim, domain in _weighted_axial_partition(proof, two_rims=two_rims):
            if rim is None:
                edge = _native_weighted_cylinder_rail(proof, domain)
            else:
                start, stop = map(angle, domain)
                sweep = math.remainder(stop-start, math.tau)
                if abs(sweep)*radius <= _TOL:
                    raise ValueError('The closest cylindrical rim arc has collapsed.')
                edge = _curve_arc(frame.center + frame.normal*rim, frame.x, frame.y, radius,
                                  start, sweep, _TOL)
            for u, station in zip(domain, (0., 1.), strict=True):
                height = min(top, max(bottom, _weighted_height(proof, u)))
                expected = frame.center + frame.radial(angle(u))*radius + frame.normal*height
                if (edge.position_at(station)-expected).length > _TOL:
                    raise ValueError('The weighted cylindrical rail and rim did not retain their directed endpoints.')
            pieces.append(RoundClosestPiece(role, domain, _verify_face(edge, face, _TOL)))
        if any((left.edge.position_at(1.)-right.edge.position_at(0.)).length > _TOL
               for left, right in zip(pieces, pieces[1:])):
            raise ValueError('The weighted cylindrical rail and rim did not join at the exact trim.')
        return RoundClosestPath(tuple(pieces))
    except Standard_Failure as exc:
        raise ValueError('Could not construct the exact weighted cylindrical rail and rim.') from exc

def matches_weighted_spatial_side(source, face, *, two_sides=False):
    try:
        proof = weighted_spatial_spline_certificate(source, face, angular_clamp=True)
        _azimuth_partition(proof, two_sides=two_sides)
    except (ValueError, RuntimeError, Standard_Failure):
        return False
    return True


def nearest_weighted_spatial_spline_with_side(source, face, *, two_sides=False):
    """Emit the restricted homogeneous rail and one or both owned axial generators."""
    try:
        proof = weighted_spatial_spline_certificate(source, face, angular_clamp=True)
        return _path_with_angular_side(proof, face, _native_weighted_cylinder_rail,
                                       lambda u: _weighted_height(proof, u), two_sides=two_sides)
    except Standard_Failure as exc:
        raise ValueError('Could not construct the exact weighted cylindrical rail and angular side.') from exc


def _weighted_opposite_side_rim(source, face):
    proof = weighted_spatial_spline_certificate(source, face, axial_clamp=True, angular_clamp=True)

    def height_at(parameter):
        return _weighted_height(proof, parameter)

    angle, partition = _opposite_side_rim_partition(proof, height_at=height_at)
    return proof, angle, partition, height_at


def matches_weighted_spatial_side_rim(source, face):
    try:
        _weighted_opposite_side_rim(source, face)
    except (ValueError, RuntimeError, Standard_Failure):
        return False
    return True


def nearest_weighted_spatial_spline_with_side_rim(source, face):
    """Project the weighted rail between one angular boundary and the opposite axial rim."""
    try:
        proof, angle, partition, height_at = _weighted_opposite_side_rim(source, face)
        return _native_spatial_mixed_path(proof, angle, partition, face, height_at=height_at,
                                          rail_builder=_native_weighted_cylinder_rail)
    except Standard_Failure as exc:
        raise ValueError('Could not construct the exact weighted cylindrical rail between its side and rim.') from exc


def _weighted_corner(source, face):
    proof = weighted_spatial_spline_certificate(source, face, axial_clamp=True, angular_clamp=True)

    def height_at(parameter):
        return _weighted_height(proof, parameter)

    angle, partition, plateau, corner = _one_corner_partition(proof, height_at=height_at)
    return proof, angle, partition, plateau, corner, height_at


def matches_weighted_spatial_corner(source, face):
    try:
        _weighted_corner(source, face)
    except (ValueError, RuntimeError, Standard_Failure):
        return False
    return True


def nearest_weighted_spatial_spline_with_corner(source, face):
    """Return the corner interval and exact transition without a zero-length edge."""
    try:
        proof, angle, partition, plateau, corner, height_at = _weighted_corner(source, face)
        path = _native_spatial_mixed_path(proof, angle, partition, face, height_at=height_at,
                                          rail_builder=_native_weighted_cylinder_rail)
        return CylinderSpatialCorner(path, plateau, corner)
    except Standard_Failure as exc:
        raise ValueError('Could not construct the exact weighted cylindrical rail at the corner.') from exc


def _weighted_extended_corner(source, face, mode):
    if mode not in CYLINDER_WEIGHTED_EXTENDED_CORNER_MODES:
        raise ValueError('Choose a supported weighted cylindrical corner route.')
    proof = weighted_spatial_spline_certificate(source, face, axial_clamp=True, angular_clamp=True)

    def height_at(parameter):
        return _weighted_height(proof, parameter)

    details = (_two_corner_partition(proof, height_at=height_at) if mode in CYLINDER_TWO_CORNER_MODES else
               _corner_and_opposite_partition(proof, opposite_rim=mode in CYLINDER_CORNER_OPPOSITE_RIM_MODES,
                                              height_at=height_at))
    return proof, details, height_at


def weighted_extended_corner_mode(source, face):
    for mode in CYLINDER_WEIGHTED_EXTENDED_CORNER_MODES:
        try:
            _weighted_extended_corner(source, face, mode)
        except (ValueError, RuntimeError, Standard_Failure):
            continue
        return mode
    return None


def nearest_weighted_spatial_spline_with_extended_corner(source, face, mode):
    """Pin each stationary corner and the finite transition intervals beside the rail."""
    try:
        proof, (angle, partition, plateaus, corners), height_at = _weighted_extended_corner(source, face, mode)
        path = _native_spatial_mixed_path(proof, angle, partition, face, height_at=height_at,
                                          rail_builder=_native_weighted_cylinder_rail)
        kind = CylinderSpatialCornerPair if mode in CYLINDER_TWO_CORNER_MODES else CylinderSpatialCorner
        return kind(path, plateaus, corners)
    except Standard_Failure as exc:
        raise ValueError('Could not construct the exact weighted cylinder rail with its corner transitions.') from exc
