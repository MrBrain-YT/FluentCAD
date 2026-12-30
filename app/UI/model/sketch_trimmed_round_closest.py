"""Certified single-arc Closest Point for regular trimmed spheres and ring tori."""

from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface

from UI.model.conical_surface_offset import conical_sector
from UI.model.cylindrical_surface_offset import cylindrical_rectangle

from UI.model.round_surface_thicken import round_wall
from UI.model.toroidal_surface_tools import toroidal_trim


TORUS_LINE_CLOSEST = 'closest_torus'
TORUS_CIRCLE_CLOSEST = 'closest_circle_torus'
SPHERE_PATCH_LINE_CLOSEST = 'closest_patch_sphere'
SPHERE_PATCH_CIRCLE_CLOSEST = 'closest_circle_patch_sphere'
CONE_PATCH_CIRCLE_CLOSEST = 'closest_circle_patch_cone'
CYLINDER_PATCH_CIRCLE_CLOSEST = 'closest_circle_patch_cylinder'
VECTOR_PATCH_SPHERE_ENTER = 'vector_patch_sphere_enter'
VECTOR_PATCH_SPHERE_EXIT = 'vector_patch_sphere_exit'
VECTOR_PATCH_SPHERE_MODES = (VECTOR_PATCH_SPHERE_ENTER, VECTOR_PATCH_SPHERE_EXIT)
ROUND_PATCH_PROJECTION_MODES = (TORUS_LINE_CLOSEST, TORUS_CIRCLE_CLOSEST, SPHERE_PATCH_LINE_CLOSEST,
                                SPHERE_PATCH_CIRCLE_CLOSEST, CONE_PATCH_CIRCLE_CLOSEST, CYLINDER_PATCH_CIRCLE_CLOSEST)
NEW_ROUND_PATCH_ARCHIVE_MODES = (*ROUND_PATCH_PROJECTION_MODES, *VECTOR_PATCH_SPHERE_MODES)
ROUND_PATCH_PROJECTION_VERSION = 266
_RIM_ERROR = 'The closest curve crosses the selected face boundary. Split the source before projecting.'
_TOL_ANGLE = 3.e-9


@dataclass(frozen=True, slots=True)
class NativeAxes:
    center: cad.Vector
    x: cad.Vector
    y: cad.Vector
    normal: cad.Vector

    @classmethod
    def of(cls, support):
        position = support.Position()
        return cls(*(cad.Vector(getter().Coord()) for getter in
                     (support.Location, position.XDirection, position.YDirection, position.Direction)))

    def coords(self, point):
        point = point - self.center
        return point.dot(self.x), point.dot(self.y), point.dot(self.normal)

    def radial(self, angle):
        return self.x * math.cos(angle) + self.y * math.sin(angle)


def _interval_contains(start, sweep, low, high):
    """Check an entire directed angular interval, including ranges across a seam."""
    if high - low >= math.tau - _TOL_ANGLE:
        return True
    least, most = sorted((start, start + sweep))
    center = (least + most) / 2.
    reference = (low + high) / 2.
    shift = round((reference - center) / math.tau) * math.tau
    return low - _TOL_ANGLE <= least + shift and most + shift <= high + _TOL_ANGLE


def _relative_2d(a, b):
    return math.atan2(a[0] * b[1] - a[1] * b[0], a[0] * b[0] + a[1] * b[1])


def _clamp_parameter(p, q):
    x, y = (v - u for u, v in zip(p, q, strict=True))
    norm = x*x + y*y
    return 0. if not norm else min(1., max(0., -(p[0]*x + p[1]*y) / norm))


def _minimum_radius(p, q):
    t = _clamp_parameter(p, q)
    return math.hypot(*(a + t*(b-a) for a, b in zip(p, q, strict=True)))


def _curve_arc(center, first_axis, second_axis, radius, start, sweep, tolerance, *, verify=()):
    if not math.isfinite(radius) or radius <= tolerance or radius * abs(sweep) <= tolerance:
        raise ValueError('The segment projects to a point, not a curve.')
    closed = math.isclose(abs(sweep), math.tau, rel_tol=0., abs_tol=1.e-10)
    sign = math.copysign(1., sweep)
    x_dir = first_axis * math.cos(start) + second_axis * math.sin(start)
    normal = first_axis.cross(second_axis).normalized() * sign
    plane = cad.Plane(center, x_dir=x_dir, z_dir=normal)
    if closed:
        result = cad.Edge.make_circle(radius, plane=plane)
    else:
        result = cad.Edge.make_circle(radius, plane=plane, start_angle=0., end_angle=math.degrees(abs(sweep)))
    if (result.geom_type != cad.GeomType.CIRCLE or not result.is_valid or result.is_closed != closed
            or abs(result.length - radius * abs(sweep)) > max(tolerance, radius * 1.e-9)):
        raise ValueError('Could not construct a verified directed circular projection.')
    if not verify:
        verify = (0., .25, .5, .75) if closed else (0., .25, .5, .75, 1.)
    for t in verify:
        angle = start + t * sweep
        expected = center + radius * (first_axis * math.cos(angle) + second_axis * math.sin(angle))
        if (result.position_at(t) - expected).length > tolerance:
            raise ValueError('Could not construct a verified directed circular projection.')
    return result


def _coaxial_circle(edge, axes, tolerance):
    if edge.geom_type != cad.GeomType.CIRCLE:
        raise ValueError('Choose a named circular arc or circle for this projection.')
    native = BRepAdaptor_Curve(edge.wrapped).Circle()
    radius = native.Radius()
    center = cad.Vector(native.Location().Coord())
    x, y, z = axes.coords(center)
    normal = cad.Vector(native.Axis().Direction().Coord())
    if (math.hypot(x, y) > tolerance or normal.cross(axes.normal).length > _TOL_ANGLE
            or not math.isfinite(radius) or radius <= tolerance):
        raise ValueError('The circular source must share the rotation axis of the selected face.')
    px, py, _ = axes.coords(edge.position_at(0.))
    tangent = edge.tangent_at(0.)
    first = px * axes.x + py * axes.y
    signed = first.cross(tangent).dot(axes.x.cross(axes.y))
    if abs(signed) <= tolerance:
        raise ValueError('Could not preserve the circular source direction.')
    sweep = math.copysign(math.tau if edge.is_closed else edge.length / radius, signed)
    if not _TOL_ANGLE < abs(sweep) <= math.tau + _TOL_ANGLE:
        raise ValueError('Could not preserve the circular source direction.')
    return radius, z, math.atan2(py, px), sweep


def _verify_face(result, face, tolerance):
    for t in (0., .13, .31, .56, .79, 1.):
        vertex = cad.Vertex(*result.position_at(t))
        if face.distance_to(vertex) > 2. * tolerance:
            raise ValueError(_RIM_ERROR)
    return result


def closest_on_torus(edge, face, *, circle=False):
    """Keep exact parallels or meridians if the true nearest curve lies on the trim.

    At every off-axis point, minimizing over azimuth sets u to the source
    azimuth: R+r*cos(v) is strictly positive for all v on a ring torus.
    The unique foot of the remaining 2D circle problem is radial from (R,0),
    except at that circle center (a point of the torus core).
    """
    ring = toroidal_trim(face)
    axes = NativeAxes.of(ring.model)
    u0, u1, v0, v1 = ring.bounds
    tol = ring.accuracy
    classification = max(1.e-9, min(tol * .05, 2.e-12 * (ring.major + ring.minor)))
    if circle:
        rho, height, u, sweep = _coaxial_circle(edge, axes, classification)
        if math.hypot(rho - ring.major, height) <= tol:
            raise ValueError('Closest Point is not unique on the core of the torus.')
        v = math.atan2(height, rho - ring.major)
    else:
        if edge.geom_type != cad.GeomType.LINE or edge.length <= tol:
            raise ValueError('Choose a nonzero straight sketch segment.')
        a, b = (axes.coords(edge.position_at(t)) for t in (0., 1.))
        horizontal_a, horizontal_b = a[:2], b[:2]
        ra, rb = math.hypot(*horizontal_a), math.hypot(*horizontal_b)
        low = _minimum_radius(horizontal_a, horizontal_b)
        if low <= tol:
            raise ValueError('Closest Point is not unique on the torus rotation axis.')
        u = math.atan2(a[1], a[0])
        sweep = _relative_2d(horizontal_a, horizontal_b)
        # A fixed radial half-plane produces a single minor-circle interval.
        # The roundoff threshold is in millimeters, not angle alone.
        if abs(sweep) * max(ra, rb) <= classification:
            first, last = (ra - ring.major, a[2]), (rb - ring.major, b[2])
            if _minimum_radius(first, last) <= tol:
                raise ValueError('Closest Point is not unique on the core of the torus.')
            v = math.atan2(first[1], first[0])
            v_sweep = _relative_2d(first, last)
            if not _interval_contains(u, 0., u0, u1) or not _interval_contains(v, v_sweep, v0, v1):
                raise ValueError(_RIM_ERROR)
            ray = axes.radial(u)
            result = _curve_arc(axes.center + ray * ring.major, ray, axes.normal, ring.minor, v, v_sweep, tol)
            return _verify_face(result, face, tol)
        if max(abs(a[2]), abs(b[2])) > classification:
            raise ValueError('Use a coaxial circle, a radial-plane line, or an equatorial line on a torus.')
        if low > ring.major + tol:
            v = 0.
        elif max(ra, rb) < ring.major - tol:
            v = math.pi
        else:
            raise ValueError('Closest Point is not unique on the core of the torus.')
    if not _interval_contains(u, sweep, u0, u1) or not _interval_contains(v, 0., v0, v1):
        raise ValueError(_RIM_ERROR)
    center = axes.center + axes.normal * (ring.minor * math.sin(v))
    result = _curve_arc(center, axes.x, axes.y, ring.major + ring.minor * math.cos(v), u, sweep, tol)
    return _verify_face(result, face, tol)


def _latitude_bounds(a, b):
    """Analyze z/length over the complete segment; its derivative has one root."""
    d = tuple(q - p for p, q in zip(a, b, strict=True))
    aa = sum(x*x for x in a)
    ad = sum(x*y for x, y in zip(a, d, strict=True))
    dd = sum(x*x for x in d)
    constant = d[2] * aa - a[2] * ad
    slope = d[2] * ad - a[2] * dd
    critical = -constant / slope if slope else -1.
    candidates = (0., critical, 1.) if 0. < critical < 1. else (0., 1.)
    angles = []
    for t in candidates:
        x, y, z = (p + t*q for p, q in zip(a, d, strict=True))
        angles.append(math.atan2(z, math.hypot(x, y)))
    return min(angles), max(angles)


def _trig_extrema(coefficients, angle):
    """Exact range of A+B*cos(t)+C*sin(t) for 0 <= t <= angle."""
    constant, cosine, sine = coefficients
    phase = math.atan2(sine, cosine) % math.tau
    critical = (phase, (phase + math.pi) % math.tau)
    candidates = (0., angle, *(p for p in critical if 0. < p < angle))
    out = tuple(constant + cosine * math.cos(t) + sine * math.sin(t) for t in candidates)
    return min(out), max(out)


def _trig_zeroes(coefficients, angle):
    """Return all isolated roots; a line that vanishes identically adds no cuts."""
    constant, cosine, sine = coefficients
    amplitude = math.hypot(cosine, sine)
    if amplitude == 0. or abs(constant) > amplitude:
        return ()
    phase = math.atan2(sine, cosine)
    offset = math.acos(-constant / amplitude)
    roots = {t for t in ((phase + offset) % math.tau, (phase - offset) % math.tau) if 0. < t < angle}
    return tuple(sorted(roots))


def _circular_azimuth_contained(center, first, second, length, axes, low, high):
    if high - low >= math.tau - _TOL_ANGLE:
        return True
    c = axes.coords(center)[:2]
    a = first.dot(axes.x), first.dot(axes.y)
    b = second.dot(axes.x), second.dot(axes.y)
    # Membership in a non-full angular interval changes only across one of
    # its two delimiting rays (or at the origin). Split at all roots of their
    # containing lines, including the opposite rays. A midpoint per piece
    # suffices because no sign can change within the piece.
    cuts = {0., length}
    for angle in (low, high):
        normal = -math.sin(angle), math.cos(angle)
        dots = tuple(pair[0]*normal[0] + pair[1]*normal[1] for pair in (c, a, b))
        cuts.update(_trig_zeroes(dots, length))
    cuts = sorted(cuts)
    samples = (*cuts, *(start + (end - start) * .5 for start, end in zip(cuts[:-1], cuts[1:], strict=True)))
    for t in samples:
        x, y = (p + q * math.cos(t) + r * math.sin(t) for p, q, r in zip(c, a, b, strict=True))
        if not _interval_contains(math.atan2(y, x), 0., low, high):
            return False
    return True


def _sphere_circle_projection(edge, face, axes, limits, radius, tolerance):
    if edge.geom_type != cad.GeomType.CIRCLE:
        raise ValueError('Choose a named circular arc or circle for this projection.')
    native = BRepAdaptor_Curve(edge.wrapped).Circle()
    source_center = cad.Vector(native.Location().Coord())
    source_axis = cad.Vector(native.Axis().Direction().Coord())
    offset = source_center - axes.center
    station = offset.dot(source_axis)
    if (offset - station * source_axis).length > max(1.e-9, radius*2.e-12):
        raise ValueError('The axis of the sketch circle must pass through the sphere center.')
    source_radius = native.Radius()
    if source_radius <= tolerance:
        raise ValueError('The segment projects to a point, not a curve.')
    scale = radius / math.hypot(source_radius, station)
    center = axes.center + source_axis * (station * scale)
    first = (edge.position_at(0.) - source_center).normalized()
    direction = edge.tangent_at(0.)
    second = (direction - first * direction.dot(first)).normalized()
    sweep = math.tau if edge.is_closed else edge.length / source_radius
    circle_radius = source_radius * scale
    u0, u1, v0, v1 = limits
    scaled_first, scaled_second = first * circle_radius, second * circle_radius
    lower, upper = _trig_extrema(((center - axes.center).dot(axes.normal), scaled_first.dot(axes.normal),
                                 scaled_second.dot(axes.normal)), sweep)
    if lower < radius * math.sin(v0) - tolerance or upper > radius * math.sin(v1) + tolerance:
        # A coaxial source entirely outside a latitude rim stays circular:
        # minimizing along latitude clamps one constant angle. Do not assume
        # that a partly outside inclined circle can be represented by one arc.
        if source_axis.cross(axes.normal).length > _TOL_ANGLE:
            raise ValueError(_RIM_ERROR)
        z = min(radius * math.sin(v1), max(radius * math.sin(v0), (lower + upper) / 2.))
        center = axes.center + axes.normal * z
        circle_radius = math.sqrt(max(0., radius*radius - z*z))
        lower = upper = z
        scaled_first, scaled_second = first * circle_radius, second * circle_radius
    if u1 - u0 < math.tau - _TOL_ANGLE and max(abs(lower), abs(upper)) >= radius - tolerance:
        raise ValueError('Split the source before crossing the trimmed sphere pole direction.')
    if not _circular_azimuth_contained(center, scaled_first, scaled_second, sweep, axes, u0, u1):
        raise ValueError(_RIM_ERROR)
    result = _curve_arc(center, first, second, circle_radius, 0., sweep, tolerance)
    return _verify_face(result, face, tolerance)


def closest_on_sphere_patch(edge, face, *, circle=False):
    """Use the exact radial closest curve; clamp only wholly outside latitude runs."""
    wall = round_wall(face)
    if wall.kind != cad.GeomType.SPHERE:
        raise ValueError('Choose a regular spherical band, cap or sector without additional cuts.')
    axes = NativeAxes.of(wall.adaptor.Sphere())
    u0, u1, v0, v1 = wall.limits
    radius = wall.radius
    tolerance = max(4.e-7, radius * 3.e-9)
    if circle:
        return _sphere_circle_projection(edge, face, axes, wall.limits, radius, tolerance)
    if edge.geom_type != cad.GeomType.LINE:
        raise ValueError('Choose a nonzero straight sketch segment.')
    p, q = (edge.position_at(t) for t in (0., 1.))
    a, b = axes.coords(p), axes.coords(q)
    if _minimum_radius(a[:2], b[:2]) <= tolerance:
        raise ValueError('Split the source before crossing the trimmed sphere pole direction.')
    low, high = _latitude_bounds(a, b)
    start, sweep = math.atan2(a[1], a[0]), _relative_2d(a[:2], b[:2])
    if not _interval_contains(start, sweep, u0, u1):
        raise ValueError(_RIM_ERROR)
    if high < v0 - _TOL_ANGLE or low > v1 + _TOL_ANGLE:
        rim = v0 if high < v0 else v1
        center = axes.center + axes.normal * (radius * math.sin(rim))
        result = _curve_arc(center, axes.x, axes.y, radius * math.cos(rim), start, sweep, tolerance)
    else:
        if low < v0 - _TOL_ANGLE or high > v1 + _TOL_ANGLE:
            raise ValueError(_RIM_ERROR)
        # The source line and center span the plane of a great circle.
        # An antipode cannot be reached without crossing the axis.
        ray_a, ray_b = (point - axes.center for point in (p, q))
        first, last = ray_a.normalized(), ray_b.normalized()
        cross = first.cross(last)
        angle = math.atan2(cross.length, first.dot(last))
        if angle * radius <= tolerance or cross.length <= 1.e-12:
            raise ValueError('The segment projects to a point, not a curve.')
        second = cross.normalized().cross(first)
        result = _curve_arc(axes.center, first, second, radius, 0., angle, tolerance)
    return _verify_face(result, face, tolerance)


def closest_circle_on_radial_patch(edge, face):
    """Coaxial circular arcs on regular conical or cylindrical sectors.

    Once azimuth is fixed, a cylinder or cone is a finite generator in the
    radial half-plane. Orthogonal projection to the generator followed by
    clamping is its unique closest point, including when it is on a rim.
    """
    if face.geom_type == cad.GeomType.CYLINDER:
        support, _, _, _, _ = cylindrical_rectangle(face)
        adaptor = BRepAdaptor_Surface(face.wrapped, True)
        u0, u1, v0, v1 = (adaptor.FirstUParameter(), adaptor.LastUParameter(),
                           adaptor.FirstVParameter(), adaptor.LastVParameter())
        reference = support.Radius()
        sine, cosine = 0., 1.
    elif face.geom_type == cad.GeomType.CONE:
        support, (u0, u1, v0, v1), _, _, _, _ = conical_sector(face)
        reference = support.RefRadius()
        sine, cosine = math.sin(support.SemiAngle()), math.cos(support.SemiAngle())
    else:
        raise ValueError('Choose one regularly trimmed cylinder or cone for the circular projection.')
    axes = NativeAxes.of(support)
    rho, height, start, sweep = _coaxial_circle(edge, axes, max(1.e-9, 2.e-12 * abs(reference)))
    if not _interval_contains(start, sweep, u0, u1):
        raise ValueError(_RIM_ERROR)
    distance = min(v1, max(v0, height * cosine + (rho - reference) * sine))
    radius = reference + distance * sine
    tolerance = max(4.e-7, radius * 3.e-9)
    center = axes.center + axes.normal * (distance * cosine)
    result = _curve_arc(center, axes.x, axes.y, radius, start, sweep, tolerance)
    return _verify_face(result, face, tolerance)


@dataclass(frozen=True, slots=True)
class CylinderArcAngularClamp:
    edge: cad.Edge
    angular_ends: tuple[str | None, str | None]
    axial_rim: str | None


def closest_angular_clamped_cylinder_arc(edge, face):
    """Exact nonconstant image of a coaxial arc with a clipped angular end.

    At each source point the squared Euclidean distance separates into
    (z-height)^2 and R^2 + rho^2 - 2*R*rho*cos(u-angle). The unique optimizer
    clamps height independently and clamps unwrapped azimuth to the sector.
    The missing-sector bisector splits the two different nearest generators;
    a source that hits that ray cannot be represented by one unique result.
    """
    if not isinstance(edge, cad.Edge) or not edge.is_valid or edge.geom_type != cad.GeomType.CIRCLE or edge.is_closed:
        raise ValueError('Choose one valid open circular arc for angular clamping.')
    support, _, full, _, _ = cylindrical_rectangle(face)
    if full:
        raise ValueError('Angular clamping needs an open cylindrical sector.')
    params = BRepAdaptor_Surface(face.wrapped, True)
    low, high = params.FirstUParameter(), params.LastUParameter()
    bottom, top = params.FirstVParameter(), params.LastVParameter()
    axes = NativeAxes.of(support)
    radius = support.Radius()
    source_radius, source_z, start, sweep = _coaxial_circle(edge, axes, max(1.e-9, radius * 2.e-12))
    if not all(map(math.isfinite, (source_radius, source_z, start, sweep))):
        raise ValueError('The circular source has nonfinite coordinates.')
    gap = math.tau - (high - low)
    cut = low - gap * .5
    start = cut + (start - cut) % math.tau
    stop = start + sweep
    if min(start, stop) <= cut + _TOL_ANGLE or max(start, stop) >= cut + math.tau - _TOL_ANGLE:
        raise ValueError('Closest Point is ambiguous between the two angular sector boundaries.')
    begin, end = (min(high, max(low, value)) for value in (start, stop))
    bands = tuple('lower' if u < low - _TOL_ANGLE else 'upper' if u > high + _TOL_ANGLE else None
                  for u in (start, stop))
    tolerance = max(4.e-7, 3.e-9 * radius)
    if radius * abs(end - begin) <= tolerance:
        raise ValueError('The arc projects to a point on one sector boundary, not a curve.')
    if not any(bands):
        raise ValueError('The arc does not cross an angular boundary; use the ordinary radial projection.')

    height = min(top, max(bottom, source_z))
    rim = 'lower' if source_z <= bottom else 'upper' if source_z >= top else None
    center = axes.center + axes.normal * height
    result = _curve_arc(center, axes.x, axes.y, radius, begin, end - begin, tolerance)
    native = BRepAdaptor_Curve(result.wrapped).Circle()
    if (abs(native.Radius() - radius) > tolerance
            or (cad.Vector(native.Location().Coord()) - center).length > tolerance):
        raise ValueError('The angular projection did not preserve the exact cylindrical circle.')
    for station, angle in ((0., begin), (1., end)):
        point = cad.Vector(params.Value(angle, height).Coord())
        if (result.position_at(station) - point).length > tolerance:
            raise ValueError('The angular projection did not retain the selected native sector endpoint.')
    return CylinderArcAngularClamp(_verify_face(result, face, tolerance), bands, rim)


def _ray_patch_eligibility(axes, coefficients, face_limits, forward, angle, radius, epsilon):
    """Partition one root by exact trim and forward-boundary events."""
    u0, u1, v0, v1 = face_limits
    center, first, second = coefficients
    coords = (axes.coords(center), (first.dot(axes.x), first.dot(axes.y), first.dot(axes.normal)),
              (second.dot(axes.x), second.dot(axes.y), second.dot(axes.normal)))
    lower, upper = radius * math.sin(v0), radius * math.sin(v1)
    vertical = tuple(row[2] for row in coords)
    cuts = {0., angle}
    for z in (lower, upper):
        cuts.update(_trig_zeroes((vertical[0] - z, *vertical[1:]), angle))
    cuts.update(_trig_zeroes(forward, angle))
    whole_ring = u1 - u0 >= math.tau - _TOL_ANGLE
    if not whole_ring:
        for u in (u0, u1):
            cuts.update(_trig_zeroes(tuple(-math.sin(u)*x + math.cos(u)*y for x, y, z in coords), angle))
    cuts = sorted(cuts)
    intervals = tuple(a + (b-a)*.5 for a, b in zip(cuts[:-1], cuts[1:], strict=True))
    states = []
    for t in (*cuts, *intervals):
        c, s = math.cos(t), math.sin(t)
        x, y, z = (k + p*c + q*s for k, p, q in zip(*coords, strict=True))
        forward_value = forward[0] + forward[1]*c + forward[2]*s
        valid = lower - epsilon <= z <= upper + epsilon and forward_value >= -epsilon
        if valid and not whole_ring:
            # A pole belongs to every native meridian ending there; the
            # same tolerance is also used in the independent face witness.
            valid = math.hypot(x, y) <= epsilon or _interval_contains(math.atan2(y, x), 0., u0, u1)
        states.append(valid)
    return all(states), any(states)


def vector_on_sphere_patch(edge, face, direction, *, expected_mode=None):
    """First forward hit on a regular trimmed sphere along all source rays.

    Each root has an exact circle parameterization. A near branch may be
    skipped only when it never hits the selected face in the forward sense.
    Mixing roots along one source segment is rejected, even if both
    endpoints would individually project onto the same disjoint branch.
    """
    from UI.model.sketch_round_vector import _normalized_ray

    if edge.geom_type != cad.GeomType.LINE or not edge.is_valid:
        raise ValueError('Spherical Along Vector requires a named straight segment.')
    wall = round_wall(face)
    if wall.kind != cad.GeomType.SPHERE:
        raise ValueError('Choose a regular spherical band, cap or sector without additional cuts.')
    axes = NativeAxes.of(wall.adaptor.Sphere())
    radius = wall.radius
    tolerance = max(4.e-7, radius * 3.e-9)
    ray = _normalized_ray(direction)
    p, q = (edge.position_at(t) - axes.center for t in (0., 1.))
    p_along, q_along = p.dot(ray), q.dot(ray)
    pa, pb = p - ray * p_along, q - ray * q_along
    delta = pb - pa
    if delta.length <= tolerance:
        raise ValueError('The spherical projection collapses to a point.')
    if max(p.length, q.length, radius) > 100_000.:
        raise ValueError('The geometry exceeds the bounded spherical projection range.')
    transverse = delta.normalized()
    y0, y1 = pa.dot(transverse), pb.dot(transverse)
    center = axes.center + pa - transverse * y0
    distance = (center - axes.center).length
    if distance >= radius - tolerance:
        raise ValueError('The source sweep misses or grazes the sphere.')
    r = math.sqrt((radius - distance) * (radius + distance))
    if max(abs(y0), abs(y1)) >= r - tolerance:
        raise ValueError('At least one ray misses or grazes the sphere.')
    start, end = math.asin(y0 / r), math.asin(y1 / r)
    angle = end - start
    cosine, sine = math.cos(start), math.sin(start)
    slope = (q_along - p_along) / (y1 - y0)
    for sign, mode in ((-1., VECTOR_PATCH_SPHERE_ENTER), (1., VECTOR_PATCH_SPHERE_EXIT)):
        first = (ray * (sign * cosine) + transverse * sine) * r
        second = (-ray * (sign * sine) + transverse * cosine) * r
        forward = (slope * y0 - p_along, r*(sign*cosine - slope*sine), r*(-sign*sine - slope*cosine))
        everywhere, at_least_one = _ray_patch_eligibility(
            axes, (center, first, second), wall.limits, forward, angle, radius, tolerance)
        if everywhere:
            if expected_mode is not None and mode != expected_mode:
                raise ValueError('The original forward spherical intersection branch is no longer available.')
            result = _curve_arc(center, first / r, second / r, r, 0., angle, tolerance)
            return _verify_face(result, face, tolerance), mode
        if at_least_one:
            raise ValueError('The first forward hit changes branch or leaves the selected spherical trim.')
    raise ValueError('No forward projection reaches the selected spherical face.')
