"""Exact first forward support for coaxial circular Split Face tools."""

import math

import build123d as cad

from UI.model.conical_surface_offset import conical_sector
from UI.model.round_surface_thicken import round_wall
from UI.model.sketch_round_vector import _normalized_ray
from UI.model.sketch_trimmed_round_closest import (
    NativeAxes, _coaxial_circle, _curve_arc, _interval_contains, _verify_face,
)
from UI.model.toroidal_surface_tools import toroidal_trim


AXIAL_SPLIT_TARGETS = frozenset((cad.GeomType.CONE, cad.GeomType.SPHERE, cad.GeomType.TORUS))


def _cone(face):
    cone, (u0, u1, v0, v1), _, _, _, _ = conical_sector(face)
    inclination = cone.SemiAngle()
    sine, cosine = math.sin(inclination), math.cos(inclination)
    tolerance = max(4.e-7, 2.e-9 * max(abs(v0), abs(v1), cone.RefRadius()))
    if abs(sine) <= 1.e-8 or cosine <= 1.e-8:
        raise ValueError('Choose a nondegenerate conical face for axial projection.')

    def candidates(radius):
        v = (radius - cone.RefRadius()) / sine
        return (v * cosine,) if v0 - tolerance <= v <= v1 + tolerance else ()

    return NativeAxes.of(cone), u0, u1, tolerance, candidates


def _sphere(face):
    wall = round_wall(face)
    u0, u1, v0, v1 = wall.limits
    radius = wall.radius
    tolerance = max(4.e-7, 3.e-9 * radius)

    def candidates(rho):
        if rho >= radius - tolerance:
            return ()
        z = math.sqrt((radius - rho) * (radius + rho))
        return tuple(station for station in (-z, z)
                     if _interval_contains(math.atan2(station, rho), 0., v0, v1))

    return NativeAxes.of(wall.adaptor.Sphere()), u0, u1, tolerance, candidates


def _torus(face):
    ring = toroidal_trim(face)
    u0, u1, v0, v1 = ring.bounds

    def candidates(rho):
        radial = rho - ring.major
        if abs(radial) >= ring.minor - ring.accuracy:
            return ()
        z = math.sqrt((ring.minor - radial) * (ring.minor + radial))
        return tuple(station for station in (-z, z)
                     if _interval_contains(math.atan2(station, radial), 0., v0, v1))

    return NativeAxes.of(ring.model), u0, u1, ring.accuracy, candidates


def clipped_author_intervals(start, sweep, low, high):
    """Keep the angular intersection in the source's forward traversal."""
    tolerance = 3.e-9
    tau = math.tau
    if _interval_contains(start, sweep, low, high):
        return ((start, sweep),)
    first, last = sorted((start, start + sweep))
    sign = math.copysign(1., sweep)
    offsets = range(math.ceil((first - high) / tau), math.floor((last - low) / tau) + 1)
    segments = []
    for turns in offsets:
        a = max(first, low + turns*tau)
        b = min(last, high + turns*tau)
        if b - a <= tolerance:
            continue
        segments.append((a-start, b-start) if sign > 0 else (start-b, start-a))
    segments.sort()
    if not segments:
        return ()
    # A full circle has no physical start boundary. Merge the two clipped
    # pieces on either side of the authored seam into one directed arc.
    if (len(segments) > 1 and abs(abs(sweep)-tau) <= tolerance
            and abs(segments[0][0]) <= tolerance and abs(segments[-1][1]-tau) <= tolerance):
        first_end = segments.pop(0)[1]
        last_start, _ = segments.pop()
        segments.append((last_start, tau + first_end))
    return tuple((start + sign*a, sign*(b-a)) for a,b in segments)


def axial_split_circle_parts(edge, face, direction, *, clip=False):
    """Project a whole coaxial arc to one certified regular trimmed support.

    An axial ray keeps radius and azimuth fixed. Therefore each candidate
    station applies to the entire authored arc, and the same first surviving
    station wins at every parameter. No sampled branch selection is needed.
    """
    solver = {cad.GeomType.CONE: _cone, cad.GeomType.SPHERE: _sphere,
              cad.GeomType.TORUS: _torus}.get(face.geom_type)
    if solver is None:
        raise ValueError('Axial circular projection needs a cone, sphere or ring torus.')
    axes, u0, u1, tolerance, stations_for = solver(face)
    ray = _normalized_ray(direction)
    axial = ray.dot(axes.normal)
    if ray.cross(axes.normal).length > 1.e-9:
        raise ValueError('Along Vector must follow the axis of the circular support.')
    radius, height, start, sweep = _coaxial_circle(edge, axes, tolerance * .05)
    if clip:
        intervals = clipped_author_intervals(start, sweep, u0, u1)
        if not intervals:
            raise ValueError('The projected arc misses the radial span of the selected face.')
    elif not _interval_contains(start, sweep, u0, u1):
        raise ValueError('The projected arc crosses the radial boundary of the selected face.')
    else:
        intervals = ((start, sweep),)
    stations = tuple(z for z in stations_for(radius) if (z - height) * axial >= -tolerance)
    if not stations:
        raise ValueError('No forward circular cut lies on the selected face.')
    target = min(stations, key=lambda z: (z-height) * axial)
    center = axes.center + axes.normal * target
    return tuple(_verify_face(_curve_arc(center, axes.x, axes.y, radius, u, span, tolerance), face, tolerance)
                 for u, span in intervals)


def axial_split_circle(edge, face, direction):
    result, = axial_split_circle_parts(edge, face, direction)
    return result
