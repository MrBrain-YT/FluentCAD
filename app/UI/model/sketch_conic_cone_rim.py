"""One exact closest conic coverage arc on a certified conical rim."""
import math

import build123d as cad

from UI.model.conical_surface_offset import conical_sector
from UI.model.sketch_conic_sphere_band import _squared_azimuth_radius_bounds
from UI.model.sketch_ellipse_cylinder_closest import (
    azimuth_clamp_with_positive_depth, conic_azimuth_coverage, transverse_conic_coordinates,
)
from UI.model.sketch_trimmed_round_closest import NativeAxes, _curve_arc, _verify_face

CONE_START_RIM_COVERAGE = 'closest_conic_cone_start_rim_coverage'
CONE_END_RIM_COVERAGE = 'closest_conic_cone_end_rim_coverage'
CONE_FULL_RIM_MODES = (CONE_START_RIM_COVERAGE, CONE_END_RIM_COVERAGE)
CONE_CONIC_RIM_ARCHIVE = 637
CONE_SECTOR_START_RIM_COVERAGE = 'closest_conic_cone_sector_start_rim_coverage'
CONE_SECTOR_END_RIM_COVERAGE = 'closest_conic_cone_sector_end_rim_coverage'
CONE_SECTOR_RIM_MODES = (CONE_SECTOR_START_RIM_COVERAGE, CONE_SECTOR_END_RIM_COVERAGE)
CONE_SECTOR_RIM_ARCHIVE = 638
CONE_CONIC_RIM_MODES = (*CONE_FULL_RIM_MODES, *CONE_SECTOR_RIM_MODES)


def _meridian_range(center, cosine, sine, length, height, axial, reference, slope, advance, depth_factor):
    low, high = _squared_azimuth_radius_bounds(center, cosine, sine, length)
    radial = math.sqrt(low) * depth_factor, math.sqrt(high)
    bounds = tuple((depth-reference) * slope + z * advance
                   for depth in radial for z in (height-axial, height+axial))
    return min(bounds), max(bounds)


def closest_conic_on_cone_rim(edge, face, *, preserve_mode=None, sector=False):
    """Project onto one finite end only when all meridian feet clamp there."""
    if edge.geom_type not in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE):
        raise ValueError('Choose a named transverse circle or ellipse for the conical rim.')
    cone, (u0, u1, v0, v1), radii, _, full, _ = conical_sector(face)
    if type(sector) is not bool:
        raise ValueError('Choose a valid conical coverage scope.')
    if sector == full:
        raise ValueError('Conical sector coverage requires an angularly trimmed side.' if sector
                         else 'Conical rim coverage requires an uninterrupted conical side.')
    axes = NativeAxes.of(cone)
    center, cosine, sine, height, length, axial = transverse_conic_coordinates(
        edge, axes, circle=edge.geom_type == cad.GeomType.CIRCLE)
    tolerance = max(4.e-7, 3.e-9 * max(radii))
    if edge.distance_to(cad.Vertex(*(axes.center + axes.normal * height))) <= tolerance + axial:
        raise ValueError('The conic touches the cone axis. Split the source first.')
    trace = conic_azimuth_coverage(center, cosine, sine, length)
    factor = 1.
    if sector:
        trace, factor = azimuth_clamp_with_positive_depth(trace, u0, u1)
    reference = cone.RefRadius()
    slope, advance = math.sin(cone.SemiAngle()), math.cos(cone.SemiAngle())
    low, high = _meridian_range(center, cosine, sine, length, height, axial, reference, slope, advance, factor)
    modes = CONE_SECTOR_RIM_MODES if sector else CONE_FULL_RIM_MODES
    if high < v0 - tolerance:
        end, mode = v0, modes[0]
    elif low > v1 + tolerance:
        end, mode = v1, modes[1]
    else:
        raise ValueError('The full conic is not proven to project onto one finite cone rim.')
    if preserve_mode is not None and mode != preserve_mode:
        raise ValueError('The conic no longer projects to the originally selected cone rim.')
    # At each finite rim radius the optimal azimuth is the same unique
    # radial ray or sector clamp. The meridian test above covers all of
    # those rays for either sign of the cone slope.
    radius = reference + end * slope
    origin = axes.center + axes.normal * (end * advance)
    arc = _curve_arc(origin, axes.x, axes.y, radius, trace.start, trace.sweep, tolerance)
    return _verify_face(arc, face, tolerance), mode
