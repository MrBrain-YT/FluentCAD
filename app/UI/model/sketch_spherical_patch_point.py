"""Unique nearest point on a bounded spherical meridian/latitude rectangle."""
import math

import build123d as cad

from UI.model.sketch_planar_point_projection import native_datum_source_point
from UI.model.sketch_spherical_point_projection import SphericalPointFoot
from UI.model.spherical_surface_extend import verified_spherical_rectangle

SPHERICAL_PATCH_NAMED_POINT_CLOSEST = 'closest_spherical_patch_named_point'
SPHERICAL_PATCH_DATUM_POINT_CLOSEST = 'closest_spherical_patch_datum_point'
SPHERICAL_PATCH_POINT_MODES = (SPHERICAL_PATCH_NAMED_POINT_CLOSEST, SPHERICAL_PATCH_DATUM_POINT_CLOSEST)
SPHERICAL_PATCH_POINT_ARCHIVE = 772

_LIMIT_MM = 100_000.
_FACE_TOLERANCE = 2.e-7
_ANGLE_TOLERANCE = 2.e-13


def spherical_patch_point_domain(face):
    chart, (u0, u1, v0, v1), _ = verified_spherical_rectangle(face)
    native = chart.Sphere()
    center = cad.Vector(native.Location().Coord())
    radius = native.Radius()
    if (not .1 <= u1-u0 <= math.tau-.1 or v1-v0 < .01
            or min(v0+math.pi/2., math.pi/2.-v1) < .01):
        raise ValueError('The spherical patch must have four separated nonpolar boundaries.')
    if max(radius, *map(abs, center)) > _LIMIT_MM:
        raise ValueError('The spherical patch is outside the certified point projection range.')
    return chart, (u0, u1, v0, v1), center, radius


def _longitude(x, y, low, high):
    radial = math.hypot(x, y)
    if radial <= _ANGLE_TOLERANCE:
        raise ValueError('Closest Point is ambiguous along a latitude of this spherical patch.')
    phase = (math.atan2(y, x)-low) % math.tau
    # Snap only at the arithmetic tolerance of an exact U endpoint.
    eps = _ANGLE_TOLERANCE
    if min(phase, math.tau-phase) <= eps:
        return low, 'first-meridian'
    if abs(phase-(high-low)) <= eps:
        return high, 'last-meridian'
    if phase < high-low:
        return low+phase, None
    left, right = (x*math.cos(u)+y*math.sin(u) for u in (low, high))
    if abs(left-right) <= eps*radial:
        raise ValueError('Closest Point is ambiguous between the two meridians of this spherical patch.')
    return (low, 'first-meridian') if left > right else (high, 'last-meridian')


def _latitude(along, z, low, high):
    if math.hypot(along, z) <= 8.*_ANGLE_TOLERANCE:
        raise ValueError('Closest Point is ambiguous along a meridian of this spherical patch.')
    stationary = math.atan2(z, along)
    eps = _ANGLE_TOLERANCE
    if abs(stationary-low) <= eps:
        return low, 'first-latitude'
    if abs(stationary-high) <= eps:
        return high, 'last-latitude'
    if low < stationary < high:
        return stationary, None
    # With a negative horizontal coefficient the source can lie behind
    # the whole patch. The nearest point then lies on one latitude
    # boundary; blindly clamping atan2 can choose the worse endpoint.
    left, right = (along*math.cos(v)+z*math.sin(v) for v in (low, high))
    if abs(left-right) <= eps:
        raise ValueError('Closest Point is ambiguous between the two latitudes of this spherical patch.')
    return (low, 'first-latitude') if left > right else (high, 'last-latitude')


def closest_spherical_patch_point(source, face):
    """Maximize the radial dot product in the certified rectangular chart."""
    if native_datum_source_point(source) is None:
        raise ValueError('Choose a finite standalone point for the spherical patch projection.')
    chart, (u0, u1, v0, v1), center, radius = spherical_patch_point_domain(face)
    delta = source - center
    if max(delta.length, *map(abs, source)) > _LIMIT_MM:
        raise ValueError('The selected point is outside the certified spherical projection range.')
    if delta.length <= max(1.e-10, 64.*max(math.ulp(value) for value in (*source, *center))):
        raise ValueError('Closest Point is ambiguous at the sphere center.')
    position = chart.Sphere().Position()
    unit = delta.normalized()
    x, y, z = (unit.dot(cad.Vector(direction.Coord())) for direction in (
        position.XDirection(), position.YDirection(), position.Direction()))
    # cos(v) is strictly positive on this nonpolar chart, so one U
    # maximizes the objective at every admissible latitude.
    u, meridian = _longitude(x, y, u0, u1)
    v, latitude = _latitude(x*math.cos(u)+y*math.sin(u), z, v0, v1)
    point = cad.Vector(chart.Value(u, v).Coord())
    witness = face.distance_to(cad.Vertex(*point))
    measured = face.distance_to(cad.Vertex(*source))
    if (not all(math.isfinite(value) for value in (witness, measured)) or witness > _FACE_TOLERANCE
            or abs((source - point).length-measured) > _FACE_TOLERANCE):
        raise ValueError('Could not verify the closest point on the native spherical patch.')
    role = '/'.join(side for side in (meridian, latitude) if side) or 'patch-interior'
    return SphericalPointFoot(point, role)
