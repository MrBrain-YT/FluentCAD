"""One exact finite ellipse at an inclined plane–cone intersection."""
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.IntAna import IntAna_Ellipse, IntAna_QuadQuadGeo

from UI.model.exact_coaxial_round_section import CircularSection
from UI.model.exact_elliptical_face_section import trim_exact_ellipse, validate_ellipse_support_bounds
from UI.model.round_surface_support import support_of


CONE_PLANE_ELLIPSE_SECTION = 'intersection_exact_cone_plane_ellipse'
CONE_PLANE_ELLIPSE_ARCHIVE = 703
_ROLE = 'cone-plane'
_MAX_SIZE = 100_000.
_TOL = 2.e-6


def valid_cone_plane_ellipse_roles(roles):
    return roles == [f'{_ROLE}:1']


def _native_cone_ellipse(cone_face, plate, support, tolerance):
    cone = BRepAdaptor_Surface(cone_face.wrapped, True).Cone()
    plane = BRepAdaptor_Surface(plate.wrapped, True).Plane()
    normal = cad.Vector(plane.Axis().Direction().Coord())
    cosine = normal.dot(support.axis)
    if cosine < 0:
        normal, cosine = -normal, -cosine
    sine = normal.cross(support.axis).length
    if sine <= 1.e-6 or cosine <= abs(support.slope) * sine + 1.e-6:
        raise ValueError('Choose an inclined conical section away from the circular, parabolic and hyperbolic limits.')
    if plane.Distance(cone.Apex()) <= tolerance:
        raise ValueError('An exact elliptical section must not pass through the cone apex.')
    section = IntAna_QuadQuadGeo(plane, cone, 1.e-10, 1.e-8)
    if not section.IsDone() or section.TypeInter() != IntAna_Ellipse or section.NbSolutions() != 1:
        raise ValueError('The selected supports do not meet in one native ellipse.')
    ellipse = section.Ellipse(1)
    center = cad.Vector(ellipse.Location().Coord())
    major, minor = ellipse.MajorRadius(), ellipse.MinorRadius()
    if (not all(math.isfinite(value) and abs(value) <= _MAX_SIZE for value in (*center, major, minor))
            or not tolerance < minor < major <= _MAX_SIZE or major - minor <= tolerance
            or plane.Distance(center.to_pnt()) > tolerance):
        raise ValueError('The cone ellipse has degenerate or unsupported dimensions.')
    # The major axis follows the uphill projection of the native cone axis.
    # This fixes orientation independently of OCC's interchangeable axis signs.
    x_dir = (support.axis - normal * cosine).normalized()
    if abs(x_dir.dot(cad.Vector(ellipse.XAxis().Direction().Coord()))) < 1. - 1.e-9:
        raise ValueError('The cone ellipse does not match the analytic inclined frame.')
    return cad.Plane(center, x_dir=x_dir, z_dir=normal), major, minor


def exact_cone_plane_ellipses(first, second):
    if (any(not isinstance(face, cad.Face) or not face.is_valid or len(face.edges()) > 96
            for face in (first, second))
            or {first.geom_type, second.geom_type} != {cad.GeomType.CONE, cad.GeomType.PLANE}):
        raise ValueError('Choose a finite conical face and a planar face.')
    cone, plate = (first, second) if first.geom_type == cad.GeomType.CONE else (second, first)
    validate_ellipse_support_bounds((cone, plate), _MAX_SIZE)
    support = support_of(cone)
    tolerance = max(_TOL, support.tolerance)
    if min(support.radius(support.start), support.radius(support.end)) <= 10. * tolerance:
        raise ValueError('Choose a regular cone trim away from its apex.')
    frame, major, minor = _native_cone_ellipse(cone, plate, support, tolerance)
    edge = trim_exact_ellipse(cone, plate, frame, major, minor, tolerance)
    # Certify the selected positive-radius nappe, not its mirror across the apex.
    for t in (0., .18, .41, .67, .91, 1.):
        p = edge.position_at(t)
        station = support.station(p)
        radius = support.radius(station)
        if radius <= tolerance or abs((p - support.point(station)).length - radius) > tolerance:
            raise ValueError('The exact ellipse does not stay on the selected cone nappe.')
    return (CircularSection(_ROLE, 1, edge),)
