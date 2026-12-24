"""Exact radial Closest Point from a transverse elliptic edge to a cylinder."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface

from UI.model.cylindrical_surface_offset import cylindrical_rectangle
from UI.model.sketch_trimmed_round_closest import NativeAxes, _curve_arc, _verify_face


ELLIPTICAL_CYLINDER_CLOSEST = 'closest_ellipse_cylinder'
ECCENTRIC_CIRCLE_CYLINDER_CLOSEST = 'closest_eccentric_circle_cylinder'
ELLIPTICAL_CLOSEST_ARCHIVE = 320
_MM = 1.e-7
_ANGLE = 1.e-10
_AXIS_ERROR = 'The ellipse reaches the cylinder axis or reverses its closest azimuth. Split the source first.'
_GAP_ERROR = 'Closest Point is ambiguous between the two sector boundaries.'


def _det(a, b):
    return float(a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return float(a[0] * b[0] + a[1] * b[1])


def _trig_at(constant, cosine, sine, phase):
    return constant + cosine * math.cos(phase) + sine * math.sin(phase)


def _events(constant, cosine, sine, length):
    """Split at every crossing of a Cartesian axis; tangencies are harmless."""
    amplitude = math.hypot(cosine, sine)
    if not amplitude:
        return ()
    level = -constant / amplitude
    if not -1. <= level <= 1.:
        return ()
    center = math.atan2(sine, cosine)
    offset = math.acos(level)
    candidates = ((center - offset) % math.tau, (center + offset) % math.tau)
    return tuple(value for value in candidates if _ANGLE < value < length - _ANGLE)


def _range(constant, cosine, sine, length):
    center = math.atan2(sine, cosine)
    critical = (center % math.tau, (center + math.pi) % math.tau)
    values = [_trig_at(constant, cosine, sine, t)
              for t in (0., length, *(value for value in critical if 0. < value < length))]
    return min(values), max(values)


@dataclass(frozen=True, slots=True)
class RadialTrace:
    """The actual directed continuous azimuth interval, including full turns."""
    start: float
    sweep: float

    def on_cylinder(self, low, high, *, full):
        if full:
            return self
        # The complement's middle ray is the cut of the nearest angular
        # branch. Crossing/touching it makes the pointwise minimum ambiguous.
        cut = low - (math.tau - (high - low)) / 2.
        start = cut + (self.start - cut) % math.tau
        end = start + self.sweep
        if min(start, end) <= cut + _ANGLE or max(start, end) >= cut + math.tau - _ANGLE:
            raise ValueError(_GAP_ERROR)
        a = min(high, max(low, start))
        b = min(high, max(low, end))
        return RadialTrace(a, b - a)


def monotonic_azimuth(center, cosine, sine, length, *, closed=False):
    """Compute the unwrapped argument of an axis-avoiding directed ellipse.

    For P=C+A*cos(t)+B*sin(t), d(arg(P))/dt equals det(P,P')/|P|².
    The numerator is a single sinusoid plus a constant. Prove a strict
    sign over the complete trim, then unwrap only across mathematically
    isolated quadrant boundaries, never across sampled estimates.
    """
    if not math.isfinite(length) or not _ANGLE < length <= math.tau + _ANGLE:
        raise ValueError('The ellipse has an invalid directed parameter interval.')
    vectors = tuple(center) + tuple(cosine) + tuple(sine)
    if len(vectors) != 6 or not all(math.isfinite(value) for value in vectors):
        raise ValueError('Invalid transverse ellipse coordinates.')
    determinant = _det(cosine, sine)
    constant, c, s = determinant, _det(center, sine), -_det(center, cosine)
    smallest, largest = _range(constant, c, s, length)
    threshold = max(_MM**2, 1.e-12 * max(abs(constant), abs(c), abs(s)))
    if smallest > threshold:
        sign = 1.
    elif largest < -threshold:
        sign = -1.
    else:
        raise ValueError(_AXIS_ERROR)
    cuts = {0., length}
    for terms in zip(center, cosine, sine, strict=True):
        cuts.update(_events(*terms, length))
    values = [tuple(_trig_at(*terms, t) for terms in zip(center, cosine, sine, strict=True))
              for t in sorted(cuts)]
    if any(math.hypot(*p) <= _MM for p in values):
        raise ValueError(_AXIS_ERROR)
    turns = [math.atan2(_det(p, q), _dot(p, q)) for p, q in zip(values, values[1:])]
    if any(sign * angle < -_ANGLE or abs(angle) > math.pi / 2. + _ANGLE for angle in turns):
        raise ValueError('Could not establish a continuous closest azimuth.')
    sweep = math.fsum(turns)
    if closed:
        if not math.isclose(sweep, sign * math.tau, rel_tol=0., abs_tol=1.e-8):
            raise ValueError('Could not establish a single turn for the complete ellipse.')
        sweep = sign * math.tau
    elif not _ANGLE < abs(sweep) < math.tau - _ANGLE:
        raise ValueError('The elliptic trim has no distinct projected endpoints.')
    return RadialTrace(math.atan2(values[0][1], values[0][0]), sweep)


def transverse_conic_coordinates(edge, axes, *, circle):
    """Read directed native conic as C + A*cos(t) + B*sin(t) in the target frame."""
    expected = cad.GeomType.CIRCLE if circle else cad.GeomType.ELLIPSE
    if edge.geom_type != expected or not edge.is_valid:
        raise ValueError('Select a named circle or circular arc.' if circle
                         else 'Select a named elliptic arc or ellipse for Closest Point.')
    support = BRepAdaptor_Curve(edge.wrapped)
    conic = support.Circle() if circle else support.Ellipse()
    local = NativeAxes.of(conic)
    major, minor = (conic.Radius(), conic.Radius()) if circle else (conic.MajorRadius(), conic.MinorRadius())
    if (not all(math.isfinite(value) for value in (major, minor)) or minor <= _MM
            or local.normal.cross(axes.normal).length > _ANGLE):
        raise ValueError('The circle must be perpendicular to the cylinder axis.' if circle
                         else 'The ellipse must be perpendicular to the cylinder axis.')
    start = edge.position_at(0.) - local.center
    cosine, sine = start.dot(local.x) / major, start.dot(local.y) / minor
    if not math.isclose(math.hypot(cosine, sine), 1., rel_tol=0., abs_tol=1.e-8):
        raise ValueError('Could not recover the directed ellipse parameter.')
    phase = math.atan2(sine, cosine)
    derivative = local.x * (-major * math.sin(phase)) + local.y * (minor * math.cos(phase))
    tangent_sign = derivative.dot(edge.tangent_at(0.))
    if abs(tangent_sign) <= _MM:
        raise ValueError('Could not recover the directed ellipse tangent.')
    sign = math.copysign(1., tangent_sign)
    a = local.x * (major * math.cos(phase)) + local.y * (minor * math.sin(phase))
    b = sign * derivative
    x, y, height = axes.coords(local.center)
    length = support.LastParameter() - support.FirstParameter()
    if edge.is_closed:
        if not math.isclose(length, math.tau, rel_tol=0., abs_tol=1.e-8):
            raise ValueError('The ellipse has an inconsistent closed trim.')
        length = math.tau
    endpoint = local.center + math.cos(length) * a + math.sin(length) * b
    if (edge.position_at(1.) - endpoint).length > max(_MM, major * 1.e-8):
        raise ValueError('Could not recover the directed ellipse end parameter.')
    return ((x, y), (a.dot(axes.x), a.dot(axes.y)), (b.dot(axes.x), b.dot(axes.y)),
            height, length, math.hypot(a.dot(axes.normal), b.dot(axes.normal)))


def _transverse_conic(edge, axes, *, circle, radial_error=None):
    center, a, b, height, length, _ = transverse_conic_coordinates(edge, axes, circle=circle)
    try:
        trace = monotonic_azimuth(center, a, b, length, closed=edge.is_closed)
    except ValueError as exc:
        if radial_error is not None and str(exc) == _AXIS_ERROR:
            raise ValueError(radial_error) from exc
        if circle and str(exc) == _AXIS_ERROR:
            raise ValueError('The circle reaches the cylinder axis or reverses its closest azimuth. Split the source first.') from exc
        raise
    return trace, height


def closest_ellipse_on_cylinder(edge, face, *, circle=False):
    """Return one exact circular edge, with the finite axial and angular clamps."""
    cylinder, _, full, _, _ = cylindrical_rectangle(face)
    support = BRepAdaptor_Surface(face.wrapped, True)
    axes = NativeAxes.of(cylinder)
    trace, height = _transverse_conic(edge, axes, circle=circle)
    arc = trace.on_cylinder(support.FirstUParameter(), support.LastUParameter(), full=full)
    z = min(support.LastVParameter(), max(support.FirstVParameter(), height))
    center = axes.center + axes.normal * z
    result = _curve_arc(center, axes.x, axes.y, cylinder.Radius(), arc.start, arc.sweep, _MM)
    return _verify_face(result, face, _MM)
