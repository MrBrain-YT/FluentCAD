"""Finite exact Villarceau arcs on a ring torus and an inclined plane."""
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.exact_coaxial_round_section import (
    CircularSection, _arc_angle_windows, _clip_circle, _interior_on_both, valid_ordered_circle_roles,
)
from UI.model.exact_toroidal_round_section import _read_wall


INCLINED_TORUS_SECTION = 'intersection_exact_inclined_torus'
INCLINED_TORUS_ARCHIVE = 616
INCLINED_TORUS_ROLES = ('villarceau-negative', 'villarceau-positive')
_TOL = 2.e-6
_LIMIT = 16
_MAX = 100_000.
_BAD_SUPPORT = 'Choose a bounded ring torus and a planar face for exact inclined circles.'


def valid_inclined_torus_roles(roles):
    return valid_ordered_circle_roles(roles, INCLINED_TORUS_ROLES)


def _inclined_frame(support, plane_face):
    native = BRepAdaptor_Surface(plane_face.wrapped).Plane()
    tolerance = max(1.e-9, support.major * 1.e-10)
    if native.Distance(support.center.to_pnt()) > tolerance:
        raise ValueError('The inclined circle plane must pass through the torus center.')
    normal = cad.Vector(native.Axis().Direction().Coord())
    if normal.dot(support.axis) < 0:
        normal = -normal
    tilt = normal.cross(support.axis)
    if tilt.length <= 1.e-8 or abs(tilt.length*support.major-support.minor) > tolerance:
        raise ValueError('The plane angle does not produce exact inclined torus circles.')
    v = tilt.normalized()
    u = v.cross(normal).normalized()
    return u, v, normal


def exact_inclined_torus_sections(first, second):
    if (any(not isinstance(face, cad.Face) or not face.is_valid or len(face.edges()) > 96
            for face in (first, second)) or {first.geom_type, second.geom_type} != {cad.GeomType.TORUS, cad.GeomType.PLANE}):
        raise ValueError(_BAD_SUPPORT)
    torus, plate = (first, second) if first.geom_type == cad.GeomType.TORUS else (second, first)
    support = _read_wall(torus)
    for face in (torus, plate):
        bounds = face.bounding_box(optimal=True)
        if not all(math.isfinite(x) and abs(x) <= _MAX for x in (*bounds.min, *bounds.max)):
            raise ValueError(_BAD_SUPPORT)
    u, v, normal = _inclined_frame(support, plate)
    radius = support.major
    crossing = math.sqrt((radius-support.minor)*(radius+support.minor))
    singular = tuple(cad.Vertex(*(support.center+sign*crossing*u)) for sign in (-1, 1))
    tolerance = max(_TOL, support.tolerance)
    result = []
    # In plane coordinates x,y the torus polynomial factors into
    # (x²+y²-(R²-r²)-2ry) * (x²+y²-(R²-r²)+2ry).
    # Thus the circles are centered at +/- r in the transverse direction.
    for role, sign in zip(INCLINED_TORUS_ROLES, (-1, 1), strict=True):
        plane = cad.Plane(support.center+v*(sign*support.minor), x_dir=u, z_dir=normal)
        whole = cad.Edge.make_circle(radius, plane)
        # Plane first avoids processing circle portions outside the finite
        # planar region and leaves toroidal seam handling to the trim proof.
        parts = tuple(edge for segment in _clip_circle(whole, plate, tolerance)
                      for edge in _clip_circle(segment, torus, tolerance))
        if len(parts) > _LIMIT:
            raise ValueError('There are too many finite inclined torus arcs.')
        for i, (start, end) in enumerate(_arc_angle_windows(parts, whole, plane, radius, tolerance), 1):
            edge = cad.Edge.make_circle(radius, plane, start_angle=math.degrees(start), end_angle=math.degrees(end))
            if any(point.distance_to(edge) <= tolerance for point in singular):
                raise ValueError('Trim away the shared tangencies of the two inclined torus circles.')
            if (not edge.is_valid or edge.length <= tolerance or not _interior_on_both((plate, torus), edge, tolerance)):
                raise ValueError('The exact inclined arc leaves one of the selected face trims.')
            result.append(CircularSection(role, i, edge))
    if not 1 <= len(result) <= _LIMIT:
        raise ValueError('The face trims have no supported inclined torus arcs.')
    return tuple(result)
