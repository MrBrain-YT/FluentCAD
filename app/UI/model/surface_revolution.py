"""Meridian proofs for exact arcs revolved around a construction axis."""

import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve


REVOLUTION_MODE = 'revolution_mode'
REVOLUTION_MODES = ('arc', 'full')
SPLINE_SURFACE_REVOLVE = 'native_spline_revolution'
SPLINE_SURFACE_REVOLVE_ARCHIVE = 461
_TOL = 1.e-7


def arc_meridian_mean_radius(edge, sketch_plane, axis):
    """Prove this finite native arc lies on one side and integrate its radius."""
    axis_dir = axis.direction.normalized()
    if (abs(sketch_plane.z_dir.dot(axis_dir)) > 1.e-9
            or abs((axis.position - sketch_plane.origin).dot(sketch_plane.z_dir)) > _TOL):
        raise ValueError('The arc and construction axis must lie in the same plane.')
    adaptor = BRepAdaptor_Curve(edge.wrapped)
    circle = adaptor.Circle()
    start, stop = adaptor.FirstParameter(), adaptor.LastParameter()
    width = stop - start
    if not 1.e-8 < width < math.tau - 1.e-8 or edge.is_closed:
        raise ValueError('Choose an open circular arc for Surface Revolve.')
    radial = axis_dir.cross(sketch_plane.z_dir).normalized()
    midpoint = cad.Vector(adaptor.Value(.5 * (start + stop)).Coord())
    if (midpoint - axis.position).dot(radial) < 0.:
        radial = -radial
    center = cad.Vector(circle.Location().Coord())
    positive_x = cad.Vector(circle.XAxis().Direction().Coord())
    positive_y = cad.Vector(circle.YAxis().Direction().Coord())
    offset = (center - axis.position).dot(radial)
    first, second = positive_x.dot(radial), positive_y.dot(radial)
    radius = float(circle.Radius())

    def signed_radius(t):
        return offset + radius * (first * math.cos(t) + second * math.sin(t))

    # Extrema satisfy −a sin(t)+b cos(t)=0. Test all that lie in the
    # native finite parameter interval, not just evenly spaced samples.
    peak = math.atan2(second, first)
    stations = [start, stop]
    for base in (peak, peak + math.pi):
        root = base + math.ceil((start - base) / math.tau) * math.tau
        if start < root < stop:
            stations.append(root)
    if min(signed_radius(t) for t in stations) <= _TOL:
        raise ValueError('The whole arc must stay on one side of the axis without touching it.')

    # Stable definite integral about the middle of the trimmed interval.
    half = .5 * width
    mid = start + half
    radial_mean = offset + radius * math.sin(half) / half * (first * math.cos(mid) + second * math.sin(mid))
    if not math.isfinite(radial_mean) or radial_mean <= _TOL:
        raise ValueError('The arc has no valid mean radius about the selected axis.')
    return radial_mean



def spline_surface_revolve_used(selection):
    if SPLINE_SURFACE_REVOLVE not in selection:
        return False
    if selection[SPLINE_SURFACE_REVOLVE] is not True or selection.get(REVOLUTION_MODE) not in (None,'full'):
        raise ValueError('Invalid spline Surface Revolve archive settings.')
    return True


def spline_meridian_mean_radius(edge, sketch_plane, axis):
    """Certify a positive native meridian and independently integrate r ds."""
    from UI.model.parallel_sweep_native import _spans
    from UI.model.native_spline_integrals import native_spline_moments

    direction=axis.direction.normalized()
    if (abs(sketch_plane.z_dir.dot(direction))>1.e-9
            or abs((axis.position-sketch_plane.origin).dot(sketch_plane.z_dir))>_TOL):
        raise ValueError('The spline and construction axis must lie in the same plane.')
    radial=direction.cross(sketch_plane.z_dir).normalized()
    if (edge.position_at(0.)-axis.position).dot(radial)<0.:
        radial=-radial
    origin = axis.position
    for span in _spans((edge,)):
        if any((pole-origin).dot(radial)<=_TOL for pole in span.poles):
            raise ValueError('The whole spline must stay on one side of the axis without touching it.')
    length, moment = native_spline_moments(edge,lambda point:(point-origin).dot(radial))
    if length <= _TOL:
        raise ValueError('The spline meridian length could not be verified.')
    # The caller multiplies by the edge length in the established API.
    return moment/edge.length
