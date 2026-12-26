"""Finite exact meridian circles of a regular ring torus."""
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


TORUS_MERIDIAN_SECTION = 'intersection_exact_torus_meridian'
TORUS_MERIDIAN_ARCHIVE = 704
TORUS_MERIDIAN_ARCS_SECTION = 'intersection_exact_torus_meridian_arcs'
TORUS_MERIDIAN_ARCS_ARCHIVE = 713
_ROLES = ('tube-negative', 'tube-positive')
_TOL = 2.e-6
_MAX = 100_000.


def valid_torus_meridian_roles(roles):
    return roles in (['tube-negative:1'], ['tube-positive:1'], ['tube-negative:1', 'tube-positive:1'])


def valid_torus_meridian_arc_roles(roles, topology):
    return valid_split_circle_roles(roles, topology, _ROLES)


def _signed_meridian(support, plate):
    native = BRepAdaptor_Surface(plate.wrapped, True).Plane()
    tolerance = max(1.e-9, support.major * 1.e-10)
    normal = cad.Vector(native.Axis().Direction().Coord())
    if abs(normal.dot(support.axis)) > 1.e-9 or native.Distance(support.center.to_pnt()) > tolerance:
        raise ValueError('The meridian plane must contain the torus axis.')
    # The native plate normal and torus axis, rather than a world axis
    # or edge enumeration order, define the two signed tube centers.
    radial = normal.cross(support.axis).normalized()
    return radial, normal


def _offset_along_azimuth(support, point, turn):
    axis = cad.Axis(support.center, support.axis)
    return tuple(cad.Vertex(*point).rotate(axis, sign * math.degrees(turn)).center() for sign in (-1, 1))


def exact_torus_meridian_sections(first, second):
    return _exact_torus_meridian_sections(first, second, multiple=False)


def exact_torus_meridian_arcs(first, second):
    return _exact_torus_meridian_sections(first, second, multiple=True)


def _exact_torus_meridian_sections(first, second, *, multiple):
    if (any(not isinstance(face, cad.Face) or not face.is_valid or len(face.edges()) > 96
            for face in (first, second)) or {first.geom_type, second.geom_type} != {cad.GeomType.TORUS, cad.GeomType.PLANE}):
        raise ValueError('Choose a finite ring torus and an axis-containing planar face.')
    torus, plate = (first, second) if first.geom_type == cad.GeomType.TORUS else (second, first)
    support = _read_wall(torus)
    for face in (torus, plate):
        bounds = face.bounding_box(optimal=True)
        if not all(math.isfinite(value) and abs(value) <= _MAX for value in (*bounds.min, *bounds.max)):
            raise ValueError('The torus meridian section exceeds finite model bounds.')
    radial, normal = _signed_meridian(support, plate)
    tolerance = max(_TOL, support.tolerance)
    result = []
    split = False
    for side, sign in zip(_ROLES, (-1, 1), strict=True):
        frame = cad.Plane(support.center + radial * (sign * support.major), x_dir=radial, z_dir=normal)
        radius = support.minor
        whole, arcs = trim_torus_section_arcs(torus, plate, frame, support, radius, tolerance,
                                             _offset_along_azimuth, max_arcs=SPLIT_ARC_LIMIT if multiple else 1)
        if multiple:
            require_transverse_plate_contacts(whole, arcs, plate, frame, radius, tolerance)
            split |= len(arcs) > 1
        sectors = {}
        for lo, hi, edge in arcs:
            if any(sign * (edge.position_at(t) - support.center).dot(radial) <= tolerance
                   for t in (0., .23, .53, .79, 1.)):
                raise ValueError('The clipped circle does not stay on its signed torus tube.')
            slot = circle_arc_sector(lo, hi, radius, tolerance) if multiple and not edge.is_closed else -1
            if slot in sectors:
                raise ValueError('Several torus arcs share the same angular sector.')
            sectors[slot] = edge
        result.extend(CircularSection(side if slot < 0 else circle_arc_role(side, slot), 1, edge)
                      for slot, edge in sorted(sectors.items()))
    if not result:
        raise ValueError('The finite face trims do not meet on a torus meridian circle.')
    if multiple and not split:
        raise ValueError('Split meridian mode needs at least one divided tube circle.')
    return tuple(result)
