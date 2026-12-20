"""Periodic rectangular Loft with native ruled strips and optional hollow bore.

Rims lie in radial planes of one circular centerline. Between each pair the
two half-widths use the same quintic blend; convex bounds preserve positive
width, radial clearance and the wall around an optional rectangular bore.
"""
import math

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepGProp import BRepGProp
from OCP.Geom import Geom_BezierSurface
from OCP.GProp import GProp_GProps
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array2OfReal

from UI.model.closed_ring_loft import _one_lap, _ring_frame
from UI.model.variable_ring_loft import (bernstein_product, hollow_periodic_solid, ring_integrated_volume,
                                         sew_periodic_solid,
                                         _oriented_spans, _unit_arc)

RECTANGULAR_RING = 'loft_closed_rectangle'
_CORNER_SIGNS = ((1., 1.), (-1., 1.), (-1., -1.), (1., -1.))


def _rectangle(wire):
    edges = list(wire.order_edges())
    if (len(edges) != 4 or any(edge.geom_type != cad.GeomType.LINE for edge in edges)
            or not wire.is_closed):
        raise ValueError('Closed rectangular Loft needs four straight edges per contour.')
    corners = [edge.position_at(0.) for edge in edges]
    origin = sum(corners, cad.Vector(0, 0, 0)) / 4.
    return origin, corners


def _dimensions(corners, center, radial, axis, tolerance):
    coordinates = [((point - center).dot(radial), (point - center).dot(axis)) for point in corners]
    width = max(abs(x) for x, _ in coordinates)
    height = max(abs(y) for _, y in coordinates)
    if min(width, height) <= tolerance:
        raise ValueError('A closed rectangular Loft section is too small.')
    unused = set(_CORNER_SIGNS)
    for x, y in coordinates:
        signs = math.copysign(1., x), math.copysign(1., y)
        if signs not in unused or abs(abs(x) - width) > tolerance or abs(abs(y) - height) > tolerance:
            raise ValueError('Align all rectangle sides with the radial and axial directions.')
        unused.remove(signs)
    # Opposite corners cannot form adjacent sides, including crossed imported wires.
    for a, b in zip(coordinates, coordinates[1:] + coordinates[:1], strict=True):
        if (abs(a[0] - b[0]) <= tolerance) == (abs(a[1] - b[1]) <= tolerance):
            raise ValueError('A closed rectangular Loft needs an uncrossed rectangle.')
    return width, height


def _face_records(sections):
    for face in sections:
        if not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.PLANE or not face.is_valid:
            raise ValueError('Closed rectangular Loft requires valid planar sections.')
        outer = _rectangle(face.outer_wire())
        holes = face.inner_wires()
        if len(holes) > 1:
            raise ValueError('Closed rectangular Loft accepts one concentric rectangular bore.')
        yield outer, _rectangle(holes[0]) if holes else None, face.normal_at().normalized()


def _ring_sections(sections):
    records = list(_face_records(sections))
    center, major, x_axis, axis = _ring_frame([outer[0] for outer, _, _ in records])
    y_axis = axis.cross(x_axis).normalized()
    has_hole = records[0][1] is not None
    positions, outside, inside = [], [], []
    directions = []
    tolerance = max(1., major) * 1.e-7
    for (origin, corners), hole, normal in records:
        radial = origin - center
        if abs(radial.dot(axis)) > tolerance or abs(radial.length - major) > tolerance:
            raise ValueError('The rectangle centers must lie on one circular centerline.')
        radial = radial.normalized()
        if abs(normal.dot(axis.cross(radial))) < 1. - 1.e-8:
            raise ValueError('Each rectangle must be perpendicular to the circular centerline.')
        dims = _dimensions(corners, origin, radial, axis, tolerance)
        if major - dims[0] <= tolerance:
            raise ValueError('The rectangle touches or crosses the ring axis.')
        if (hole is not None) != has_hole:
            raise ValueError('The rectangular bore must be consistent across all sections.')
        if hole is not None:
            inner_origin, inner_corners = hole
            if (inner_origin - origin).length > tolerance:
                raise ValueError('The rectangular bore must be concentric with its outer contour.')
            bore = _dimensions(inner_corners, origin, radial, axis, tolerance)
            if any(outer - inner <= tolerance for outer, inner in zip(dims, bore, strict=True)):
                raise ValueError('The rectangular wall must have positive thickness.')
            inside.append(bore)
        outside.append(dims)
        positions.append(math.atan2(radial.dot(y_axis), radial.dot(x_axis)))
        directions.append(radial)
    _one_lap(positions)
    return center, major, axis, directions, positions, outside, inside


def _strip_faces(center, major, axis, directions, sizes, tolerance):
    for i, a in enumerate(directions):
        j = (i + 1) % len(directions)
        arc, weights = _unit_arc(a, directions[j])
        cols = list(zip(*(tuple(p) for p in arc), strict=True))
        first, last = sizes[i], sizes[j]
        radial_law = (first[0],) * 3 + (last[0],) * 3
        axial_law = (first[1],) * 3 + (last[1],) * 3
        ones = (1.,) * 6
        homogeneous_w = bernstein_product(weights, ones)
        axial = bernstein_product(weights, axial_law)
        radial = [cad.Vector(p) for p in zip(*(bernstein_product(col, radial_law) for col in cols), strict=True)]
        spine = [cad.Vector(p) * major for p in zip(*(bernstein_product(col, ones) for col in cols), strict=True)]
        for left, right in zip(_CORNER_SIGNS, (*_CORNER_SIGNS[1:], _CORNER_SIGNS[0]), strict=True):
            poles, rational = TColgp_Array2OfPnt(1, 2, 1, 8), TColStd_Array2OfReal(1, 2, 1, 8)
            for u, (radial_sign, axial_sign) in enumerate((left, right), 1):
                for v, weight in enumerate(homogeneous_w):
                    offset = (spine[v] + radial[v] * radial_sign + axis * axial[v] * axial_sign) / weight
                    poles.SetValue(u, v + 1, (center + offset).to_pnt())
                    rational.SetValue(u, v + 1, weight)
            surface = Geom_BezierSurface(poles, rational)
            maker = BRepBuilderAPI_MakeFace(surface, 0., 1., 0., 1., tolerance)
            if not maker.IsDone():
                raise ValueError('Could not construct a rectangular Loft strip.')
            yield maker.Face()


def _constant_section(center, major, axis, radial, outside, inside):
    origin = center + radial * major
    def rim(dims):
        w, h = dims
        return cad.Wire.make_polygon([origin + radial * (x * w) + axis * (y * h) for x, y in _CORNER_SIGNS])
    section = cad.Face(rim(outside), [rim(inside)] if inside else [])
    return cad.revolve(section, axis=cad.Axis(center, axis))


def closed_rectangular_loft(sections):
    if not 3 <= len(sections) <= 24:
        raise ValueError('Closed rectangular Loft needs between three and 24 sections.')
    center, major, axis, directions, positions, outside, inside = _ring_sections(sections)
    tolerance = max(1., major) * 1.e-8
    def constant(rows):
        return all(max(abs(a - b) for a, b in zip(row, rows[0], strict=True)) <= tolerance for row in rows)

    if constant(outside) and constant(inside):
        # Use the analytic revolution when sections coincide within kernel tolerance.
        solid = _constant_section(center, major, axis, directions[0], outside[0], inside[0] if inside else None)
        area = 4 * (math.prod(outside[0]) - (math.prod(inside[0]) if inside else 0.))
        volume_expected = math.tau * major * area
    else:
        gaps = _oriented_spans(positions)
        solid = sew_periodic_solid(_strip_faces(center, major, axis, directions, outside, tolerance), tolerance)
        volume_expected = ring_integrated_volume(major, outside, gaps, 4.)
        if inside:
            bore = sew_periodic_solid(_strip_faces(center, major, axis, directions, inside, tolerance), tolerance)
            solid = hollow_periodic_solid(solid, bore)
            volume_expected -= ring_integrated_volume(major, inside, gaps, 4.)
    if len(solid.solids()) != 1 or not solid.is_valid:
        raise ValueError('Closed rectangular Loft did not form one valid solid.')
    measured = GProp_GProps()
    BRepGProp.VolumeProperties_s(solid.wrapped, measured, 1.e-9)
    volume = measured.Mass()
    if not math.isfinite(volume) or volume <= 1.e-9 or abs(volume - volume_expected) > 2.e-6 * max(1., volume_expected):
        raise ValueError('Closed rectangular Loft did not preserve the requested wall volume.')
    return solid
