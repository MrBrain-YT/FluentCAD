"""Finite offset cross-sections perpendicular to a regular ring torus axis."""
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.exact_coaxial_round_section import CircularSection
from UI.model.exact_split_circle import (
    SPLIT_ARC_LIMIT, circle_arc_role, circle_arc_sector, require_transverse_plate_contacts,
    valid_split_circle_roles,
)
from UI.model.exact_torus_circle_trim import trim_torus_section_arcs
from UI.model.exact_toroidal_round_section import _read_wall


TORUS_AXIAL_SECTION = 'intersection_exact_torus_axial'
TORUS_AXIAL_ARCHIVE = 705
TORUS_AXIAL_ARCS_SECTION = 'intersection_exact_torus_axial_arcs'
TORUS_AXIAL_ARCS_ARCHIVE = 712
_ROLES = ('torus-inner', 'torus-outer')
_TOL = 2.e-6
_MAX = 100_000.


def valid_torus_axial_roles(roles):
    return roles in (['torus-inner:1'], ['torus-outer:1'], ['torus-inner:1', 'torus-outer:1'])


def _offset_across_minor_seam(support, point, turn):
    station = support.station(point)
    radial = point - support.point(station)
    unit = radial.normalized()
    minor_angle = math.atan2(station, radial.length - support.major)
    return tuple(support.center + unit * (support.major + support.minor * math.cos(angle))
                 + support.axis * (support.minor * math.sin(angle))
                 for angle in (minor_angle - turn, minor_angle + turn))


def valid_torus_axial_arc_roles(roles, topology):
    return valid_split_circle_roles(roles, topology, _ROLES)


def exact_torus_axial_arcs(first, second):
    return _exact_torus_axial_sections(first, second, multiple=True)


def exact_torus_axial_sections(first, second):
    return _exact_torus_axial_sections(first, second, multiple=False)


def _exact_torus_axial_sections(first, second, *, multiple):
    if (any(not isinstance(face, cad.Face) or not face.is_valid or len(face.edges()) > 96
            for face in (first, second)) or {first.geom_type, second.geom_type} != {cad.GeomType.TORUS, cad.GeomType.PLANE}):
        raise ValueError('Choose a finite ring torus and a planar face perpendicular to its axis.')
    torus, plate = (first, second) if first.geom_type == cad.GeomType.TORUS else (second, first)
    support = _read_wall(torus)
    for face in (torus, plate):
        bounds = face.bounding_box(optimal=True)
        if not all(math.isfinite(value) and abs(value) <= _MAX for value in (*bounds.min, *bounds.max)):
            raise ValueError('The torus cross-section exceeds finite model bounds.')
    native = BRepAdaptor_Surface(plate.wrapped, True).Plane()
    normal = cad.Vector(native.Axis().Direction().Coord())
    if normal.cross(support.axis).length > 1.e-9:
        raise ValueError('The cross-section plane must be perpendicular to the torus axis.')
    station = support.station(cad.Vector(native.Location().Coord()))
    tolerance = max(_TOL, support.tolerance)
    gap = support.minor - abs(station)
    if gap <= tolerance:
        raise ValueError('The plane must cross the torus away from a tangent station.')
    delta = math.sqrt(gap * (support.minor + abs(station)))
    frame = support.plane(station)
    result = []
    split = False
    for role, sign in zip(_ROLES, (-1, 1), strict=True):
        radius = support.major + sign * delta
        whole, arcs = trim_torus_section_arcs(torus, plate, frame, support, radius, tolerance,
                                             _offset_across_minor_seam, max_arcs=SPLIT_ARC_LIMIT if multiple else 1)
        if multiple:
            require_transverse_plate_contacts(whole, arcs, plate, frame, radius, tolerance)
            split |= len(arcs) > 1
        sectors = {}
        for lo, hi, edge in arcs:
            if any(sign * ((edge.position_at(t) - frame.origin).length - support.major) <= tolerance
                   for t in (0., .23, .53, .79, 1.)):
                raise ValueError('The exact cross-section did not keep its inner or outer tube branch.')
            slot = circle_arc_sector(lo, hi, radius, tolerance) if multiple and not edge.is_closed else -1
            if slot in sectors:
                raise ValueError('Several torus arcs share the same angular sector.')
            sectors[slot] = edge
        result.extend(CircularSection(role if slot < 0 else circle_arc_role(role, slot), 1, edge)
                      for slot, edge in sorted(sectors.items()))
    if not result:
        raise ValueError('The finite face trims do not meet on a torus cross-section circle.')
    if multiple and not split:
        raise ValueError('Multi-arc torus mode needs a split inner or outer circle.')
    return tuple(result)
