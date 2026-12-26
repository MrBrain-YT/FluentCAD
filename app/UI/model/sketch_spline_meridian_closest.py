"""Finite exact line/circle images of rational sketch splines on round meridians."""

from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.TopAbs import TopAbs_IN, TopAbs_ON
from OCP.gp import gp_Pnt2d

from UI.model.conical_surface_offset import conical_sector
from UI.model.cylindrical_surface_offset import cylindrical_rectangle
from UI.model.parallel_sweep_native import _convert_edge
from UI.model.round_surface_thicken import round_wall
from UI.model.sketch_spline_cylinder_closest import RadialSplineSpan
from UI.model.sketch_spline_polygon_closest import SPLINE_KINDS, _evaluate, _rational_derivative, _roots
from UI.model.sketch_trimmed_round_closest import (
    NativeAxes, _RIM_ERROR, _curve_arc, _interval_contains,
)
from UI.model.toroidal_surface_tools import toroidal_trim


MERIDIAN_SPLINE_MODES_BY_KIND = {
    kind: 'closest_spline_meridian_' + kind.name.lower()
    for kind in (cad.GeomType.CYLINDER, cad.GeomType.CONE, cad.GeomType.SPHERE, cad.GeomType.TORUS)
}
MERIDIAN_SPLINE_MODES = tuple(MERIDIAN_SPLINE_MODES_BY_KIND.values())
MERIDIAN_SPLINE_ARCHIVE = 414
PARALLEL_SPLINE_MODES_BY_KIND = {
    kind: 'closest_spline_equator_' + kind.name.lower()
    for kind in (cad.GeomType.SPHERE, cad.GeomType.TORUS)
}
PARALLEL_SPLINE_MODES = tuple(PARALLEL_SPLINE_MODES_BY_KIND.values())
PARALLEL_SPLINE_ARCHIVE = 416
SECTOR_SPLINE_MODES_BY_KIND = {
    cad.GeomType.CYLINDER: 'closest_spline_sector_side_cylinder',
    cad.GeomType.CONE: 'closest_spline_sector_side_cone',
    cad.GeomType.SPHERE: 'closest_spline_sector_side_sphere',
    cad.GeomType.TORUS: 'closest_spline_sector_side_torus',
}
SECTOR_SPLINE_MODES = tuple(SECTOR_SPLINE_MODES_BY_KIND.values())
SECTOR_SPLINE_ARCHIVE = 565
SECTOR_SPLINE_ROLES = ('start', 'end')
EQUATORIAL_SECTOR_MODES_BY_KIND = {
    cad.GeomType.SPHERE: 'closest_spline_equator_sector_sphere',
    cad.GeomType.TORUS: 'closest_spline_equator_sector_torus',
}
EQUATORIAL_SECTOR_MODES = tuple(EQUATORIAL_SECTOR_MODES_BY_KIND.values())
EQUATORIAL_SECTOR_ARCHIVE = 568
EQUATORIAL_SECTOR_ROLES = ('clamped-start', 'clamped-end', 'clamped-both')
TOROIDAL_EQUATORIAL_ROLES = (*EQUATORIAL_SECTOR_ROLES, 'unclamped-azimuth')
TOROIDAL_EQUATORIAL_RINGS = tuple(
    ring + suffix for ring in ('inner', 'outer') for suffix in ('', '-minor-start', '-minor-end'))
TORUS_MERIDIAN_CLAMP = 'closest_spline_meridian_rims_torus'
TORUS_MERIDIAN_CLAMP_ARCHIVE = 694
TORUS_MERIDIAN_CLAMP_ROLES = tuple('minor-' + role for role in EQUATORIAL_SECTOR_ROLES)
SPHERE_MERIDIAN_CLAMP = 'closest_spline_meridian_latitudes_sphere'
SPHERE_MERIDIAN_CLAMP_ARCHIVE = 695
SPHERE_MERIDIAN_CLAMP_ROLES = tuple('latitude-' + role for role in EQUATORIAL_SECTOR_ROLES)
MERIDIAN_RIM_SPLINE_MODES_BY_KIND = {
    cad.GeomType.TORUS: TORUS_MERIDIAN_CLAMP,
    cad.GeomType.SPHERE: SPHERE_MERIDIAN_CLAMP,
}
MERIDIAN_RIM_SPLINE_ROLES = {
    TORUS_MERIDIAN_CLAMP: TORUS_MERIDIAN_CLAMP_ROLES,
    SPHERE_MERIDIAN_CLAMP: SPHERE_MERIDIAN_CLAMP_ROLES,
}
ROUND_SPLINE_MODES = (*MERIDIAN_SPLINE_MODES, *PARALLEL_SPLINE_MODES, *SECTOR_SPLINE_MODES,
                      *EQUATORIAL_SECTOR_MODES, *MERIDIAN_RIM_SPLINE_ROLES)
_MIN = 1.e-7


@dataclass(frozen=True)
class MeridianSupport:
    axes: NativeAxes
    limits: tuple
    radius: float
    # Circle center offset in the radial half-plane for a torus, zero for a sphere.
    core: float = 0.
    # A finite axial or sloped generator uses (sin, cos) in place of a circle.
    generator: tuple | None = None

    @property
    def tolerance(self):
        return max(4.e-7, (abs(self.core) + self.radius) * 3.e-9)


def _support(face):
    kind = face.geom_type
    if kind == cad.GeomType.TORUS:
        ring = toroidal_trim(face)
        return MeridianSupport(NativeAxes.of(ring.model), ring.bounds, ring.minor, core=ring.major)
    if kind == cad.GeomType.SPHERE:
        wall = round_wall(face)
        if wall.kind != cad.GeomType.SPHERE:
            raise ValueError('Choose a regular spherical band, cap or sector without additional cuts.')
        return MeridianSupport(NativeAxes.of(wall.adaptor.Sphere()), wall.limits, wall.radius)
    if kind == cad.GeomType.CYLINDER:
        model, _, _, _, _ = cylindrical_rectangle(face)
        adaptor = BRepAdaptor_Surface(face.wrapped, True)
        limits = (adaptor.FirstUParameter(), adaptor.LastUParameter(),
                  adaptor.FirstVParameter(), adaptor.LastVParameter())
        return MeridianSupport(NativeAxes.of(model), limits, model.Radius(), generator=(0., 1.))
    if kind == cad.GeomType.CONE:
        model, limits, _, _, _, _ = conical_sector(face)
        angle = model.SemiAngle()
        return MeridianSupport(NativeAxes.of(model), limits, model.RefRadius(),
                               generator=(math.sin(angle), math.cos(angle)))
    raise ValueError('Choose a regular cylindrical, conical, spherical or toroidal face.')


def _spans(source):
    if source.geom_type not in SPLINE_KINDS or not source.is_valid or source.length <= _MIN:
        raise ValueError('Choose a nondegenerate native spline for meridian Closest Point.')
    spans = _convert_edge(source)
    if not 1 <= len(spans) <= 16:
        raise ValueError('Meridian spline Closest Point supports up to sixteen native spans.')
    return spans


def transverse_cylinder_spline(source, face):
    """Keep the original transverse Closest Point recipe whenever applicable."""
    axes = NativeAxes.of(BRepAdaptor_Surface(face.wrapped, True).Cylinder())
    heights = [(point - axes.center).dot(axes.normal) for span in _spans(source) for point in span.poles]
    return max(heights) - min(heights) <= 2.e-7


def _meridian(source, support):
    axes = support.axes
    x, y, _ = axes.coords(source.position_at(0.))
    if math.hypot(x, y) <= support.tolerance:
        raise ValueError('The complete spline must stay in one radial half-plane away from the rotation axis.')
    azimuth = math.atan2(y, x)
    ray = axes.radial(azimuth)
    side = axes.normal.cross(ray).normalized()
    slack = max(1.e-9, min(support.tolerance * .05, 2.e-12 * (abs(support.core) + support.radius)))
    result = []
    for span in _spans(source):
        points = [p - axes.center for p in span.poles]
        weights = np.array(span.weights, dtype=float)
        if (len(weights) > 9 or not np.isfinite(weights).all()
                or np.min(weights) < 1.e-6 or np.max(weights) > 1.e6):
            raise ValueError('Meridian spline Closest Point supports degree up to eight and bounded positive weights.')
        coords = np.array([(p.dot(ray), p.dot(axes.normal), p.dot(side)) for p in points])
        if (not np.isfinite(coords).all() or np.max(np.abs(coords)) > 1.e6
                or np.max(np.abs(coords[:, 2])) > slack or np.min(coords[:, 0]) <= support.tolerance):
            # With positive rational weights, the complete curve is inside the
            # certified half-plane control hull, not just its picked endpoints.
            raise ValueError('The complete spline must stay in one radial half-plane away from the rotation axis.')
        result.append(RadialSplineSpan(coords[:, :2], weights, 0.))
    return azimuth, ray, tuple(result)


def _circular_trace(source, spans, tolerance, *, ambiguous):
    if any(np.linalg.norm(span.position(t)) <= tolerance for span in spans for t in span.radial_events()):
        raise ValueError(ambiguous)
    certificates = tuple(span.angular_certificate() for span in spans)
    signs = {sign for sign, _ in certificates if sign}
    if len(signs) != 1:
        raise ValueError('The spline collapses or reverses its closest circular direction.')
    sign = signs.pop()
    sweep = math.fsum(value for _, value in certificates)
    start_x, start_y = spans[0].position(0.)
    end_x, end_y = spans[-1].position(1.)
    start, end = math.atan2(start_y, start_x), math.atan2(end_y, end_x)
    if abs(math.remainder(start + sweep - end, math.tau)) > 1.e-8:
        raise ValueError('The closest circular trace did not retain the directed spline endpoints.')
    if source.is_closed:
        if not math.isclose(sweep, sign * math.tau, rel_tol=0., abs_tol=1.e-8):
            raise ValueError('A closed spline must have one continuous turn in its closest circle.')
        sweep = sign * math.tau
    elif not _MIN < abs(sweep) < math.tau - 1.e-9:
        raise ValueError('The spline collapses or traverses more than one closest circle turn.')
    return start, sweep


def _circular_result(source, support, azimuth, ray, spans):
    u0, u1, v0, v1 = support.limits
    shifted = tuple(RadialSplineSpan(span.xy - (support.core, 0.), span.weights, 0.) for span in spans)
    start, sweep = _circular_trace(source, shifted, support.tolerance,
                                  ambiguous='Closest Point is ambiguous on the center of the selected meridian.')
    if not _interval_contains(azimuth, 0., u0, u1) or not _interval_contains(start, sweep, v0, v1):
        raise ValueError(_RIM_ERROR)
    center = support.axes.center + ray * support.core
    return _curve_arc(center, ray, support.axes.normal, support.radius, start, sweep, support.tolerance)


def _equatorial_control_net(native_spans, support):
    slack = max(1.e-9, min(support.tolerance * .05, 2.e-12 * (abs(support.core) + support.radius)))
    return all(abs((point - support.axes.center).dot(support.axes.normal)) <= slack
               for span in native_spans for point in span.poles)


def _equatorial_spans(source, support):
    native = _spans(source)
    if not _equatorial_control_net(native, support):
        raise ValueError('The complete spline must lie on the equatorial plane of the selected face.')
    return tuple(RadialSplineSpan.from_native(span, support.axes) for span in native)


def equatorial_round_spline(source, face):
    return _equatorial_control_net(_spans(source), _support(face))


def _parallel_latitude(support, spans):
    v0, v1 = support.limits[2:]
    if not support.core:
        # In the equatorial plane every non-axis point minimizes azimuth
        # at its own angle; clamp zero latitude to the finite sphere patch.
        return min(v1, max(v0, 0.))
    radii = [np.linalg.norm(span.position(t)) for span in spans for t in span.radial_events()]
    if min(radii) > support.core + support.tolerance:
        latitude = 0.
    elif max(radii) < support.core - support.tolerance:
        latitude = math.pi
    else:
        raise ValueError('The equatorial spline reaches or crosses the core of the torus.')
    if not _interval_contains(latitude, 0., v0, v1):
        raise ValueError(_RIM_ERROR)
    return latitude


def closest_spline_on_round_parallel(source, face, *, expected_mode):
    if expected_mode not in PARALLEL_SPLINE_MODES or PARALLEL_SPLINE_MODES_BY_KIND.get(face.geom_type) != expected_mode:
        raise ValueError('The selected equatorial spline projection support changed type.')
    support = _support(face)
    spans = _equatorial_spans(source, support)
    start, sweep = _circular_trace(source, spans, support.tolerance,
                                  ambiguous='The equatorial spline reaches the rotation axis.')
    if not _interval_contains(start, sweep, *support.limits[:2]):
        raise ValueError(_RIM_ERROR)
    latitude = _parallel_latitude(support, spans)
    axes = support.axes
    center = axes.center + axes.normal * (support.radius * math.sin(latitude))
    radius = support.core + support.radius * math.cos(latitude)
    result = _curve_arc(center, axes.x, axes.y, radius, start, sweep, support.tolerance)
    return _verify_round_curve_on_face(result, face, support)


def _parallel_sector_source(source, support):
    spans = _equatorial_spans(source, support)
    start, sweep = _circular_trace(source, spans, support.tolerance,
                                  ambiguous='The equatorial spline reaches the rotation axis.')
    return spans, start, sweep


def equatorial_sector_spline_mode(source, face):
    mode = EQUATORIAL_SECTOR_MODES_BY_KIND.get(face.geom_type)
    if mode is None:
        return None
    support = _support(face)
    u0, u1, v0, v1 = support.limits
    full_azimuth = u1 - u0 >= math.tau - 2.e-9
    full_minor = v1 - v0 >= math.tau - 2.e-9
    if full_azimuth and (not support.core or full_minor):
        return None
    spans, start, sweep = _parallel_sector_source(source, support)
    if not _interval_contains(start, sweep, u0, u1):
        return mode
    if support.core and not full_minor:
        _, ring = _sector_parallel_latitude(support, spans, 0.)
        if '-minor-' in ring:
            return mode
    return None


def _bounded_equatorial_azimuth(start, sweep, low, high):
    return _bounded_angular_clamp(start, sweep, low, high, 'equatorial spline', 'sector')


def _bounded_angular_clamp(start, sweep, low, high, source_label, trim_label):
    tolerance = 2.e-9
    width = high - low
    if width >= math.tau - tolerance:
        raise ValueError(f'The {source_label} no longer needs a {trim_label} boundary clamp.')
    cut = low - (math.tau - width) / 2.
    first = cut + (start - cut) % math.tau
    last = first + sweep
    lower, upper = sorted((first, last))
    if lower <= cut + tolerance or upper >= cut + math.tau - tolerance:
        raise ValueError(f'The {source_label} reaches the ambiguous middle of the {trim_label} gap.')
    before, after = lower < low - tolerance, upper > high + tolerance
    if not before and not after:
        raise ValueError(f'The {source_label} no longer needs a {trim_label} boundary clamp.')
    max_delta = max(0., low - lower, upper - high)
    a, b = (min(high, max(low, value)) for value in (first, last))
    role = 'clamped-both' if before and after else 'clamped-start' if before else 'clamped-end'
    return a, b - a, max_delta, role


def _projected_radial_bounds(spans, low, high):
    """Prove the extrema of the torus' active projected radial coordinate."""
    side_axes = tuple(np.array((math.cos(angle), math.sin(angle))) for angle in (low, high))
    values = []
    for span in spans:
        homogeneous = span.homogeneous
        # Roots on the opposite ray are harmless extra cuts. Between cuts,
        # the already-certified angular chart selects the same active side.
        cuts = _unique((0., *(_t for ray in side_axes
                              for _t in _roots(homogeneous[:, 1]*ray[0] - homogeneous[:, 0]*ray[1])), 1.))
        if len(cuts) > 128:
            raise ValueError('The equatorial sector proof exceeds the native event budget.')
        radial_events = span.radial_events()
        projections = tuple(homogeneous @ ray for ray in side_axes)
        extents = tuple(_roots(_rational_derivative(projected, span.weights)) for projected in projections)
        for a, b in zip(cuts, cuts[1:]):
            x, y = span.position((a+b)/2.)
            clamp = _sector_status(math.atan2(y, x), low, high)
            if clamp is None:
                samples = (a, *(t for t in radial_events if a < t < b), b)
                values.extend(float(np.linalg.norm(span.position(t))) for t in samples)
            else:
                axis = 0 if clamp[1] == 'start' else 1
                samples = (a, *(t for t in extents[axis] if a < t < b), b)
                values.extend(float(_evaluate(projections[axis], t) / _evaluate(span.weights, t)) for t in samples)
    return min(values), max(values)


def _sector_parallel_latitude(support, spans, max_delta):
    v0, v1 = support.limits[2:]
    if not support.core:
        # The positive projected radial coordinate makes latitude zero
        # optimal before clamping to the actual finite latitude band.
        if max_delta >= math.pi / 2. - 2.e-9:
            raise ValueError('The equatorial spline leaves the front half-plane of the chosen sector side.')
        return min(v1, max(v0, 0.)), None
    radial_min, radial_max = _projected_radial_bounds(spans, *support.limits[:2])
    # A toroidal radial coordinate after a side clamp may be negative.
    # This still picks the inner ring if it stays below the major radius.
    if radial_min > support.core + support.tolerance:
        latitude, ring = 0., 'outer'
    elif radial_max < support.core - support.tolerance:
        latitude, ring = math.pi, 'inner'
    else:
        raise ValueError('Could not prove one toroidal ring after clamping the sector angle.')
    minor = _sector_status(latitude, v0, v1,
                           ambiguity='The toroidal ring is equally close to both minor rims.')
    if minor is not None:
        latitude, boundary = minor
        ring += '-minor-' + boundary
    return latitude, ring


def closest_equatorial_spline_on_sector(source, face, *, expected_mode, expected_role=None, expected_ring=None):
    if EQUATORIAL_SECTOR_MODES_BY_KIND.get(face.geom_type) != expected_mode:
        raise ValueError('The selected equatorial sector projection support changed type.')
    support = _support(face)
    spans, start, sweep = _parallel_sector_source(source, support)
    if support.core and _interval_contains(start, sweep, *support.limits[:2]):
        max_delta, role = 0., 'unclamped-azimuth'
    else:
        start, sweep, max_delta, role = _bounded_equatorial_azimuth(start, sweep, *support.limits[:2])
    if expected_role is not None and role != expected_role:
        raise ValueError('The equatorial spline now clamps a different sector boundary.')
    latitude, ring = _sector_parallel_latitude(support, spans, max_delta)
    if expected_ring is not None and ring != expected_ring:
        raise ValueError('The equatorial spline now uses a different toroidal ring or rim.')
    if role == 'unclamped-azimuth' and '-minor-' not in ring:
        raise ValueError(f'The {source_label} no longer needs a {trim_label} boundary clamp.')
    axes = support.axes
    center = axes.center + axes.normal * (support.radius * math.sin(latitude))
    radius = support.core + support.radius * math.cos(latitude)
    if abs(sweep) * radius <= support.tolerance:
        raise ValueError('The segment projects to a point, not a curve.')
    result = _curve_arc(center, axes.x, axes.y, radius, start, sweep, support.tolerance)
    return _verify_round_curve_on_face(result, face, support), role, ring


def _unique(values):
    output = []
    for value in sorted(values):
        if not output or value - output[-1] > 1.e-10:
            output.append(value)
        elif value == 1.:
            output[-1] = 1.
    return output


def _station_signs(span, projection):
    derivative = _rational_derivative(projection * span.weights, span.weights)
    threshold = max(1.e-14, float(np.max(np.abs(derivative))) * 1.e-12)
    cuts = _unique((0., *_roots(derivative), 1.))
    if len(cuts) > 128:
        raise ValueError('The closest generator exceeds the native spline event budget.')
    signs = set()
    for start, end in zip(cuts, cuts[1:]):
        value = float(_evaluate(derivative, (start + end) / 2.))
        if abs(value) > threshold:
            signs.add(1 if value > 0 else -1)
        elif abs(float(_evaluate(projection * span.weights, end) / _evaluate(span.weights, end)
                       - _evaluate(projection * span.weights, start) / _evaluate(span.weights, start))) > _MIN:
            raise ValueError('The closest generator direction is numerically ambiguous.')
    return signs


def _generator_result(source, support, azimuth, ray, spans, *, radial_cosine=1.):
    u0, u1, v0, v1 = support.limits
    if not _interval_contains(azimuth, 0., u0, u1):
        raise ValueError(_RIM_ERROR)
    if source.is_closed:
        raise ValueError('Choose an open spline with a monotone closest generator.')
    sine, cosine = support.generator

    def v(span):
        return (span.xy[:, 0] * radial_cosine - support.radius) * sine + span.xy[:, 1] * cosine

    projected = [(span, v(span)) for span in spans]
    signs = set().union(*(_station_signs(span, values) for span, values in projected))
    if len(signs) != 1:
        raise ValueError('The spline collapses or reverses its closest generator direction.')
    start, end = projected[0][1][0], projected[-1][1][-1]
    if (end - start) * signs.pop() <= _MIN:
        raise ValueError('The closest generator did not retain the directed spline endpoints.')

    def point(parameter):
        p = min(v1, max(v0, float(parameter)))
        radius = support.radius + p * sine
        if radius <= support.tolerance:
            raise ValueError('Choose a conical generator away from the apex.')
        return support.axes.center + ray * radius + support.axes.normal * (p * cosine)

    first, last = map(point, (start, end))
    if (last - first).length <= support.tolerance:
        raise ValueError('The segment projects to a point, not a curve.')
    return cad.Edge.make_line(first, last)


def _trimmed_parameter(value, lower, upper, tolerance, *, periodic):
    if periodic:
        center = (lower + upper) * .5
        value += round((center - value) / math.tau) * math.tau
    if not lower - tolerance <= value <= upper + tolerance:
        raise ValueError(_RIM_ERROR)
    return min(upper, max(lower, value))


def _verify_round_curve_on_face(result, face, support, azimuth=None):
    # Euclidean extrema may miss the stationary point on a trimmed toroidal
    # face and return a rim instead. Evaluate the certified native UV position
    # and the actual trimming wires, independently of the extrema search.
    adaptor = BRepAdaptor_Surface(face.wrapped, True)
    u0, u1, v0, v1 = support.limits
    for t in (0., .13, .31, .56, .79, 1.):
        point = result.position_at(t)
        x, y, z = support.axes.coords(point)
        u = _trimmed_parameter(math.atan2(y, x) if azimuth is None else azimuth, u0, u1, 3.e-9, periodic=True)
        radius = math.hypot(x, y)
        if support.generator is None:
            v = math.atan2(z, radius - support.core)
            v = _trimmed_parameter(v, v0, v1, 3.e-9, periodic=adaptor.IsVPeriodic())
        else:
            sine, cosine = support.generator
            v = (radius - support.radius) * sine + z * cosine
            v = _trimmed_parameter(v, v0, v1, support.tolerance, periodic=False)
        witness = cad.Vector(adaptor.Value(u, v).Coord())
        state = BRepClass_FaceClassifier(face.wrapped, gp_Pnt2d(u, v), 1.e-8).State()
        if (witness - point).length > support.tolerance or state not in (TopAbs_IN, TopAbs_ON):
            raise ValueError(_RIM_ERROR)
    return result


def closest_spline_on_round_meridian(source, face, *, expected_mode=None):
    if expected_mode is not None and MERIDIAN_SPLINE_MODES_BY_KIND.get(face.geom_type) != expected_mode:
        raise ValueError('The selected spline meridian projection support changed type.')
    support = _support(face)
    azimuth, ray, spans = _meridian(source, support)
    result = (_circular_result(source, support, azimuth, ray, spans) if support.generator is None
              else _generator_result(source, support, azimuth, ray, spans))
    return _verify_round_curve_on_face(result, face, support, azimuth)


def _rim_meridian_trace(source, face):
    support = _support(face)
    azimuth, ray, spans = _meridian(source, support)
    if not _interval_contains(azimuth, 0., *support.limits[:2]):
        if face.geom_type == cad.GeomType.TORUS:
            raise ValueError('The spline meridian does not lie within the selected torus azimuth bounds.')
        raise ValueError('The spline meridian does not lie within the selected sphere azimuth bounds.')
    if support.core:
        spans = tuple(RadialSplineSpan(span.xy - (support.core, 0.), span.weights, 0.) for span in spans)
    start, sweep = _circular_trace(source, spans, support.tolerance,
                                  ambiguous='Closest Point is ambiguous on the center of the selected meridian.')
    return support, azimuth, ray, start, sweep


def meridian_rim_clamp_mode(source, face):
    mode = MERIDIAN_RIM_SPLINE_MODES_BY_KIND.get(face.geom_type)
    if mode is None:
        return None
    if mode == SPHERE_MERIDIAN_CLAMP:
        lo, hi = _support(face).limits[2:]
        if lo <= -math.pi / 2. + _MIN or hi >= math.pi / 2. - _MIN:
            # Leave full spheres and polar caps to the existing modes.
            return None
    support, _, _, start, sweep = _rim_meridian_trace(source, face)
    return None if _interval_contains(start, sweep, *support.limits[2:]) else mode


def _rim_meridian_arc(source, face, expected_role, *, sphere):
    support, azimuth, ray, start, sweep = _rim_meridian_trace(source, face)
    lower, upper = support.limits[2:]
    if sphere and (lower <= -math.pi / 2. + _MIN or upper >= math.pi / 2. - _MIN):
        raise ValueError('Choose a spherical band or sector bounded away from both poles.')
    # The radial coordinate of a ring torus, or of this nonpolar spherical
    # band, is positive. Its in-range azimuth optimizes the distance at
    # every other fixed parameter. What remains is an exact closest arc;
    # outside plateaus collapse to physical rim points with no extra edge.
    source_name, trim_name = ('spherical meridian spline', 'latitude rim') if sphere else (
        'torus meridian spline', 'minor rim')
    first, bounded, _, role = _bounded_angular_clamp(start, sweep, lower, upper, source_name, trim_name)
    role = ('latitude-' if sphere else 'minor-') + role
    if abs(bounded) <= _MIN:
        if sphere:
            raise ValueError('The closest spherical meridian spline collapses to a latitude rim point.')
        raise ValueError('The closest torus meridian spline collapses to a minor rim point.')
    if expected_role is not None and role != expected_role:
        if sphere:
            raise ValueError('The closest spherical meridian spline now reaches different latitude rims.')
        raise ValueError('The closest torus meridian spline now reaches different minor rims.')
    center = support.axes.center + ray * support.core
    arc = _curve_arc(center, ray, support.axes.normal, support.radius, first, bounded, support.tolerance)
    return _verify_round_curve_on_face(arc, face, support, azimuth), role


def closest_spline_on_torus_minor_rims(source, face, *, expected_role=None):
    if face.geom_type != cad.GeomType.TORUS:
        raise ValueError('Choose a regular ring torus for a minor-rim spline projection.')
    return _rim_meridian_arc(source, face, expected_role, sphere=False)


def closest_spline_on_sphere_latitude_rims(source, face, *, expected_role=None):
    if face.geom_type != cad.GeomType.SPHERE:
        raise ValueError('Choose a regular sphere for a latitude-rim spline projection.')
    return _rim_meridian_arc(source, face, expected_role, sphere=True)


def _sector_status(azimuth, low, high, *, ambiguity='The spline is equally close to both sector side boundaries.'):
    width = high - low
    tolerance = 2.e-9
    if width >= math.tau - tolerance:
        return None
    missing = math.tau - width
    cut = low - missing / 2.
    unwrapped = cut + (azimuth - cut) % math.tau
    if abs(math.remainder(azimuth - cut, math.tau)) <= tolerance:
        raise ValueError(ambiguity)
    if unwrapped < low - tolerance:
        return low, 'start'
    if unwrapped > high + tolerance:
        return high, 'end'
    return None


def sector_spline_side_mode(source, face):
    """Select the side recipe only outside a regular finite sector's azimuth."""
    mode = SECTOR_SPLINE_MODES_BY_KIND.get(face.geom_type)
    if mode is None:
        return None
    support = _support(face)
    x, y, _ = support.axes.coords(source.position_at(0.))
    if math.hypot(x, y) <= support.tolerance:
        return None
    return mode if _sector_status(math.atan2(y, x), *support.limits[:2]) is not None else None


def _circular_sector_side(source, support, side_ray, spans, cosine):
    # Orthogonal projection into the chosen meridian plane subtracts
    # the same perpendicular squared distance for every candidate point.
    # On a ring torus the minor circle is centered at the major radius,
    # so subtract that radius only after projecting into the side plane.
    mapped = tuple(RadialSplineSpan(
        np.column_stack((span.xy[:, 0] * cosine - support.core, span.xy[:, 1])),
        span.weights, 0.) for span in spans)
    start, sweep = _circular_trace(source, mapped, support.tolerance,
                                  ambiguous='Closest Point is ambiguous on the center of the selected meridian.')
    _, _, low, high = support.limits
    width = high - low
    if width < math.tau - 2.e-9:
        tolerance = 2.e-9
        cut = low - (math.tau - width) / 2.
        first = cut + (start - cut) % math.tau
        last = first + sweep
        if min(first, last) <= cut + tolerance or max(first, last) >= cut + math.tau - tolerance:
            raise ValueError('The spline is equally close to both end rims along the sector side.')
        start = min(high, max(low, first))
        sweep = min(high, max(low, last)) - start
    if abs(sweep) <= _MIN or abs(sweep) * support.radius <= support.tolerance:
        raise ValueError('The segment projects to a point, not a curve.')
    center = support.axes.center + side_ray * support.core
    return _curve_arc(center, side_ray, support.axes.normal, support.radius, start, sweep, support.tolerance)


def closest_spline_on_sector_side(source, face, *, expected_mode, expected_side=None):
    if SECTOR_SPLINE_MODES_BY_KIND.get(face.geom_type) != expected_mode:
        raise ValueError('The selected spline sector support changed type.')
    support = _support(face)
    azimuth, _, spans = _meridian(source, support)
    selected = _sector_status(azimuth, *support.limits[:2])
    if selected is None:
        raise ValueError('The spline no longer projects onto a sector side boundary.')
    side_angle, role = selected
    if expected_side is not None and role != expected_side:
        raise ValueError('The spline now projects onto the other sector side boundary.')
    # For every positive source radius r and target radius R, minimizing
    # r² + R² - 2rR*cos(delta) chooses the same unique angular side. In
    # that side plane, use r*cos(delta) before projecting along the sloped
    # conical generator; cylinder station is independent of radial offset.
    cosine = math.cos(azimuth - side_angle)
    ray = support.axes.radial(side_angle)
    result = (_circular_sector_side(source, support, ray, spans, cosine) if support.generator is None else
              _generator_result(source, support, side_angle, ray, spans, radial_cosine=cosine))
    return _verify_round_curve_on_face(result, face, support, side_angle), role
