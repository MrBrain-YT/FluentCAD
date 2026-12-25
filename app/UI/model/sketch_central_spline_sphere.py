"""Exact great-circle and latitude-rim Closest Point for a central spline."""
import math

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.parallel_sweep_native import _convert_edge
from UI.model.round_surface_thicken import round_wall
from UI.model.sketch_spline_cylinder_closest import RadialSplineSpan
from UI.model.sketch_spline_meridian_closest import _circular_trace
from UI.model.sketch_spline_polygon_closest import SPLINE_KINDS
from UI.model.sketch_trimmed_round_closest import (
    NativeAxes, _TOL_ANGLE, _circular_azimuth_contained, _curve_arc, _interval_contains, _trig_extrema, _verify_face,
)


CENTRAL_SPLINE_SPHERE_CLOSEST = 'closest_central_spline_sphere'
CENTRAL_SPLINE_SPHERE_ARCHIVE = 645
CENTRAL_SPLINE_SPHERE_TRIM_CLOSEST = 'closest_central_spline_sphere_trim'
CENTRAL_SPLINE_SPHERE_TRIM_ARCHIVE = 646
CENTRAL_SPLINE_SPHERE_MODES = (CENTRAL_SPLINE_SPHERE_CLOSEST, CENTRAL_SPLINE_SPHERE_TRIM_CLOSEST)
CENTRAL_SPLINE_SPHERE_UPPER_RIM = 'closest_central_spline_sphere_upper_rim'
CENTRAL_SPLINE_SPHERE_LOWER_RIM = 'closest_central_spline_sphere_lower_rim'
CENTRAL_SPLINE_SPHERE_FULL_RIM_MODES = (CENTRAL_SPLINE_SPHERE_UPPER_RIM, CENTRAL_SPLINE_SPHERE_LOWER_RIM)
CENTRAL_SPLINE_SPHERE_SECTOR_UPPER_RIM = 'closest_central_spline_sphere_sector_upper_rim'
CENTRAL_SPLINE_SPHERE_SECTOR_LOWER_RIM = 'closest_central_spline_sphere_sector_lower_rim'
CENTRAL_SPLINE_SPHERE_SECTOR_RIM_MODES = (CENTRAL_SPLINE_SPHERE_SECTOR_UPPER_RIM, CENTRAL_SPLINE_SPHERE_SECTOR_LOWER_RIM)
CENTRAL_SPLINE_SPHERE_RIM_MODES = (*CENTRAL_SPLINE_SPHERE_FULL_RIM_MODES, *CENTRAL_SPLINE_SPHERE_SECTOR_RIM_MODES)
CENTRAL_SPLINE_SPHERE_UPPER_RIM_MODES = (CENTRAL_SPLINE_SPHERE_UPPER_RIM, CENTRAL_SPLINE_SPHERE_SECTOR_UPPER_RIM)
CENTRAL_SPLINE_SPHERE_MIXED = 'closest_central_spline_sphere_mixed_latitude'
CENTRAL_SPLINE_SPHERE_MIXED_ARCHIVE = 650
CENTRAL_SPLINE_SPHERE_SECTOR_MIXED = 'closest_central_spline_sphere_sector_mixed_latitude'
CENTRAL_SPLINE_SPHERE_SECTOR_MIXED_ARCHIVE = 651
CENTRAL_SPLINE_SPHERE_MIXED_MODES = (CENTRAL_SPLINE_SPHERE_MIXED, CENTRAL_SPLINE_SPHERE_SECTOR_MIXED)
CENTRAL_SPLINE_SPHERE_MIXED_ROLES = frozenset(('inside-middle', 'inside-top', 'inside-bottom'))
CENTRAL_SPLINE_SPHERE_MIXED_MAX_PIECES = 5
CENTRAL_SPLINE_SPHERE_SECTION_MODES = (*CENTRAL_SPLINE_SPHERE_MODES, *CENTRAL_SPLINE_SPHERE_RIM_MODES,
                                      *CENTRAL_SPLINE_SPHERE_MIXED_MODES)
CENTRAL_SPLINE_SPHERE_RIM_ARCHIVE = 648
CENTRAL_SPLINE_SPHERE_SECTOR_RIM_ARCHIVE = 649
_RIM_ERROR = 'The complete spline must stay beyond the same spherical latitude rim.'
_RIM_SUPPORT_ERROR = 'Choose a regular full-longitude spherical band with a nonpolar rim.'
_SECTOR_RIM_SUPPORT_ERROR = 'Choose a regular partial-longitude spherical sector with a nonpolar rim.'
_SECTOR_RIM_BOUNDS_ERROR = 'The nearest latitude rim arc leaves the longitude bounds of the spherical sector.'

_RIM_AXIS_ERROR = 'Closest Point on the latitude rim is ambiguous where the spline reaches the sphere axis.'

_FULL_SPHERE_ERROR = 'Central spline Closest Point requires a complete spherical face.'
_TRIMMED_SPHERE_ERROR = 'This central spline projection requires a regular trimmed spherical face.'
_TRIM_LATITUDE_ERROR = 'The nearest spline arc leaves the latitude bounds of the spherical face.'
_TRIM_AZIMUTH_ERROR = 'The nearest spline arc leaves the longitude bounds of the spherical face.'
_TRIM_POLE_ERROR = 'A nearest spline arc reaching a pole is ambiguous on a partial spherical longitude sector.'
_CENTER_ERROR = 'The source spline plane must contain the sphere center.'
_RADIAL_ERROR = 'The source spline reaches the sphere center; choose a curve away from the center.'


def _full_sphere_limits(bounds):
    u0, u1, v0, v1 = bounds
    return (abs(u1 - u0 - math.tau) <= 1.e-10
            and abs(v0 + math.pi / 2.) <= 1.e-10 and abs(v1 - math.pi / 2.) <= 1.e-10)


def oblique_central_spline_mode(source, plane, face):
    """Select a recipe without changing legacy equator or meridian selection."""
    if (source.geom_type not in SPLINE_KINDS or face.geom_type != cad.GeomType.SPHERE
            or face.inner_wires()):
        return None
    support = BRepAdaptor_Surface(face.wrapped, True)
    spherical = support.Sphere()
    axis = cad.Vector(spherical.Position().Direction().Coord())
    tilt = abs(plane.z_dir.dot(axis))
    if not 1.e-8 < tilt < 1. - 1.e-8:
        return None
    bounds = (support.FirstUParameter(), support.LastUParameter(),
              support.FirstVParameter(), support.LastVParameter())
    if _full_sphere_limits(bounds):
        return CENTRAL_SPLINE_SPHERE_CLOSEST
    gap = math.tau - (bounds[1] - bounds[0])
    if abs(gap) <= 1.e-10 or gap > _TOL_ANGLE:
        sector = gap > _TOL_ANGLE
        try:
            wall, _, spans = _rim_inputs(source, plane, face, sector=sector)
            mode = _strict_rim_side(wall, spans, sector=sector)
        except (ValueError, RuntimeError):
            mode = None
        if mode is not None:
            return mode
    return CENTRAL_SPLINE_SPHERE_TRIM_CLOSEST


def _rim_inputs(source, plane, face, *, sector):
    support_error = _SECTOR_RIM_SUPPORT_ERROR if sector else _RIM_SUPPORT_ERROR
    if (not isinstance(source, cad.Edge) or source.geom_type not in SPLINE_KINDS or not source.is_valid
            or not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.SPHERE or face.inner_wires()):
        raise ValueError(support_error)
    wall = round_wall(face)
    gap = math.tau - (wall.limits[1] - wall.limits[0])
    if (sector and gap <= _TOL_ANGLE) or (not sector and abs(gap) > 1.e-10):
        raise ValueError(support_error)
    chart = NativeAxes.of(wall.adaptor.Sphere())
    coplanarity = max(1.e-9, 2.e-12 * wall.radius)
    if (not isinstance(plane, cad.Plane)
            or not 1.e-8 < abs(plane.z_dir.dot(chart.normal)) < 1. - 1.e-8
            or abs((plane.origin - chart.center).dot(plane.z_dir)) > coplanarity):
        raise ValueError(_CENTER_ERROR)
    native = _convert_edge(source)
    if not 1 <= len(native) <= 16:
        raise ValueError('Central spline Closest Point supports up to sixteen native spans.')
    spans = []
    for span in native:
        coords = np.array([chart.coords(pole) for pole in span.poles], dtype=float)
        weights = np.array(span.weights, dtype=float)
        if (not 2 <= len(weights) <= 9 or not np.isfinite(coords).all() or np.max(np.abs(coords)) > 1.e6
                or not np.isfinite(weights).all() or np.min(weights) < 1.e-6
                or any(abs((pole - chart.center).dot(plane.z_dir)) > coplanarity for pole in span.poles)):
            raise ValueError('Choose bounded positive-weight spline spans on the exact central plane.')
        spans.append((coords, weights))
    return wall, chart, tuple(spans)


def _strict_rim_side(wall, spans, *, sector):
    lower, upper = wall.limits[2:]
    slack = max(1.e-9, wall.radius * 2.e-12)
    upper_mode, lower_mode = CENTRAL_SPLINE_SPHERE_SECTOR_RIM_MODES if sector else CENTRAL_SPLINE_SPHERE_FULL_RIM_MODES
    for mode, latitude, sign in ((upper_mode, upper, 1.), (lower_mode, lower, -1.)):
        if not 1.e-9 < sign * latitude < math.pi / 2. - 1.e-8:
            continue
        tangent = math.tan(sign * latitude)
        # sign*z - tan(|latitude|)*norm(x,y) is concave. A positive
        # lower bound on every pole also holds on each positive rational hull.
        # This is a whole-curve test; endpoint sampling would miss re-entry.
        if all(np.min(sign * coords[:, 2] - tangent * np.linalg.norm(coords[:, :2], axis=1)) > slack
               for coords, _ in spans):
            return mode
    return None


def closest_central_spline_on_sphere_rim(source, plane, face, mode):
    if mode not in CENTRAL_SPLINE_SPHERE_RIM_MODES:
        raise ValueError(_RIM_ERROR)
    sector = mode in CENTRAL_SPLINE_SPHERE_SECTOR_RIM_MODES
    wall, chart, spans = _rim_inputs(source, plane, face, sector=sector)
    if _strict_rim_side(wall, spans, sector=sector) != mode:
        raise ValueError(_RIM_ERROR)
    latitude = wall.limits[3 if mode in CENTRAL_SPLINE_SPHERE_UPPER_RIM_MODES else 2]
    tolerance = max(4.e-7, 3.e-9 * wall.radius)
    projected = tuple(RadialSplineSpan(coords[:, :2], weights, 0.) for coords, weights in spans)
    start, sweep = _circular_trace(source, projected, tolerance, ambiguous=_RIM_AXIS_ERROR)
    if sector:
        low, high = wall.limits[:2]
        # Check the whole unwrapped directed trace, not just endpoint membership.
        # The generic helper allows _TOL_ANGLE slack; tighten it for an exact rim.
        margin = _TOL_ANGLE - 1.e-10
        if not _interval_contains(start, sweep, low + margin, high - margin):
            raise ValueError(_SECTOR_RIM_BOUNDS_ERROR)
    center = chart.center + wall.radius * math.sin(latitude) * chart.normal
    radius = wall.radius * math.cos(latitude)
    # The source azimuth is attainable on the full band or proven sector.
    # The remaining meridian minimum clamps to the same latitude throughout.
    arc = _curve_arc(center, chart.x, chart.y, radius, start, sweep, tolerance)
    for station in (0., 1.):
        x, y, _ = chart.coords(source.position_at(station))
        radial = chart.x * x + chart.y * y
        expected = center + radius * radial.normalized()
        if (arc.position_at(station) - expected).length > tolerance:
            raise ValueError('The latitude rim did not preserve the source spline direction.')
    return _verify_face(arc, face, tolerance)


def _certify_trim_wall(wall, axes, start, sweep):
    chart = NativeAxes.of(wall.adaptor.Sphere())
    first = axes.radial(start)
    second = math.copysign(1., sweep) * axes.normal.cross(first)
    length = abs(sweep)
    radius = wall.radius
    u0, u1, v0, v1 = wall.limits
    low, high = _trig_extrema((0., radius * first.dot(chart.normal), radius * second.dot(chart.normal)), length)
    slack = max(1.e-9, 2.e-12 * radius)
    if low < radius * math.sin(v0) - slack or high > radius * math.sin(v1) + slack:
        raise ValueError(_TRIM_LATITUDE_ERROR)
    longitude_gap = math.tau - (u1 - u0)
    if 1.e-10 < longitude_gap <= _TOL_ANGLE:
        # The generic angular helper treats this as a full revolution.
        # A nonzero unresolvable gap cannot certify the entire nearest locus.
        raise ValueError(_TRIMMED_SPHERE_ERROR)
    if longitude_gap > 1.e-10 and max(abs(low), abs(high)) >= radius - slack:
        raise ValueError(_TRIM_POLE_ERROR)
    if not _circular_azimuth_contained(chart.center, radius * first, radius * second, length, chart, u0, u1):
        raise ValueError(_TRIM_AZIMUTH_ERROR)


def _central_spline_trace(source, plane, wall):
    if not isinstance(source, cad.Edge) or source.geom_type not in SPLINE_KINDS or not source.is_valid:
        raise ValueError('Choose a valid native spline in a central sphere plane.')
    if not isinstance(plane, cad.Plane):
        raise ValueError(_CENTER_ERROR)
    radius = wall.radius
    center = wall.center
    if abs((plane.origin - center).dot(plane.z_dir)) > max(1.e-9, 2.e-12 * radius):
        raise ValueError(_CENTER_ERROR)
    spans = _convert_edge(source)
    if not 1 <= len(spans) <= 16:
        raise ValueError('Central spline Closest Point supports up to sixteen native spans.')
    axes = NativeAxes(center, plane.x_dir, plane.y_dir, plane.z_dir)
    tolerance = max(4.e-7, 3.e-9 * radius)
    coplanarity = max(1.e-9, 2.e-12 * radius)
    # Positive rational weights put the entire curve in the planar control
    # hull. Also verify the actual native poles, not only the sketch origin.
    for span in spans:
        if any(abs((pole - center).dot(axes.normal)) > coplanarity for pole in span.poles):
            raise ValueError(_CENTER_ERROR)
    radial = tuple(RadialSplineSpan.from_native(span, axes) for span in spans)
    start, sweep = _circular_trace(source, radial, tolerance, ambiguous=_RADIAL_ERROR)
    return axes, start, sweep, tolerance


def closest_central_spline_on_sphere(source, plane, face, *, trimmed=False):
    """Prove a single directed native arc from the entire rational span set."""
    error = _TRIMMED_SPHERE_ERROR if trimmed else _FULL_SPHERE_ERROR
    if not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.SPHERE or face.inner_wires():
        raise ValueError(error)
    wall = round_wall(face)
    radius = wall.radius
    if trimmed:
        if _full_sphere_limits(wall.limits):
            raise ValueError(_TRIMMED_SPHERE_ERROR)
    else:
        area = 4. * math.pi * radius**2
        if not _full_sphere_limits(wall.limits) or not math.isclose(face.area, area, rel_tol=1.e-9, abs_tol=0.):
            raise ValueError(_FULL_SPHERE_ERROR)
    axes, start, sweep, tolerance = _central_spline_trace(source, plane, wall)
    center = axes.center
    if trimmed:
        # Latitude extrema and azimuth boundary events certify the complete
        # directed locus, including interior excursions and seam crossings.
        _certify_trim_wall(wall, axes, start, sweep)
    arc = _curve_arc(center, axes.x, axes.y, radius, start, sweep, tolerance)
    for endpoint in (0., 1.):
        ray = source.position_at(endpoint) - center
        if ray.length <= tolerance or (arc.position_at(endpoint) - center - radius * ray.normalized()).length > tolerance:
            raise ValueError('The projected arc did not preserve the source spline direction.')
    return _verify_face(arc, face, tolerance)


def closest_central_spline_on_sphere_mixed(source, plane, face, *, sector=False):
    """Compose the exact angular spline trace with the native latitude trim."""
    from UI.model.sketch_conic_sphere_band import _closest_central_on_sphere_band
    support_error = ('Choose an open spline and a regular partial-longitude spherical sector.' if sector
                     else 'Choose an open spline and a regular full-longitude spherical band.')

    if (not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.SPHERE
            or face.inner_wires() or not isinstance(source, cad.Edge) or source.is_closed):
        raise ValueError(support_error)
    wall = round_wall(face)
    chart = NativeAxes.of(wall.adaptor.Sphere())
    u0, u1, _, _ = wall.limits
    gap = math.tau - (u1 - u0)
    if ((gap <= _TOL_ANGLE if sector else abs(gap) > 1.e-10) or _full_sphere_limits(wall.limits)
            or not isinstance(plane, cad.Plane)
            or not 1.e-8 < abs(plane.z_dir.dot(chart.normal)) < 1. - 1.e-8):
        raise ValueError(support_error)
    axes, start, sweep, tolerance = _central_spline_trace(source, plane, wall)
    if sector:
        direction = axes.radial(start)
        advance = math.copysign(1., sweep) * axes.normal.cross(direction)
        # Attain the same nearest azimuth at every station; do not extend the
        # mixed latitude recipe to side-wall or corner clamps.
        if not _circular_azimuth_contained(chart.center, wall.radius * direction,
                                          wall.radius * advance, abs(sweep), chart, u0, u1):
            raise ValueError(_TRIM_AZIMUTH_ERROR)
    # Every point on this sphere has the same radius. For q=rho*d from
    # its center (rho>0), squared distance is minimized by maximizing d·n.
    # Thus q and the great-circle point with the same d have the same nearest
    # point on the trimmed face. The existing analytic solver partitions
    # this exact ray trace at latitude events rather than sampling the spline.
    trace = _curve_arc(axes.center, axes.x, axes.y, wall.radius, start, sweep, tolerance)
    path = _closest_central_on_sphere_band(trace, face)
    roles = set(path.roles)
    if (not 2 <= len(path.edges) <= CENTRAL_SPLINE_SPHERE_MIXED_MAX_PIECES
            or 'inside-middle' not in roles or not roles <= CENTRAL_SPLINE_SPHERE_MIXED_ROLES
            or len(roles) <= 1):
        raise ValueError('The central spline must keep both a spherical face arc and a latitude rim arc.')
    return path
