"""Unique world-space nearest point on a complete spherical skin, periodic band or single-pole cap."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.exact_sphere_band_arcs import _latitude_boundaries
from UI.model.round_surface_support import support_of
from UI.model.sketch_planar_point_projection import native_datum_source_point
from UI.model.spherical_latitude_support import certified_latitude_edges

SPHERICAL_NAMED_POINT_CLOSEST = 'closest_spherical_named_point'
SPHERICAL_DATUM_POINT_CLOSEST = 'closest_spherical_datum_point'
SPHERICAL_POINT_MODES = (SPHERICAL_NAMED_POINT_CLOSEST, SPHERICAL_DATUM_POINT_CLOSEST)
SPHERICAL_POINT_ARCHIVE = 765
_MAX_MM = 100_000.
_FACE_TOLERANCE = 2.e-7
_TRIM_ERROR = 'Choose a complete spherical face, a full spherical band, or a full single-pole cap.'


@dataclass(frozen=True)
class SphericalPointFoot:
    point: cad.Vector
    role: str


def spherical_point_domain(face):
    if (not isinstance(face, cad.Face) or not face.is_valid or face.geom_type != cad.GeomType.SPHERE
            or len(face.edges()) > 8):
        raise ValueError(_TRIM_ERROR)
    native = BRepAdaptor_Surface(face.wrapped, True)
    low, high = native.FirstVParameter(), native.LastVParameter()
    model = support_of(face)
    if not model.full_wrap(face):
        raise ValueError(_TRIM_ERROR)
    if (high - low < .01 or low < -math.pi/2. - 1.e-9 or high > math.pi/2. + 1.e-9):
        raise ValueError(_TRIM_ERROR)
    south = abs(low + math.pi/2.) <= 1.e-9
    north = abs(high - math.pi/2.) <= 1.e-9
    if south and north:
        if any(not BRep_Tool.Degenerated_s(edge.wrapped)
               and not BRep_Tool.IsClosed_s(edge.wrapped, face.wrapped) for edge in face.edges()):
            raise ValueError(_TRIM_ERROR)
    elif south or north:
        sign = 1. if north else -1.
        rim = low if north else high
        if math.pi/2. - abs(rim) <= .01:
            raise ValueError('The spherical cap rim is too close to a pole to certify.')
        station = model.base_radius*math.sin(rim)
        certified_latitude_edges(face, model, {'rim': station}, model.tolerance,
                                 poles=(model.point(sign*model.base_radius),))
    else:
        _latitude_boundaries(face, model.tolerance)
    return native, model, (low, high), (south, north)


def closest_spherical_point(source, face):
    """Use the native radial direction, clamping only certified latitude trims.

    After maximizing the radial dot product over the periodic longitude, the
    remaining objective is rho*cos(latitude) + z*sin(latitude). For positive
    rho its maximum on the certified interval is the clamped source latitude.
    """
    if native_datum_source_point(source) is None:
        raise ValueError('Choose a finite standalone point for the spherical projection.')
    chart, model, (low, high), (south, north) = spherical_point_domain(face)
    relative = source - model.center
    radius = model.base_radius
    if max(relative.length, radius, *map(abs, model.center), *map(abs, source)) > _MAX_MM:
        raise ValueError('The selected point is outside the certified spherical projection range.')
    eps = max(1.e-10, 64. * max(math.ulp(value) for value in (*source, *model.center, radius)))
    if relative.length <= eps:
        raise ValueError('Closest Point is ambiguous at the sphere center.')
    if south and north:
        point = model.center + relative.normalized() * radius
        role = 'sphere-interior'
    else:
        frame = chart.Sphere().Position()
        x = relative.dot(cad.Vector(frame.XDirection().Coord()))
        y = relative.dot(cad.Vector(frame.YDirection().Coord()))
        z = relative.dot(model.axis)
        rho = math.hypot(x, y)
        if rho <= eps:
            if z > 0. and north:
                point, role = model.point(radius), 'north-pole'
            elif z < 0. and south:
                point, role = model.point(-radius), 'south-pole'
            else:
                raise ValueError('Closest Point is ambiguous on the axis of this spherical band or cap.')
        else:
            u0 = chart.FirstUParameter()
            u = u0 + (math.atan2(y, x)-u0) % math.tau
            latitude = math.atan2(z, rho)
            if latitude <= low:
                v, role = low, 'south-pole' if south else 'first-latitude'
            elif latitude >= high:
                v, role = high, 'north-pole' if north else 'last-latitude'
            else:
                v, role = latitude, 'cap-interior' if south or north else 'band-interior'
            point = cad.Vector(chart.Value(u, v).Coord())
    measured = face.distance_to(cad.Vertex(*source))
    witness = face.distance_to(cad.Vertex(*point))
    if (not all(math.isfinite(value) for value in (measured, witness))
            or abs(measured - (source-point).length) > _FACE_TOLERANCE
            or witness > _FACE_TOLERANCE):
        raise ValueError('The closest point cannot be verified on the native spherical face.')
    return SphericalPointFoot(point, role)
