"""Analytic contact proof for one native cylinder against one complete planar box face."""

from fractions import Fraction
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.cylindrical_surface_offset import cylindrical_rectangle
from UI.model.oriented_box_contact import oriented_box


def _cardinal(xyz):
    values = tuple(xyz)
    nonzero = [i for i, v in enumerate(values) if v]
    if len(nonzero) != 1 or abs(values[nonzero[0]]) != 1.:
        raise ValueError('Tangency proof requires exact world-axis geometry.')
    return nonzero[0], int(values[nonzero[0]])


def _owned(body, face):
    if not isinstance(face, cad.Face) or sum(f.is_same(face) for f in body.faces()) != 1:
        raise ValueError('Each face must be explicitly owned by its selected body.')


def _round_solid(body, face):
    _owned(body, face)
    if not isinstance(body, cad.Solid) or not body.is_valid or len(body.shells()) != 1:
        raise ValueError('Choose a single closed circular cylinder.')
    support, _, full, _, _ = cylindrical_rectangle(face)
    axis, sign = _cardinal(support.Axis().Direction().Coord())
    location = tuple(map(Fraction, support.Location().Coord()))
    radius = Fraction(support.Radius())
    surface = BRepAdaptor_Surface(face.wrapped, True)
    low, high = sorted(location[axis] + sign * Fraction(v)
                       for v in (surface.FirstVParameter(), surface.LastVParameter()))
    rims = [e for e in face.edges() if e.geom_type == cad.GeomType.CIRCLE]
    caps = [f for f in body.faces() if not f.is_same(face)]
    expected_disk = math.pi * float(radius)**2
    if not full or len(caps) != 2 or len(rims) != 2 or len(body.edges()) != 3:
        raise ValueError('Only a full circular cylinder with two integral disk caps is supported.')
    for cap in caps:
        if (cap.geom_type != cad.GeomType.PLANE or cap.inner_wires() or len(cap.edges()) != 1
                or sum(e.is_same(cap.edges()[0]) for e in rims) != 1
                or not math.isclose(cap.area, expected_disk, rel_tol=1.e-10)):
            raise ValueError('The cylinder caps are open, split or trimmed.')
    if (caps[0].edges()[0].is_same(caps[1].edges()[0])
            or not math.isclose(body.volume, expected_disk * float(high - low), rel_tol=1.e-10)):
        raise ValueError('The solid is not one full circular cylinder.')
    return axis, location, radius, low, high


def prove_tangent_translation(cylinder, side, box, plane, displacement):
    """Return contact generators at t=0 and t=1, strict interior of one plane face.

    Only analytic cardinal geometry accepted. The fixed box lies wholly in the
    inward half-space and the whole round solid lies on its outward side. The
    two segment endpoints are affine in t, so strict endpoint inclusion in the
    convex rectangle proves the complete path without samples.
    """
    if cylinder.is_same(box):
        raise ValueError('Choose two different solid bodies.')
    oriented_box(box)
    _owned(box, plane)
    normal, sense = _cardinal(plane.normal_at())
    axis, origin, radius, low, high = _round_solid(cylinder, side)
    travel = tuple(displacement)
    if len(travel) != 3 or not all(type(v) in (float, int) and math.isfinite(v) for v in travel):
        raise ValueError('Travel must be a finite XYZ translation.')
    travel = tuple(map(Fraction, travel))
    if normal == axis or travel[normal]:
        raise ValueError('Cylinder axis and travel must lie parallel to the selected plane.')
    corners = [tuple(map(Fraction, v.center())) for v in plane.vertices()]
    ranges = [(min(c), max(c)) for c in zip(*corners, strict=True)]
    station, end = ranges[normal]
    if station != end or (origin[normal] - station) * sense != radius:
        raise ValueError('The cylinder side is not exactly externally tangent to this face.')
    fixed = [tuple(map(Fraction, v.center())) for v in box.vertices()]
    if any((v[normal] - station) * sense > 0 for v in fixed):
        raise ValueError('The selected patch is not on the outside of its box.')
    # The positive edge guard excludes corners and numerically uncertain
    # boundaries; tangency itself above is an exact stored-coordinate check.
    edge_guard = Fraction(1.e-6)
    contact = []
    for t in (0, 1):
        segment = []
        for axial_station in (low, high):
            point = list(origin)
            point[axis] = axial_station
            point[normal] = station
            point = tuple(x + t * d for x, d in zip(point, travel, strict=True))
            if any(not a + edge_guard < point[i] < b - edge_guard
                   for i, (a, b) in enumerate(ranges) if i != normal):
                raise ValueError('The continuous contact generator would reach or leave the face boundary.')
            segment.append(point)
        contact.append(tuple(segment))
    return tuple(contact)
