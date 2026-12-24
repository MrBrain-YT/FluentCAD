"""Finite Closest Point on an unpierced spherical longitude sector."""
import math

import build123d as cad

from UI.model.sketch_central_conic_sphere import central_conic_arc_frame
from UI.model.sketch_piecewise_cylinder_closest import RoundClosestPath, RoundClosestPiece
from UI.model.sketch_trimmed_round_closest import _curve_arc, _trig_extrema, _trig_zeroes, _verify_face

CONIC_SPHERE_SECTOR_CLOSEST = 'closest_sector_conic_sphere'
CONIC_SPHERE_SECTOR_ARCHIVE = 593
CONIC_SPHERE_SECTOR_ROLES = frozenset(('start-middle', 'inside-middle', 'end-middle'))
CONIC_SPHERE_SECTOR_MAX_PIECES = 3
_ANGLE = 3.e-9
_AMBIGUOUS = 'Closest Point is ambiguous between the spherical longitude boundaries.'
_POLE = 'Split the conic before reaching a pole of the selected spherical sector.'


def _ray(theta, first, second):
    return first * math.cos(theta) + second * math.sin(theta)


def _ray_hits(angle, chart, first, second, length):
    meridian = chart.radial(angle)
    normal = chart.normal.cross(meridian)
    coeffs = 0., first.dot(normal), second.dot(normal)
    return tuple(t for t in _trig_zeroes(coeffs, length) if _ray(t, first, second).dot(meridian) > _ANGLE)


def _depth_range(axis, first, second, start, end):
    basis1, basis2 = _ray(start, first, second), _ray(start+math.pi/2., first, second)
    return _trig_extrema((0., basis1.dot(axis), basis2.dot(axis)), end-start)


def _classify(direction, chart, lower, upper, cut):
    x, y = direction.dot(chart.x), direction.dot(chart.y)
    angle = (math.atan2(y, x)-cut) % math.tau
    if min(angle, math.tau-angle) <= _ANGLE:
        raise ValueError(_AMBIGUOUS)
    lifted = cut+angle
    if lifted < lower - _ANGLE:
        return 'start'
    if lifted > upper + _ANGLE:
        return 'end'
    return 'inside'


def _partition(chart, lower, upper, first, second, length):
    cut = lower-(math.tau-(upper-lower))/2.
    if _ray_hits(cut, chart, first, second, length):
        raise ValueError(_AMBIGUOUS)
    # Endpoints must have a unique closest azimuth, too.
    for t in (0., length):
        _classify(_ray(t, first, second), chart, lower, upper, cut)
    boundaries = [0., *sorted(t for angle in (lower, upper)
                              for t in _ray_hits(angle, chart, first, second, length)), length]
    parts = []
    for a, b in zip(boundaries, boundaries[1:]):
        if b-a <= _ANGLE:
            raise ValueError('The conic is too close to a spherical trim transition.')
        role = _classify(_ray((a+b)*.5, first, second), chart, lower, upper, cut)
        if parts and parts[-1][2] == role:
            parts[-1] = parts[-1][0], b, role
        else:
            parts.append((a, b, role))
    return parts


def _piece(role, first, second, interval, chart, bounds, radius, tolerance):
    a, b = interval
    if role == 'inside':
        start = _ray(a, first, second)
        tangent = _ray(a+math.pi/2., first, second)
        result = _curve_arc(chart.center, start, tangent, radius, 0., b-a, tolerance)
    else:
        side = chart.radial(bounds[0] if role == 'start' else bounds[1])
        low, _ = _depth_range(side, first, second, a, b)
        if low <= max(_ANGLE, tolerance/radius):
            # With nonpositive depth the nearest point need not be a
            # unique nonpolar point on the meridian.
            raise ValueError(_POLE)
        direction = tuple(_ray(t, first, second) for t in (a, b))
        start, end = [math.atan2(d.dot(chart.normal), d.dot(side)) for d in direction]
        # d(atan2(z,x))/dtheta has constant numerator for these two
        # homogeneous sine/cosine functions. Endpoint order is exact.
        determinant = first.dot(side)*second.dot(chart.normal)-second.dot(side)*first.dot(chart.normal)
        if abs(determinant) <= _ANGLE or (end-start)*determinant <= 0.:
            raise ValueError('The spherical boundary portion collapses to a point or loses its direction.')
        result = _curve_arc(chart.center, side, chart.normal, radius, start, end-start, tolerance)
    return RoundClosestPiece(f'{role}-middle', interval, result)


def closest_conic_on_sphere_sector(edge, face):
    chart, bounds, radius, tol, first, second, length = central_conic_arc_frame(edge, face)
    u0, u1, v0, v1 = bounds
    if edge.is_closed or u1-u0 >= math.tau-_ANGLE or max(abs(v0+math.pi/2.), abs(v1-math.pi/2.)) > _ANGLE:
        raise ValueError('Choose an open conic arc and a spherical longitude sector with the full latitude range.')
    low, high = _depth_range(chart.normal, first, second, 0., length)
    if max(abs(low), abs(high)) >= 1.-max(_ANGLE,tol/radius):
        raise ValueError(_POLE)
    partitions = _partition(chart, u0, u1, first, second, length)
    if not any(role != 'inside' for _, _, role in partitions):
        raise ValueError('The conic does not use a spherical longitude boundary.')
    roles = tuple(role for _, _, role in partitions)
    if len(roles) > CONIC_SPHERE_SECTOR_MAX_PIECES or len(set(roles)) != len(roles):
        raise ValueError('The spherical sector has repeated or ambiguous closest portions.')
    pieces = tuple(_piece(role, first, second, (a, b), chart, bounds, radius, tol)
                   for a, b, role in partitions)
    for row in pieces:
        _verify_face(row.edge, face, tol)
    if any((left.edge.position_at(1.)-right.edge.position_at(0.)).length > 2.*tol
           for left, right in zip(pieces, pieces[1:])):
        raise ValueError('The exact spherical closest arcs do not join at the reviewed trim.')
    if not cad.Wire(tuple(row.edge for row in pieces)).is_valid:
        raise ValueError('The spherical closest arcs do not form one ordered open path.')
    return RoundClosestPath(pieces)
