"""One certified native ellipse or elliptical arc cut from a finite cylinder."""
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.exact_coaxial_round_section import CircularSection
from UI.model.exact_elliptical_face_section import trim_exact_ellipse, validate_ellipse_support_bounds
from UI.model.round_surface_support import support_of


CYLINDER_PLANE_SECTION = 'intersection_exact_cylinder_plane'
CYLINDER_PLANE_ARCHIVE = 702
_ROLE = 'cylinder-plane'
_MAX_SIZE = 100_000.
_TOL = 2.e-6


def valid_cylinder_plane_roles(roles):
    return roles == [f'{_ROLE}:1']


def _native_ellipse(cylinder, plate):
    support = support_of(cylinder)
    native = BRepAdaptor_Surface(plate.wrapped, True).Plane()
    normal = cad.Vector(native.Axis().Direction().Coord())
    cosine = normal.dot(support.axis)
    if cosine < 0:
        normal, cosine = -normal, -cosine
    if not 1.e-5 < cosine < 1. - 1.e-8:
        raise ValueError('Choose an inclined plane that neither follows the cylinder axis nor cuts a circle.')
    point = cad.Vector(native.Location().Coord())
    station = (point - support.center).dot(normal) / cosine
    major = support.base_radius / cosine
    if not math.isfinite(station) or not abs(station) + major <= _MAX_SIZE:
        raise ValueError('The inclined elliptical section exceeds supported model bounds.')
    major_dir = support.axis - normal * cosine
    return (cad.Plane(support.point(station), x_dir=major_dir.normalized(), z_dir=normal),
            major, support.base_radius, support)


def exact_cylinder_plane_sections(first, second):
    if (any(not isinstance(face, cad.Face) or not face.is_valid or len(face.edges()) > 96
            for face in (first, second))
            or {first.geom_type, second.geom_type} != {cad.GeomType.CYLINDER, cad.GeomType.PLANE}):
        raise ValueError('Choose a finite cylindrical wall and a planar face.')
    cylinder, plate = (first, second) if first.geom_type == cad.GeomType.CYLINDER else (second, first)
    validate_ellipse_support_bounds((cylinder, plate), _MAX_SIZE)
    frame, major, minor, support = _native_ellipse(cylinder, plate)
    tolerance = max(_TOL, support.tolerance)
    edge = trim_exact_ellipse(cylinder, plate, frame, major, minor, tolerance)
    return (CircularSection(_ROLE, 1, edge),)
