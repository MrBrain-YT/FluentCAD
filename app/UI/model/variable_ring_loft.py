"""Periodic closed Loft through circular or elliptical sections with varying axes.

Each span is a rational tensor Bezier skin. The centerline stays an exact
circle and the section radius follows a bounded quintic smoothstep. A
zero first and second radius derivative at every station gives continuous
tangent and curvature across the joins, including the closing seam.
"""
from functools import lru_cache
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
from OCP.BRepGProp import BRepGProp
from OCP.BRepLib import BRepLib
from OCP.Geom import Geom_BezierSurface
from OCP.GProp import GProp_GProps
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array2OfReal
from OCP.TopoDS import TopoDS
from OCP.TopAbs import TopAbs_SHELL
from scipy.integrate import quad


@lru_cache(maxsize=16)
def _product_terms(n, m):
    return tuple(tuple((i, k - i, math.comb(n, i) * math.comb(m, k - i) / math.comb(n + m, k))
                       for i in range(max(0, k - m), min(n, k) + 1)) for k in range(n + m + 1))


def bernstein_product(first, second):
    """Exact degree elevation/product in the Bernstein basis."""
    n, m = len(first) - 1, len(second) - 1
    return tuple(sum(first[i] * second[j] * factor for i, j, factor in terms)
                 for terms in _product_terms(n, m))


def _unit_arc(start, end):
    middle = (start + end).normalized()
    weight = math.sqrt((1. + start.dot(end)) / 2)
    return (start, middle, end), (1., weight, 1.)


def _oriented_spans(angles):
    pairs = list(zip(angles, [*angles[1:], angles[0]], strict=True))
    gaps = [(b - a) % math.tau for a, b in pairs]
    sense = 1. if abs(math.fsum(gaps) - math.tau) < 1.e-6 else -1.
    gaps = [step if sense == 1. else math.tau - step for step in gaps]
    if abs(math.fsum(gaps) - math.tau) > 1.e-6:
        raise ValueError('Reorder variable closed sections into one lap.')
    if any(not 1.e-5 < step <= 5 * math.pi / 6 for step in gaps):
        raise ValueError('Add an intermediate section where the closed Loft spans more than 150°.')
    return gaps


def _patch_faces(center, major, axis, radial_vectors, radii, tolerance):
    quadrants = (
        ((1., 0.), (0., 1.)), ((0., 1.), (-1., 0.)),
        ((-1., 0.), (0., -1.)), ((0., -1.), (1., 0.)),
    )
    count = len(radii)
    for i, a in enumerate(radial_vectors):
        j = (i + 1) % count
        points, weights = _unit_arc(a, radial_vectors[j])
        cols = list(zip(*(tuple(p) for p in points), strict=True))
        first, last = radii[i], radii[j]
        radial_law = (first[0],) * 3 + (last[0],) * 3
        axial_law = (first[1],) * 3 + (last[1],) * 3
        ones = (1.,) * len(radial_law)
        elevated_w = bernstein_product(weights, ones)
        z_coeff = bernstein_product(weights, axial_law)
        radial_coeff = tuple(cad.Vector(value) for value in zip(
            *(bernstein_product(coords, radial_law) for coords in cols), strict=True))
        centerline = tuple(cad.Vector(value) * major for value in zip(
            *(bernstein_product(coords, ones) for coords in cols), strict=True))
        for (u0, u1) in quadrants:
            middle = tuple((a0 + a1) * math.sqrt(.5) for a0, a1 in zip(u0, u1, strict=True))
            numerators = (u0, middle, u1)
            u_weights = (1., math.sqrt(.5), 1.)
            poles, rational = TColgp_Array2OfPnt(1, 3, 1, 8), TColStd_Array2OfReal(1, 3, 1, 8)
            for x, ((u_cos, u_sin), u_weight) in enumerate(zip(numerators, u_weights, strict=True), 1):
                for v in range(8):
                    den = u_weight * elevated_w[v]
                    offset = (centerline[v] * u_weight + radial_coeff[v] * u_cos
                              + axis * (u_sin * z_coeff[v])) / den
                    poles.SetValue(x, v + 1, (center + offset).to_pnt())
                    rational.SetValue(x, v + 1, den)
            surface = Geom_BezierSurface(poles, rational)
            maker = BRepBuilderAPI_MakeFace(surface, 0., 1., 0., 1., tolerance)
            if not maker.IsDone():
                raise ValueError('Could not construct a regular periodic Loft patch.')
            yield maker.Face()


def sew_periodic_solid(faces, tolerance):
    sew = BRepBuilderAPI_Sewing(tolerance)
    for face in faces:
        sew.Add(face)
    sew.Perform()
    shell = sew.SewedShape()
    if (shell.IsNull() or shell.ShapeType() != TopAbs_SHELL or sew.NbFreeEdges() != 0
            or sew.NbMultipleEdges() != 0):
        raise ValueError('The variable closed Loft did not sew into one watertight shell.')
    native = TopoDS.Shell_s(shell)
    if not BRep_Tool.IsClosed_s(native):
        raise ValueError('The variable Loft seam is not closed.')
    maker = BRepBuilderAPI_MakeSolid(native)
    if not maker.IsDone():
        raise ValueError('Could not form the variable closed Loft solid.')
    solid = maker.Solid()
    if not BRepLib.OrientClosedSolid_s(solid):
        raise ValueError('The closed Loft shell could not be oriented.')
    output = cad.Solid(solid)
    if not output.is_valid or len(output.solids()) != 1:
        raise ValueError('Variable closed Loft did not form one valid solid.')
    return output


def hollow_periodic_solid(outer,*inners):
    outer_shell, = outer.shells()
    native = BRepBuilderAPI_MakeSolid(outer_shell.wrapped)
    for inner in inners:
        inner_shell,=inner.shells()
        native.Add(TopoDS.Shell_s(inner_shell.wrapped.Reversed()))
    if not native.IsDone():
        raise ValueError('The periodic Loft bore could not be installed.')
    result = native.Solid()
    if not BRepLib.OrientClosedSolid_s(result):
        raise ValueError('The periodic Loft shells could not be oriented.')
    return cad.Solid(result)


def _ring_solid(center, major, axis, directions, radii, tolerance):
    return sew_periodic_solid(_patch_faces(center, major, axis, directions, radii, tolerance), tolerance)


def ring_integrated_volume(major, radii, gaps, section_factor, *, radial_offsets=None):
    total = 0.
    for i, angle in enumerate(gaps):
        j = (i + 1) % len(radii)
        a, b = radii[i], radii[j]
        offset_start, offset_end = (0., 0.) if radial_offsets is None else (radial_offsets[i], radial_offsets[j])
        cosine, sine = math.cos(angle / 2), math.sin(angle / 2)

        def integrand(t):
            easing = t**3 * (10. + t * (-15. + 6. * t))
            radial, axial = (x + (y - x) * easing for x, y in zip(a, b, strict=True))
            # Angular speed for the rational quadratic arc can be evaluated
            # from its homogeneous planar numerators; their scale cancels.
            x = (1. - t)**2 + 2 * t * (1. - t) * cosine + t**2 * math.cos(angle)
            y = 2 * t * (1. - t) * sine + t**2 * math.sin(angle)
            dx = -2 * (1. - t) + 2 * (1. - 2 * t) * cosine + 2 * t * math.cos(angle)
            dy = 2 * (1. - 2 * t) * sine + 2 * t * math.sin(angle)
            centroid_radius = major + offset_start + easing * (offset_end - offset_start)
            return centroid_radius * radial * axial * (x * dy - y * dx) / (x * x + y * y)

        total += quad(integrand, 0., 1., epsabs=1.e-10, epsrel=1.e-10)[0]
    return total * section_factor


def variable_ring_loft(center, major, axis_x, axis_y, angles, outer, inner=None):
    if len(outer) > 24:
        raise ValueError('Variable closed Loft supports up to 24 circular or elliptical sections.')
    gaps = _oriented_spans(angles)
    directions = [axis_x * math.cos(angle) + axis_y * math.sin(angle) for angle in angles]
    axis = axis_x.cross(axis_y).normalized()
    tolerance = max(1., major) * 1.e-8
    try:
        solid = _ring_solid(center, major, axis, directions, outer, tolerance)
        expected = ring_integrated_volume(major, outer, gaps, math.pi)
        if inner is not None:
            inside = _ring_solid(center, major, axis, directions, inner, tolerance)
            solid = solid.cut(inside)
            expected -= ring_integrated_volume(major, inner, gaps, math.pi)
    except (ValueError, RuntimeError) as exc:
        raise ValueError(f'Could not construct the variable closed ring. {exc}') from exc
    if not hasattr(solid, 'solids') or len(solid.solids()) != 1 or not solid.is_valid:
        raise ValueError('The variable closed Loft did not preserve the solid and its bore.')
    volume = GProp_GProps()
    BRepGProp.VolumeProperties_s(solid.wrapped, volume, 1.e-9)
    observed = volume.Mass()
    if (not math.isfinite(observed) or observed <= 1.e-9
            or abs(observed - expected) > 2.e-6 * max(1., expected)):
        raise ValueError('The native periodic Loft did not preserve the requested section law.')
    return solid
