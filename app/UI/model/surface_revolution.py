"""Meridian proofs for exact arcs revolved around a construction axis."""

import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve


REVOLUTION_MODE = 'revolution_mode'
REVOLUTION_MODES = ('arc', 'full')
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
