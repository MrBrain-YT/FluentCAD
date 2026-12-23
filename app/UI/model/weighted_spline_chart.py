"""Directed native restrictions of rational charts with affine ray coordinates."""
import math

import build123d as cad
from OCP.Geom import Geom_BezierSurface, Geom_BSplineSurface, Geom_RectangularTrimmedSurface
from OCP.GeomConvert import GeomConvert_BSplineSurfaceToBezierSurface

from UI.model.parallel_sweep_native import BezierSpan

_CERTIFICATE = 2.e-8
_FORWARD = 2.e-7


def basis_surface(surface):
    while isinstance(surface, Geom_RectangularTrimmedSurface):
        surface = surface.BasisSurface()
    return surface


def is_weighted_spline(surface):
    surface = basis_surface(surface)
    return (isinstance(surface, (Geom_BezierSurface, Geom_BSplineSurface))
            and (surface.IsURational() or surface.IsVRational()))


def _elevate(net, coefficients, axis):
    """Multiply a rectangular Bernstein net by a scalar linear factor."""
    from UI.model.spline_polynomial_projection import _product

    if axis == 1:
        return tuple(_product(coefficients, row) for row in net)
    columns = tuple(_product(coefficients, col) for col in zip(*net, strict=True))
    return tuple(zip(*columns, strict=True))


def _net(patch):
    raw = tuple(tuple(patch.Weight(i, j) for j in range(1, patch.NbVPoles() + 1))
                for i in range(1, patch.NbUPoles() + 1))
    flat = tuple(value for row in raw for value in row)
    if not all(math.isfinite(value) and value > 0. for value in flat):
        raise ValueError('The weighted spline chart requires positive finite weights.')
    high = max(flat)
    if min(flat) / high < 1.e-7:
        raise ValueError('The weighted spline chart exceeds the weight conditioning budget.')
    return tuple(tuple(value / high for value in row) for row in raw)


def _patches(surface):
    if isinstance(surface, Geom_BezierSurface):
        yield surface, surface.Bounds()
        return
    from UI.model.spline_polynomial_projection import _knot_intervals

    u, v = (_knot_intervals(surface, axis) for axis in ('U', 'V'))
    if len(u) * len(v) > 256:
        raise ValueError('The target exceeds the native spline knot patch budget.')
    converter = GeomConvert_BSplineSurfaceToBezierSurface(surface)
    if (len(u), len(v)) != (converter.NbUPatches(), converter.NbVPatches()):
        raise ValueError('The native Bézier patch decomposition changed the spline knot grid.')
    for i, ua in enumerate(u, 1):
        for j, va in enumerate(v, 1):
            yield converter.Patch(i, j), (*ua, *va)


def _certify_patch(patch, bounds, origin, u, v, domain, transverse):
    weight = _net(patch)
    if patch.UDegree() + patch.VDegree() > 12:
        raise ValueError('The weighted spline chart exceeds the exact degree budget of 12.')
    h = tuple(tuple(transverse(cad.Vector(patch.Pole(i, j).Coord()) - origin) * w
                    for j, w in enumerate(row, 1)) for i, row in enumerate(weight, 1))
    # Cross multiply in the original tensor chart. Degree-elevate H on
    # both axes, then compare every coefficient with W*(u A + v B).
    h = _elevate(_elevate(h, (1., 1.), 0), (1., 1.), 1)
    w = _elevate(_elevate(weight, (1., 1.), 0), (1., 1.), 1)
    a = _elevate(_elevate(weight, (bounds[0] - domain[0], bounds[1] - domain[0]), 0), (1., 1.), 1)
    b = _elevate(_elevate(weight, (1., 1.), 0), (bounds[2] - domain[2], bounds[3] - domain[2]), 1)
    for hrow, wrow, arow, brow in zip(h, w, a, b, strict=True):
        for observed, scale, au, bv in zip(hrow, wrow, arow, brow, strict=True):
            residual = (observed - u * au - v * bv).length
            if not math.isfinite(residual) or residual > scale * _CERTIFICATE:
                raise ValueError('The weighted chart is not affine transverse to the selected vector.')


def certified_weighted_chart(surface, ray):
    """Recover a unique chart coordinate by proving, not fitting, an affine image."""
    if not is_weighted_spline(surface) or surface.IsUPeriodic() or surface.IsVPeriodic():
        raise ValueError('Choose a finite nonperiodic weighted spline chart.')
    u0, u1, v0, v1 = domain = surface.Bounds()
    if not all(math.isfinite(k) for k in domain) or min(u1-u0, v1-v0) <= 1.e-10:
        raise ValueError('The weighted spline chart has no bounded interval.')

    def transverse(vector):
        return vector - ray * vector.dot(ray)

    origin = cad.Vector(surface.Value(u0, v0).Coord())
    u = transverse(cad.Vector(surface.Value(u1, v0).Coord()) - origin) / (u1 - u0)
    v = transverse(cad.Vector(surface.Value(u0, v1).Coord()) - origin) / (v1 - v0)
    a, b, cross = u.dot(u), v.dot(v), u.dot(v)
    determinant = a*b - cross**2
    if min(a, b) <= 1.e-12 or not math.isfinite(determinant) or determinant <= a*b*1.e-10:
        raise ValueError('The weighted native chart collapses along the chosen projection vector.')
    for patch, bounds in _patches(surface):
        _certify_patch(patch, bounds, origin, u, v, domain, transverse)

    def coordinates(point):
        q = transverse(point - origin)
        x, y = q.dot(u), q.dot(v)
        du, dv = (b*x-cross*y)/determinant, (a*y-cross*x)/determinant
        if not math.isfinite(du) or not math.isfinite(dv) or (q-u*du-v*dv).length > _FORWARD:
            raise ValueError('The source ray is not represented by the weighted native spline chart.')
        return du + u0, dv + v0

    return coordinates, transverse


def compose_weighted_patch(patch, uv, span, ray, transverse):
    """Native rational patch composed with a native rational source span."""
    from UI.model.spline_polynomial_projection import _homogeneous_basis, _product

    m, n = patch.UDegree(), patch.VDegree()
    count = (len(span.poles)-1)*(m+n) + 1
    if not 3 <= count <= 13:
        raise ValueError('The weighted spline projection exceeds the exact degree budget of 12.')
    source_weights = span.weights
    a = _homogeneous_basis(tuple(u*w for (u, _v), w in zip(uv, source_weights, strict=True)), source_weights, m)
    b = _homogeneous_basis(tuple(v*w for (_u, v), w in zip(uv, source_weights, strict=True)), source_weights, n)
    target_weights = _net(patch)
    origin = span.poles[0]
    numerator = [cad.Vector() for _ in range(count)]
    denominator = [0.] * count
    for i, factors_u in enumerate(a):
        for j, factors_v in enumerate(b):
            pole = cad.Vector(patch.Pole(i+1, j+1).Coord()) - origin
            w = target_weights[i][j]
            for k, basis in enumerate(_product(factors_u, factors_v)):
                coefficient = w*basis
                denominator[k] += coefficient
                numerator[k] += pole*coefficient
    high = max(denominator)
    if high <= 0. or min(denominator) < 1.e-8 * high:
        raise ValueError('The projected rational spline weights exceed the exact conditioning budget.')

    source_num = tuple((p-origin)*w for p, w in zip(span.poles, source_weights, strict=True))
    common = _product(source_weights, denominator)
    result = _product(source_weights, numerator)
    author = _product(denominator, source_num)
    for q, p, weight in zip(result, author, common, strict=True):
        displacement = (q-p) / weight
        if (not math.isfinite(displacement.length) or transverse(displacement).length > _FORWARD
                or displacement.dot(ray) < -_FORWARD):
            raise ValueError('The complete native spline curve is not certified first-forward along this vector.')
    poles = tuple(origin + q/w for q, w in zip(numerator, denominator, strict=True))
    return BezierSpan(poles, tuple(w/high for w in denominator)).edge()
