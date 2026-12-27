"""Full-net certificates for exact intersections of weighted spline sheets."""
import math

import build123d as cad
import numpy as np

from UI.model.weighted_spline_chart import _elevate, _net, _patches


class SplineWeightLawMismatch(ValueError):
    """The two exact weighted tiles do not share one denominator law."""


class SplineDistinctWeightLawRequired(ValueError):
    """The distinct-denominator recipe has no remaining distinct tile."""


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
    if not _proportional(wa,wb):
        raise SplineWeightLawMismatch('The weighted native spline tiles do not share a proportional denominator.')
    difference = ha - hb
    if not np.isfinite(difference).all():
        raise ValueError('The weighted native spline height coefficients must be finite.')
    return difference

def _proportional(a,b):
    return bool(np.all(np.abs(a-b) <= 2.e-10*np.minimum(a,b)))


def _tensor_product(first,second):
    """Multiply 2D Bernstein coefficient nets without fitting or sampling."""
    from UI.model.spline_polynomial_projection import _product

    nu,nv = (a+b-1 for a,b in zip(first.shape,second.shape,strict=True))
    if max(nu,nv)>11:
        raise ValueError('The distinct weighted spline intersection exceeds its native degree budget.')
    a_basis,b_basis = np.eye(first.shape[1]),np.eye(second.shape[1])
    product = np.zeros((nu,nv),dtype=float)
    for i, a in enumerate(first.T):
        for j, b in enumerate(second.T):
            product += np.outer(_product(a,b),_product(a_basis[i],b_basis[j]))
    return product


def distinct_weight_height_difference(a,b,normal):
    """Return one exact cross numerator and whether this tile needs it."""
    m,n=max(a.UDegree(),b.UDegree()),max(a.VDegree(),b.VDegree())
    origin=cad.Vector(a.Value(0.,0.).Coord())
    wa,ha=_common_net(a,normal,origin,m,n)
    wb,hb=_common_net(b,normal,origin,m,n)
    if _proportional(wa,wb):
        return ha-hb,False

    # Convolve the original degree nets, not the elevated comparison
    # copies. The comparison only establishes which law this tile needs.
    wa,ha=_common_net(a,normal,origin,a.UDegree(),a.VDegree())
    wb,hb=_common_net(b,normal,origin,b.UDegree(),b.VDegree())
    common=_tensor_product(wa,wb)
    top=float(common.max())
    if not np.all(np.isfinite(common)) or top<=0. or float(common.min())<top*1.e-10:
        raise ValueError('The distinct weighted spline intersection has an unstable positive denominator.')
    cross=_tensor_product(ha,wb)-_tensor_product(hb,wa)
    cross/=top
    if not np.all(np.isfinite(cross)):
        raise ValueError('The weighted native spline height coefficients must be finite.')
    return cross,True
