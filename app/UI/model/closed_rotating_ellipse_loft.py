"""Periodic rational skin through elliptical sections with independent orientations."""
import math

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepGProp import BRepGProp
from OCP.Geom import Geom_BezierSurface
from OCP.GProp import GProp_GProps
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array2OfReal
from scipy.integrate import quad

from UI.model.closed_ring_loft import _one_lap, _ring_frame, _section
from UI.model.variable_ring_loft import (bernstein_product, hollow_periodic_solid, sew_periodic_solid,
                                         _oriented_spans, _unit_arc)

ROTATING_ELLIPSE_RING = 'loft_closed_rotating_ellipse'
_QUADRANTS = (((1., 0.), (0., 1.)), ((0., 1.), (-1., 0.)),
              ((-1., 0.), (0., -1.)), ((0., -1.), (1., 0.)))


def _ellipse_matrix(rim, radial, up):
    """Use the unique symmetric positive-definite mapping of the unit disk.

    A long-axis arrow may reverse in an imported edge. The positive symmetry
    avoids introducing an arbitrary half-turn into the interpolated rim.
    """
    _, major, minor, long = rim
    if long is None:
        return major, 0., major
    u, v = long.dot(radial), long.dot(up)
    if abs(u*u + v*v - 1.) > 1.e-8:
        raise ValueError('The ellipse axis does not lie in the closed Loft section plane.')
    delta = major - minor
    return minor + delta*u*u, delta*u*v, minor + delta*v*v


def _ring_records(sections):
    records = [_section(face) for face in sections]
    center, major, axis_x, up = _ring_frame([outer[0] for outer, _, _ in records])
    axis_y = up.cross(axis_x).normalized()
    tolerance = max(1., major) * 1.e-7
    directions, stations, matrices, ratios = [], [], [], []
    has_hole = records[0][1] is not None
    for outer, hole, section_normal in records:
        offset = outer[0] - center
        if abs(offset.dot(up)) > tolerance or abs(offset.length - major) > tolerance:
            raise ValueError('The ellipse centers must lie on one circular centerline.')
        radial = offset.normalized()
        if abs(section_normal.dot(up.cross(radial))) < 1. - 1.e-8:
            raise ValueError('Each ellipse must be perpendicular to the circular centerline.')
        matrix = _ellipse_matrix(outer, radial, up)
        if outer[2] <= tolerance or math.hypot(*matrix[:2]) >= major - tolerance:
            raise ValueError('The rotating ellipse touches the ring axis or is too small.')
        if (hole is not None) != has_hole:
            raise ValueError('The elliptical bore must be consistent across all sections.')
        if hole is not None:
            inside = _ellipse_matrix(hole, radial, up)
            ratio = hole[1] / outer[1]
            if (hole[2] <= tolerance or (1. - ratio) * outer[2] <= tolerance
                    or any(abs(ratio * a - b) > tolerance for a, b in zip(matrix, inside, strict=True))):
                raise ValueError('Each elliptical bore must be a concentric scaled copy of its outer rim.')
            ratios.append(ratio)
        directions.append(radial)
        matrices.append(matrix)
        stations.append(math.atan2(radial.dot(axis_y), radial.dot(axis_x)))
    _one_lap(stations)
    return center, major, up, directions, stations, matrices, ratios


def _coefficients(a, b):
    return (a,) * 3 + (b,) * 3


def _skin(center, major, up, directions, matrices, ratios, tolerance):
    for i, radial in enumerate(directions):
        j = (i + 1) % len(directions)
        arc, v_weights = _unit_arc(radial, directions[j])
        cols = list(zip(*(tuple(p) for p in arc), strict=True))
        scalars = [_coefficients(a, b) for a, b in zip(matrices[i], matrices[j], strict=True)]
        if ratios:
            ratio_law = _coefficients(ratios[i], ratios[j])
            scalars = [bernstein_product(entries, ratio_law) for entries in scalars]
        one = (1.,) * len(scalars[0])
        base = [cad.Vector(p) * major for p in zip(*(bernstein_product(col, one) for col in cols), strict=True)]
        radial_terms = [
            [cad.Vector(p) for p in zip(*(bernstein_product(col, law) for col in cols), strict=True)]
            for law in scalars[:2]]
        axial_terms = [bernstein_product(v_weights, law) for law in scalars[1:]]
        norm = bernstein_product(v_weights, one)
        poles_v = len(norm)
        for start, finish in _QUADRANTS:
            mid = tuple((a + b) * math.sqrt(.5) for a, b in zip(start, finish, strict=True))
            poles = TColgp_Array2OfPnt(1, 3, 1, poles_v)
            weights = TColStd_Array2OfReal(1, 3, 1, poles_v)
            for u, ((co, si), w_u) in enumerate(zip((start, mid, finish), (1., math.sqrt(.5), 1.), strict=True), 1):
                for v, w_v in enumerate(norm):
                    p = (base[v] * w_u + radial_terms[0][v] * co + radial_terms[1][v] * si
                         + up * (axial_terms[0][v] * co + axial_terms[1][v] * si)) / (w_u * w_v)
                    poles.SetValue(u, v + 1, (center + p).to_pnt())
                    weights.SetValue(u, v + 1, w_u * w_v)
            surface = Geom_BezierSurface(poles, weights)
            maker = BRepBuilderAPI_MakeFace(surface, 0., 1., 0., 1., tolerance)
            if not maker.IsDone():
                raise ValueError('Could not construct a rotating elliptical ring patch.')
            yield maker.Face()


def _angular_speed(t, angle):
    co, si = math.cos(angle / 2.), math.sin(angle / 2.)
    x = (1. - t)**2 + 2. * t * (1. - t) * co + t*t * math.cos(angle)
    y = 2. * t * (1. - t) * si + t*t * math.sin(angle)
    dx = -2. * (1. - t) + 2. * (1. - 2. * t) * co + 2. * t * math.cos(angle)
    dy = 2. * (1. - 2. * t) * si + 2. * t * math.sin(angle)
    return (x*dy - y*dx) / (x*x + y*y)


def _volume(major, matrices, ratios, spans):
    parts = []
    for i, angle in enumerate(spans):
        j = (i + 1) % len(matrices)

        def at(t):
            blend = t**3 * (10. + t * (-15. + 6. * t))
            a, b, d = (p + (q - p) * blend for p, q in zip(matrices[i], matrices[j], strict=True))
            k = ratios[i] + (ratios[j] - ratios[i]) * blend if ratios else 0.
            return (a*d - b*b) * (1. - k*k) * _angular_speed(t, angle)

        parts.append(quad(at, 0., 1., epsabs=1.e-10, epsrel=1.e-10)[0])
    return math.pi * major * math.fsum(parts)


def closed_rotating_ellipse_loft(sections):
    if not 3 <= len(sections) <= 16:
        raise ValueError('Rotating elliptical Loft needs between three and 16 sections.')
    center, major, up, directions, stations, matrices, ratios = _ring_records(sections)
    spans = _oriented_spans(stations)
    tolerance = max(1., major) * 1.e-8
    outer = sew_periodic_solid(_skin(center, major, up, directions, matrices, [], tolerance), tolerance)
    if ratios:
        inner = sew_periodic_solid(_skin(center, major, up, directions, matrices, ratios, tolerance), tolerance)
        outer = hollow_periodic_solid(outer, inner)
    if not outer.is_valid or len(outer.solids()) != 1:
        raise ValueError('Rotating elliptical Loft did not form one valid solid.')
    prop = GProp_GProps()
    BRepGProp.VolumeProperties_s(outer.wrapped, prop, 1.e-9)
    expected = _volume(major, matrices, ratios, spans)
    if not math.isfinite(prop.Mass()) or prop.Mass() <= 1.e-9 or abs(prop.Mass() - expected) > 2.e-6 * max(1., expected):
        raise ValueError('Rotating elliptical Loft did not preserve the requested wall volume.')
    return outer
