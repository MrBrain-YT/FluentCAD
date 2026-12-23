"""Full-net certificates for exact intersections of weighted spline sheets."""
import math

import build123d as cad
import numpy as np

from UI.model.weighted_spline_chart import _elevate, _net, _patches


def _lift(net, u=(1., 1.), v=(1., 1.)):
    return _elevate(_elevate(net, u, 0), v, 1)


def _coefficients(surface, weight, transform):
    return tuple(tuple(transform(cad.Vector(surface.Pole(i, j).Coord())) * w
                       for j, w in enumerate(row, 1))
                 for i, row in enumerate(weight, 1))


def _height_residuals(surface):
    u0, u1, v0, v1 = surface.Bounds()
    if min(u1-u0, v1-v0) <= 1.e-10:
        raise ValueError('The weighted spline intersection needs finite chart widths.')
    origin = cad.Vector(surface.Value(u0, v0).Coord())
    u = (cad.Vector(surface.Value(u1, v0).Coord()) - origin) / (u1-u0)
    v = (cad.Vector(surface.Value(u0, v1).Coord()) - origin) / (v1-v0)
    for patch, (a, b, c, d) in _patches(surface):
        weight = _net(patch)
        lifted = _lift(_coefficients(patch, weight, lambda point: point - origin))
        us = _lift(weight, (a-u0, b-u0))
        vs = _lift(weight, v=(c-v0, d-v0))
        for row, urow, vrow, wrow in zip(lifted, us, vs, _lift(weight), strict=True):
            for point, x, y, w in zip(row, urow, vrow, wrow, strict=True):
                yield (point-u*x-v*y)/w


def intrinsic_weighted_height(a, b):
    """Infer a ray from cross-multiplied native coefficient residuals."""
    residuals = tuple(row for surface in (a, b) for row in _height_residuals(surface))
    height = max(residuals, key=lambda row: row.length)
    if not math.isfinite(height.length) or height.length <= 1.e-7:
        raise ValueError('Choose two weighted native spline surfaces with a nonlinear height direction.')
    axis = height.normalized()
    if any(not math.isfinite(row.length) or (row-axis*row.dot(axis)).length > 2.e-8
           for row in residuals):
        raise ValueError('The two weighted native spline charts do not share an affine height direction.')
    return axis


def _degree_lift(net, du, dv):
    from UI.model.spline_polynomial_projection import _product

    v = tuple(_product(row, (1.,)*(dv+1)) for row in net)
    u = (_product(col, (1.,)*(du+1)) for col in zip(*v, strict=True))
    return np.array(tuple(zip(*u, strict=True)))


def _common_net(surface, normal, origin, m, n):
    weight = _net(surface)
    du, dv = m-surface.UDegree(), n-surface.VDegree()
    values = _coefficients(surface, weight, lambda point: (point-origin).dot(normal))
    lifted = _degree_lift(weight, du, dv)
    positive = float(np.max(lifted))
    return lifted/positive, _degree_lift(values, du, dv)/positive


def common_weight_height_difference(a, b, normal):
    """Subtract height numerators only after certifying a shared denominator."""
    m, n = max(a.UDegree(), b.UDegree()), max(a.VDegree(), b.VDegree())
    origin = cad.Vector(a.Value(0., 0.).Coord())
    wa, ha = _common_net(a, normal, origin, m, n)
    wb, hb = _common_net(b, normal, origin, m, n)
    if not np.all(np.abs(wa-wb) <= 2.e-10*np.minimum(wa, wb)):
        raise ValueError('The weighted native spline tiles do not share a proportional denominator.')
    difference = ha - hb
    if not np.isfinite(difference).all():
        raise ValueError('The weighted native spline height coefficients must be finite.')
    return difference
