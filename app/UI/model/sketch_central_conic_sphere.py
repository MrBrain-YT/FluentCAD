"""Radial closest image of a coplanar conic on a regular bounded sphere."""
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.round_surface_thicken import round_wall
from UI.model.sketch_ellipse_cylinder_closest import _transverse_conic
from UI.model.sketch_trimmed_round_closest import (
    NativeAxes, _circular_azimuth_contained, _curve_arc, _trig_extrema, _verify_face,
)

CENTRAL_CONIC_SPHERE_CLOSEST = 'closest_central_conic_sphere'
CENTRAL_CONIC_SPHERE_ARCHIVE = 592
_CUT = 'The radial conic crosses the selected spherical trim. Split the source before projecting.'
_AXIS = 'The source conic plane must contain the sphere center.'


def central_conic_arc_frame(edge, face):
    """Recover directed angular coordinates of the radial great-circle image."""
    if not isinstance(edge, cad.Edge) or edge.geom_type not in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE):
        raise ValueError('Choose a named circle, ellipse or conic arc through a central sphere plane.')
    if face.geom_type != cad.GeomType.SPHERE:
        raise ValueError('Choose a native spherical face for the central conic projection.')
    wall = round_wall(face)
    chart = NativeAxes.of(wall.adaptor.Sphere())
    radius = wall.radius
    tolerance = max(4.e-7, 3.e-9 * radius)
    native = BRepAdaptor_Curve(edge.wrapped)
    circle = edge.geom_type == cad.GeomType.CIRCLE
    conic = NativeAxes.of(native.Circle() if circle else native.Ellipse())
    # Coplanarity defines the analytic great-circle image, not just an
    # approximation. Use a stricter tolerance than trim classification.
    if abs((chart.center - conic.center).dot(conic.normal)) > max(1.e-9, radius * 2.e-12):
        raise ValueError(_AXIS)
    frame = NativeAxes(chart.center, conic.x, conic.y, conic.normal)
    trace, _ = _transverse_conic(
        edge, frame, circle=circle,
        radial_error='The conic reaches the sphere center or reverses its radial direction. Split the source first.')
    direction = math.copysign(1., trace.sweep)
    first = frame.radial(trace.start)
    second = direction * frame.normal.cross(first)
    length = abs(trace.sweep)
    return chart, wall.limits, radius, tolerance, first, second, length


def closest_central_conic_on_sphere(edge, face):
    """Keep the original directed nearest image without sampling or fitting a spline."""
    chart, limits, radius, tolerance, first, second, length = central_conic_arc_frame(edge, face)
    u0, u1, v0, v1 = limits
    low, high = _trig_extrema((0., radius*first.dot(chart.normal), radius*second.dot(chart.normal)), length)
    if low < radius * math.sin(v0) - tolerance or high > radius * math.sin(v1) + tolerance:
        raise ValueError(_CUT)
    if (u1-u0 < math.tau-3.e-9 and max(abs(low), abs(high)) >= radius-tolerance
            or not _circular_azimuth_contained(chart.center, radius*first, radius*second, length, chart, u0, u1)):
        raise ValueError(_CUT)
    arc = _curve_arc(chart.center, first, second, radius, 0., length, tolerance)
    for endpoint in (0., 1.):
        ray = edge.position_at(endpoint) - chart.center
        if ray.length <= tolerance or (arc.position_at(endpoint) - chart.center - radius * ray.normalized()).length > tolerance:
            raise ValueError('The projected arc did not preserve the source conic direction.')
    return _verify_face(arc, face, tolerance)
