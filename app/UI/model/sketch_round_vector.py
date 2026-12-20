"""Exact first forward sections of line sweeps against analytic round faces."""
import math

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.gp import gp_Ax2, gp_Circ, gp_Dir, gp_Elips, gp_Pnt

from UI.model.cylindrical_surface_offset import cylindrical_rectangle


VECTOR_CYLINDER_ENTER = 'vector_cylinder_enter'
VECTOR_CYLINDER_EXIT = 'vector_cylinder_exit'
VECTOR_CYLINDER_MODES = (VECTOR_CYLINDER_ENTER, VECTOR_CYLINDER_EXIT)
VECTOR_SPHERE_ENTER = 'vector_sphere_enter'
VECTOR_SPHERE_EXIT = 'vector_sphere_exit'
VECTOR_SPHERE_MODES = (VECTOR_SPHERE_ENTER, VECTOR_SPHERE_EXIT)
VECTOR_ROUND_MODES = (*VECTOR_CYLINDER_MODES, *VECTOR_SPHERE_MODES)
_MAX_DIMENSION = 100_000.
_EPS = 1.e-7


def _normalized_ray(direction):
    direction = cad.Vector(direction)
    if not math.isfinite(direction.length) or direction.length <= 1.e-10:
        raise ValueError('Enter a nonzero world XYZ direction vector.')
    return direction.normalized()


def complete_sphere(face):
    if face.geom_type != cad.GeomType.SPHERE or face.inner_wires() or not face.is_valid:
        raise ValueError('Choose a complete spherical face, not a sector or cap.')
    support = BRepAdaptor_Surface(face.wrapped, True)
    sphere = support.Sphere()
    radius = sphere.Radius()
    start, stop = support.FirstVParameter(), support.LastVParameter()
    if (not math.isfinite(radius) or not 1.e-6 < radius <= 1.e8
            or not math.isclose(support.LastUParameter() - support.FirstUParameter(), 2. * math.pi, abs_tol=1.e-9)
            or not math.isclose(start, -math.pi / 2., abs_tol=1.e-9)
            or not math.isclose(stop, math.pi / 2., abs_tol=1.e-9)
            or not math.isclose(face.area, 4. * math.pi * radius ** 2, rel_tol=1.e-9)):
        raise ValueError('Choose a complete spherical face, not a sector or cap.')
    return np.asarray(sphere.Location().Coord()), radius


def _trig_range(constant, cosine, sine, a, b):
    """Extrema including any interior stationary points on a finite arc."""
    lo, hi = sorted((a, b))
    def eval_value(t):
        return constant + cosine * math.cos(t) + sine * math.sin(t)

    values = [eval_value(lo), eval_value(hi)]
    phase = math.atan2(sine, cosine)
    start, stop = math.ceil((lo - phase) / math.pi), math.floor((hi - phase) / math.pi)
    values.extend(eval_value(phase + k * math.pi) for k in range(start, stop + 1))
    return min(values), max(values)


def _angular_eligibility(a, b, low, high, full, tolerance):
    if full:
        return True, True
    a, b = sorted((a, b))
    offset = math.floor((low - a) / math.tau)
    covered = overlaps = False
    for n in (offset - 1, offset, offset + 1, offset + 2):
        x, y = a + n * math.tau, b + n * math.tau
        covered |= x >= low - tolerance and y <= high + tolerance
        overlaps |= y >= low - tolerance and x <= high + tolerance
    return covered, overlaps


def _first_forward_branch(bounds, axial_low, axial_high, tolerance):
    """Never jump to the far support where part of the near branch is eligible."""
    for sign, contains_angle, overlaps_angle, axial, forward in bounds:
        all_valid = (contains_angle and axial[0] >= axial_low - tolerance
                     and axial[1] <= axial_high + tolerance and forward[0] >= -tolerance)
        if all_valid:
            return sign
        may_hit = (overlaps_angle and axial[1] >= axial_low - tolerance
                   and axial[0] <= axial_high + tolerance and forward[1] >= -tolerance)
        if may_hit:
            raise ValueError('The first forward hit changes branch or leaves the selected cylinder trim.')
    raise ValueError('No forward projection reaches the selected cylindrical face.')


def _native_section_arc(center, cosine, sine, t0, t1, tolerance):
    """SVD converts an exact affine image of a circle to one native conic."""
    axes, radii, phases = np.linalg.svd(np.asarray((tuple(cosine), tuple(sine))).T, full_matrices=False)
    major, minor = radii
    if not 1.e-6 < minor <= major <= _MAX_DIMENSION or major / minor > 1.e4:
        raise ValueError('The projected section has a degenerate or excessively long conic support.')
    frame = gp_Ax2(gp_Pnt(*tuple(center)), gp_Dir(*tuple(np.cross(axes[:, 0], axes[:, 1]))),
                   gp_Dir(*tuple(axes[:, 0])))
    is_circle = major - minor <= max(1.e-12, major * 1.e-13)
    curve = gp_Circ(frame, float((major + minor) / 2.)) if is_circle else gp_Elips(frame, float(major), float(minor))
    start_vector = phases @ np.asarray([math.cos(t0), math.sin(t0)])
    start = math.atan2(start_vector[1], start_vector[0])
    stop = start + float(np.linalg.det(phases)) * (t1 - t0)
    builder = BRepBuilderAPI_MakeEdge(curve, min(start, stop), max(start, stop))
    if not builder.IsDone():
        raise ValueError('Could not construct a native circular or elliptical projection.')
    result = cad.Edge(builder.Edge())
    if stop < start:
        result = result.reversed()
    expected = [center + cosine * math.cos(t) + sine * math.sin(t) for t in (t0, t1)]
    if (not result.is_valid or result.is_closed or result.length <= 1.e-6
            or any((result.position_at(i) - point).length > tolerance for i, point in enumerate(expected))):
        raise ValueError('The conic did not preserve the oriented projection interval.')
    return result


def project_line_along_vector_to_cylinder(edge, face, direction, *, expected_mode=None):
    """Intersect all rays from a named straight edge, retaining one exact branch."""
    if edge.geom_type != cad.GeomType.LINE or not edge.is_valid:
        raise ValueError('Cylindrical Along Vector requires a named straight segment.')
    try:
        cylinder, _, full, _, _ = cylindrical_rectangle(face)
    except ValueError as exc:
        raise ValueError('Cylindrical Along Vector needs a complete band or regular sector without holes.') from exc
    support = BRepAdaptor_Surface(face.wrapped, True)
    low, high = support.FirstUParameter(), support.LastUParameter()
    axial_low, axial_high = support.FirstVParameter(), support.LastVParameter()
    origin = cad.Vector(cylinder.Location().Coord())
    axis = cad.Vector(cylinder.Axis().Direction().Coord())
    radius = cylinder.Radius()
    given = _normalized_ray(direction)
    transverse = given - axis * given.dot(axis)
    if transverse.length <= 1.e-6:
        raise ValueError('The projection vector cannot run parallel to the cylinder axis.')
    ray = transverse.normalized()
    cross = axis.cross(ray).normalized()
    climb = given.dot(axis) / transverse.length
    first, last = (edge.position_at(t) - origin for t in (0., 1.))
    x0, x1 = first.dot(ray), last.dot(ray)
    y0, y1 = first.dot(cross), last.dot(cross)
    z0, z1 = first.dot(axis), last.dot(axis)
    if not all(math.isfinite(v) and abs(v) <= _MAX_DIMENSION
               for v in (radius, x0, x1, y0, y1, z0, z1, axial_low, axial_high)):
        raise ValueError('The geometry exceeds the bounded cylindrical projection range.')
    tolerance = max(_EPS, radius * 1.e-9)
    if max(abs(y0), abs(y1)) >= radius - tolerance:
        raise ValueError('At least one ray misses or grazes the cylinder.')
    theta0, theta1 = math.asin(y0 / radius), math.asin(y1 / radius)
    x_axis = cad.Vector(cylinder.Position().XDirection().Coord())
    y_axis = cad.Vector(cylinder.Position().YDirection().Coord())
    azimuth = math.atan2(ray.dot(y_axis), ray.dot(x_axis))
    angular_tol = tolerance / radius
    delta_y = y1 - y0
    constant = abs(delta_y) <= min(1.e-10, tolerance * .001)
    if constant:
        fixed_y = (y0 + y1) / 2.
        if abs(theta1 - theta0) * radius > tolerance * .01:
            raise ValueError('This narrow projection is too close to a tangency.')

        def evaluate(sign):
            x = sign * math.sqrt((radius - fixed_y) * (radius + fixed_y))
            angle = azimuth + math.atan2(fixed_y, x)
            z = tuple(p + climb * (x - q) for p, q in ((z0, x0), (z1, x1)))
            tail = x - x0, x - x1
            arc = (angle, angle)
            return arc, sorted(z), sorted(tail), (x, z)
    else:
        dx_dy = (x1 - x0) / delta_y
        dz_dy = (z1 - z0) / delta_y
        gradient = dz_dy - climb * dx_dy
        center_z = z0 - climb * x0 - gradient * y0

        def evaluate(sign):
            az0, az1 = ((azimuth + theta0, azimuth + theta1) if sign > 0 else
                        (azimuth + math.pi - theta0, azimuth + math.pi - theta1))
            z = _trig_range(center_z, climb * sign * radius, gradient * radius, theta0, theta1)
            tail = _trig_range(dx_dy * y0 - x0, sign * radius, -dx_dy * radius, theta0, theta1)
            return (az0, az1), z, tail, None

    branches = []
    for sign in (-1, 1):
        (a, b), z, tail, _ = evaluate(sign)
        angular = _angular_eligibility(a, b, low, high, full, angular_tol)
        branches.append((sign, *angular, z, tail))
    sign = _first_forward_branch(branches, axial_low, axial_high, tolerance)
    mode = VECTOR_CYLINDER_ENTER if sign < 0 else VECTOR_CYLINDER_EXIT
    if expected_mode is not None and mode != expected_mode:
        raise ValueError('The original forward cylindrical intersection branch is no longer available.')
    if constant:
        _, _, _, (x, z) = evaluate(sign)
        transverse_point = origin + ray * x + cross * fixed_y
        start, end = [transverse_point + axis * height for height in z]
        if (end - start).length <= 1.e-6:
            raise ValueError('The line projects to a point, not a generator.')
        return cad.Edge.make_line(start, end), mode
    center = origin + axis * center_z
    cosine = (ray + axis * climb) * (sign * radius)
    sine = (cross + axis * gradient) * radius
    result = _native_section_arc(center, cosine, sine, theta0, theta1, tolerance)
    return result, mode


def project_line_along_vector_to_sphere(edge, face, direction, *, expected_mode=None):
    """First forward native circular arc on a complete spherical face."""
    if edge.geom_type != cad.GeomType.LINE or not edge.is_valid:
        raise ValueError('Spherical Along Vector requires a named straight segment.')
    sphere_center, sphere_radius = complete_sphere(face)
    origin = cad.Vector(tuple(sphere_center))
    ray = _normalized_ray(direction)
    a, b = [edge.position_at(t) - origin for t in (0., 1.)]
    x0, x1 = a.dot(ray), b.dot(ray)
    pa, pb = a - ray * x0, b - ray * x1
    span = pb - pa
    if max(a.length, b.length, sphere_radius) > _MAX_DIMENSION:
        raise ValueError('The geometry exceeds the bounded spherical projection range.')
    if span.length <= 1.e-6:
        raise ValueError('The spherical projection collapses to a point.')
    direction = span.normalized()
    y0, y1 = pa.dot(direction), pb.dot(direction)
    offset = pa - direction * y0
    distance = offset.length
    tolerance = max(_EPS, sphere_radius * 1.e-9)
    if distance >= sphere_radius - tolerance:
        raise ValueError('The source sweep misses or grazes the sphere.')
    radius = math.sqrt((sphere_radius - distance) * (sphere_radius + distance))
    if max(abs(y0), abs(y1)) >= radius - tolerance:
        raise ValueError('At least one ray misses or grazes the sphere.')
    t0, t1 = math.asin(y0 / radius), math.asin(y1 / radius)
    slope = (x1 - x0) / (y1 - y0)
    for sign, mode in ((-1, VECTOR_SPHERE_ENTER), (1, VECTOR_SPHERE_EXIT)):
        least, most = _trig_range(slope * y0 - x0, sign * radius, -slope * radius, t0, t1)
        if least >= -tolerance:
            if expected_mode is not None and mode != expected_mode:
                raise ValueError('The original forward spherical intersection branch is no longer available.')
            result = _native_section_arc(origin + offset, ray * (sign * radius), direction * radius, t0, t1, tolerance)
            if result.geom_type != cad.GeomType.CIRCLE:
                raise ValueError('Could not construct an exact circular spherical projection.')
            return result, mode
        if most >= -tolerance:
            raise ValueError('The first forward hit changes branch on the sphere.')
    raise ValueError('No forward projection reaches the selected spherical face.')
