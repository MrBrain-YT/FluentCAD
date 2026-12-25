"""One exact nearest tube rim for a transverse conic and a native ring torus."""
import math

import build123d as cad

from UI.model.sketch_conic_sphere_band import _squared_azimuth_radius_bounds
from UI.model.sketch_ellipse_cylinder_closest import (
    RadialTrace, azimuth_clamp_with_positive_depth, conic_azimuth_coverage, transverse_conic_coordinates,
)
from UI.model.sketch_trimmed_round_closest import NativeAxes, _curve_arc, _verify_face
from UI.model.toroidal_surface_tools import toroidal_trim

TORUS_START_RIM_COVERAGE = 'closest_conic_torus_start_rim_coverage'
TORUS_END_RIM_COVERAGE = 'closest_conic_torus_end_rim_coverage'
TORUS_FULL_RIM_MODES = (TORUS_START_RIM_COVERAGE, TORUS_END_RIM_COVERAGE)
TORUS_CONIC_RIM_ARCHIVE = 639
TORUS_SECTOR_START_RIM_COVERAGE = 'closest_conic_torus_sector_start_rim_coverage'
TORUS_SECTOR_END_RIM_COVERAGE = 'closest_conic_torus_sector_end_rim_coverage'
TORUS_SECTOR_RIM_MODES = (TORUS_SECTOR_START_RIM_COVERAGE, TORUS_SECTOR_END_RIM_COVERAGE)
TORUS_SECTOR_RIM_ARCHIVE = 640
TORUS_CONIC_RIM_MODES = (*TORUS_FULL_RIM_MODES, *TORUS_SECTOR_RIM_MODES)


def _tube_rim(rho_range, height_range, major, lower, upper):
    """Prove all tube-plane vectors are uniquely nearest to the same rim."""
    z0, z1 = height_range
    if z0 <= 0. <= z1:
        raise ValueError('The conic must stay clear of the torus equatorial plane.')
    # atan2 occupies one continuous half-plane because z keeps its sign.
    # Its extrema over this rectangle are at vertices of the rectangle.
    corners = tuple(math.atan2(z, rho-major) for z in height_range for rho in rho_range)
    lo, hi = min(corners), max(corners)
    trace = RadialTrace(lo, hi-lo)
    trace.on_cylinder(lower, upper, full=False)  # Reject the equal-distance cut.
    cut = lower - (math.tau - (upper - lower)) * .5
    start = cut + (lo - cut) % math.tau
    end = start + trace.sweep
    tolerance = 3.e-9
    if end < lower - tolerance:
        return lower, 0
    if start > upper + tolerance:
        return upper, 1
    raise ValueError('The full conic is not proven to project onto one toroidal tube rim.')


def closest_conic_on_torus_rim(edge, face, *, preserve_mode=None, sector=False):
    if edge.geom_type not in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE):
        raise ValueError('Choose a named transverse circle or ellipse for the toroidal rim.')
    trim = toroidal_trim(face)
    if sector is None:
        sector = not trim.full_u  # New link: record the actual topology.
    if type(sector) is not bool:
        raise ValueError('Choose a valid toroidal coverage scope.')
    if trim.full_v or sector == trim.full_u:
        raise ValueError('Toroidal sector coverage requires finite azimuth and tube-angle trims.' if sector else
                         'Toroidal rim coverage requires a complete azimuth and a finite tube-angle trim.')
    axes = NativeAxes.of(trim.model)
    center, cosine, sine, height, length, axial = transverse_conic_coordinates(
        edge, axes, circle=edge.geom_type == cad.GeomType.CIRCLE)
    if edge.distance_to(cad.Vertex(*(axes.center + axes.normal * height))) <= trim.accuracy + axial:
        raise ValueError('The conic touches the torus axis. Split the source first.')
    u0, u1, lower, upper = trim.bounds
    trace = conic_azimuth_coverage(center, cosine, sine, length)
    factor = 1.
    if sector:
        # Every ring radius is positive, so the unique nearest azimuth is
        # independent of the tube angle. Its clamp changes radial depth in
        # the meridian, whose entire range has to keep the same end witness.
        trace, factor = azimuth_clamp_with_positive_depth(trace, u0, u1)
    radial_min2, radial_max2 = _squared_azimuth_radius_bounds(center, cosine, sine, length)
    radial = (math.sqrt(radial_min2) * factor, math.sqrt(radial_max2))
    rim, index = _tube_rim(radial, (height-axial, height+axial), trim.major, lower, upper)
    mode = (TORUS_SECTOR_RIM_MODES if sector else TORUS_FULL_RIM_MODES)[index]
    if preserve_mode is not None and preserve_mode != mode:
        raise ValueError('The conic no longer projects to the originally selected toroidal rim.')
    radius = trim.major + trim.minor * math.cos(rim)
    origin = axes.center + axes.normal * (trim.minor * math.sin(rim))
    arc = _curve_arc(origin, axes.x, axes.y, radius, trace.start, trace.sweep, trim.accuracy)
    return _verify_face(arc, face, trim.accuracy), mode
