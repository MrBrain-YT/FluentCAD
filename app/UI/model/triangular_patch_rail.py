"""Exact interior polynomial rail restriction for a triangular Spatial Patch."""

import math
from dataclasses import dataclass

import build123d as cad
import numpy as np
from numpy.polynomial import Polynomial

from UI.model.spatial_coons_patch import _native_polynomial

TRIANGULAR_RAIL_CONSTRAINT = 'native_triangular_interior_rail'
TRIANGULAR_RAIL_ARCHIVE = 482
TRIANGULAR_RAIL_POINTS_ARCHIVE = 483
TRIANGULAR_RAIL_FAMILY = 'native_triangular_rail_family'
TRIANGULAR_RAIL_FAMILY_ARCHIVE = 484
_TOL = 1.e-7


def triangular_family_references(args):
    from UI.model.multi_rail_patch import multi_rail_arguments

    if args.get(TRIANGULAR_RAIL_FAMILY) is not True:
        raise ValueError('Choose two compatible triangular rails.')
    references = multi_rail_arguments({key:value for key,value in args.items() if key != TRIANGULAR_RAIL_FAMILY})
    if len(references) != 2:
        raise ValueError('Choose two compatible triangular rails.')
    return references


def _affine_power(x,y,bias,degree):
    for i in range(degree+1):
        for j in range(degree-i+1):
            k = degree-i-j
            yield i,j,math.comb(degree,i)*math.comb(degree-i,j)*x**i*y**j*bias**k


def _bernstein_power(values):
    degree = len(values)-1
    t = Polynomial((0.,1.))
    return sum((math.comb(degree,i)*float(p)*t**i*(1.-t)**(degree-i) for i,p in enumerate(values)),
               Polynomial([0.]))


def _chord(poles,origin,u,v,normal):
    frame = np.column_stack((u,v))
    data = poles-origin
    projected = data@np.linalg.pinv(frame).T
    barycentric = np.column_stack((1.-projected.sum(axis=1),projected))
    first,last = barycentric[0],barycentric[-1]
    weights = np.linspace(0.,1.,len(poles))[:,None]
    linear = projected[0]*(1.-weights)+projected[-1]*weights
    if np.max(np.linalg.norm((linear-projected)@frame.T,axis=1)) > _TOL*.25:
        raise ValueError('The triangular rail must have a straight affine projection.')
    constant = [i for i in range(3) if abs(last[i]-first[i]) <= _TOL and .12 <= first[i] <= .88]
    if len(constant) != 1:
        raise ValueError('The triangular rail must span two sides parallel to the third side.')
    fixed, = constant
    start_zero = [i for i in range(3) if abs(first[i])<=_TOL]
    end_zero = [i for i in range(3) if abs(last[i])<=_TOL]
    if (len(start_zero) != 1 or len(end_zero) != 1 or start_zero == end_zero
            or fixed in start_zero+end_zero or np.min(barycentric) < -_TOL):
        raise ValueError('The triangular rail must span two sides parallel to the third side.')
    varying, = start_zero
    station = (first[fixed]+last[fixed])*.5
    # Snap the analytically certified chord to an exact barycentric
    # station, rather than leaving near-zero endpoint coordinates.
    start = np.zeros(3)
    end = np.zeros(3)
    start[fixed] = end[fixed] = station
    start[end_zero[0]] = end[varying] = 1.-station
    if np.max(np.linalg.norm((np.array((start[1:],end[1:]))-projected[[0,-1]])@frame.T,axis=1)) > _TOL*.5:
        raise ValueError('The triangular rail must span two sides parallel to the third side.')
    return start,end,varying,fixed,station,data@normal


_BARYCENTRIC_FORMS = ((-1.,-1.,1.),(1.,0.,0.),(0.,1.,0.))


@dataclass(frozen=True)
class _RailPlan:
    correction: np.ndarray
    record: tuple
    fixed: int
    station: float
    start: np.ndarray
    end: np.ndarray
    quotient: Polynomial


def _bubble_polynomial(quotient,affine,degree):
    x,y,bias = affine
    correction = np.zeros((degree+2,degree+2))
    for power,value in enumerate(quotient.coef):
        for i,j,weight in _affine_power(x,y,bias,power):
            term = float(value)*weight
            correction[i+1,j+1] += term
            correction[i+2,j+1] -= term
            correction[i+1,j+2] -= term
    return correction


def _rail_correction(rail,baseline,origin,u,v,normal,degree):
    """Fit a whole interior rail while the correction vanishes on all three rims."""
    knots, poles = _native_polynomial(rail,degree,degree+1)
    if len(knots) != 2*(degree+1):
        raise ValueError('The triangular rail must be a single polynomial span.')
    start,end,varying,fixed,station,heights = _chord(poles,origin,u,v,normal)
    # Extending the rail residual away from its chord must not depend on
    # the original edge traversal direction. Orient in a canonical
    # barycentric coordinate before building its extension polynomial.
    canonical = next(i for i in range(3) if i != fixed)
    if varying != canonical:
        start,end = end,start
        poles,heights = poles[::-1],heights[::-1]
        varying = canonical
    uu = Polynomial((start[1],end[1]-start[1]))
    vv = Polynomial((start[2],end[2]-start[2]))
    on_chord = sum((float(baseline[i,j])*uu**i*vv**j for i in range(degree+1)
                    for j in range(degree+1-i) if baseline[i,j]),Polynomial([0.]))
    difference = _bernstein_power(heights)-on_chord
    if max(abs(difference(0.)),abs(difference(1.))) > _TOL*.45:
        raise ValueError('Both triangular rail endpoints must meet the existing boundary curves.')
    quotient,remainder = divmod(difference,Polynomial((0.,1.,-1.)))
    if np.max(np.abs(remainder.coef)) > _TOL*.45:
        raise ValueError('Both triangular rail endpoints must meet the existing boundary curves.')
    quotient = quotient/(station*(1.-station)**2)
    if quotient.degree() > degree-2:
        raise ValueError('The triangular rail would require an unsupported polynomial degree.')
    affine = tuple(value/(1.-station) for value in _BARYCENTRIC_FORMS[varying])
    # On this chord (1-u-v)*u*v is station*(1-station)^2*t*(1-t).
    correction = _bubble_polynomial(quotient,affine,degree)
    bound = np.linalg.svd(np.column_stack((u,v)),compute_uv=False)[-1]
    if not np.all(np.isfinite(correction)) or float(np.sum(np.abs(correction))) > 48.*bound:
        raise ValueError('The triangular rail exceeds the bounded surface height.')
    return _RailPlan(correction,(uu,vv,poles),fixed,station,start,end,quotient)


def _add_affine_product(target, source, line):
    for i,j in zip(*np.nonzero(source),strict=True):
        value = source[i,j]
        target[i,j] += value*line[0]
        target[i+1,j] += value*line[1]
        target[i,j+1] += value*line[2]


def _crossing_parameter(plan,other):
    x,y,bias = _BARYCENTRIC_FORMS[other.fixed]
    length = plan.end[other.fixed]-plan.start[other.fixed]
    if abs(length)<.12:
        raise ValueError('The triangular rails do not form a well-conditioned crossing.')
    return (x/length,y/length,(bias-plan.start[other.fixed])/length)


def _crossing_rail_corrections(first,second,degree):
    remaining = 1.-first.station-second.station
    if remaining < .08:
        raise ValueError('Crossing rails must meet strictly inside the triangular boundary.')
    intersection = np.empty(3)
    intersection[first.fixed] = first.station
    intersection[second.fixed] = second.station
    intersection[3-first.fixed-second.fixed] = remaining
    charts = (_crossing_parameter(first,second),_crossing_parameter(second,first))
    q0,q1 = (float(plan.quotient(x*intersection[1]+y*intersection[2]+bias))
             for plan,(x,y,bias) in zip((first,second),charts,strict=True))
    if min(intersection) <= 0. or abs(q0-q1)*float(np.prod(intersection)) > _TOL*.25:
        raise ValueError('The two triangular rails disagree at their interior crossing.')
    # Extend each quotient using the OTHER rail's barycentric coordinate.
    # It is constant along that other rail and only the shared crossing
    # value is counted twice. The bubble keeps the three original rims.
    result = _bubble_polynomial(first.quotient,charts[0],degree)
    result += _bubble_polynomial(second.quotient,charts[1],degree)
    result -= _bubble_polynomial(Polynomial([q0]),(0.,0.,0.),degree)
    return result


def triangular_rail_family(rails,baseline,origin,u,v,normal,degree):
    if not 1<=len(rails)<=2:
        raise ValueError('Choose one or two compatible triangular rails.')
    plans = [_rail_correction(rail,baseline,origin,u,v,normal,degree) for rail in rails]
    if len(plans)==1:
        result = plans[0].correction.copy()
    else:
        first,second = plans
        if first.fixed != second.fixed:
            result = _crossing_rail_corrections(first,second,degree)
        else:
            coordinate = ((1.,-1.,-1.),(0.,1.,0.),(0.,0.,1.))[first.fixed]
            separation = first.station-second.station
            if abs(separation)<.1:
                raise ValueError('The two triangular rails must be separated by at least 10% of the triangle altitude.')
            result = np.zeros((degree+3,degree+3))
            # Lagrange weights in the shared barycentric coordinate. Each
            # correction is selected exactly on its own chord.
            _add_affine_product(result,first.correction,((coordinate[0]-second.station)/separation,
                                                        coordinate[1]/separation,coordinate[2]/separation))
            _add_affine_product(result,second.correction,((first.station-coordinate[0])/separation,
                                                         -coordinate[1]/separation,-coordinate[2]/separation))
    if not np.all(np.isfinite(result)):
        raise ValueError('The triangular rail exceeds the bounded surface height.')
    result[:degree+1,:degree+1] += baseline
    return result,tuple(plan.record for plan in plans)


def _line(uu,vv):
    direction = np.array((uu.coef[1] if uu.degree() else 0.,vv.coef[1] if vv.degree() else 0.))
    perpendicular = np.array((-direction[1],direction[0]))/np.linalg.norm(direction)
    anchor = np.array((uu(0.),vv(0.)))
    return (-float(anchor@perpendicular),*tuple(perpendicular))


def triangular_rail_point_polynomial(monomials, traces, origin, u, v, normal, points):
    """Fit named points while leaving every rim and the complete rail fixed."""
    if not points:
        return monomials, ()
    if len(points)>2:
        raise ValueError('Triangular Rail Patch supports at most two construction points.')
    frame = np.column_stack((u,v))
    inverse = np.linalg.pinv(frame)
    width = np.linalg.svd(frame,compute_uv=False)[-1]
    lines = tuple(_line(uu,vv) for uu,vv,_ in traces)
    rows, residuals, stations = [], [], []
    basis = ((0,0),(1,0),(0,1))
    for point in points:
        if not isinstance(point,cad.Vector) or not all(math.isfinite(value) for value in tuple(point)):
            raise ValueError('Choose a finite construction point for Triangular Patch.')
        delta = np.array(tuple(point))-origin
        x,y = tuple(float(c) for c in inverse@delta)
        a = 1.-x-y
        if min(a,x,y)<.08:
            raise ValueError('Triangular Patch points must project at least 8% inside all three sides.')
        if any(math.hypot(x-px,y-py)<.08 for px,py in stations):
            raise ValueError('The selected triangular points cannot be constrained independently.')
        stations.append((x,y))
        target = float(delta@normal)
        if abs(target)>width:
            raise ValueError('The selected triangular Patch exceeds its bounded height range.')
        residual = target-np.polynomial.polynomial.polyval2d(x,y,monomials)
        across = tuple(bias+p*x+q*y for bias,p,q in lines)
        if any(abs(value)<_TOL for value in across):
            if abs(residual)>_TOL*.25:
                raise ValueError('A triangular construction point disagrees with the selected rail.')
            continue
        factor = a*x*y*math.prod(across)
        rows.append([factor*x**i*y**j for i,j in basis])
        residuals.append(residual)
    if not rows:
        return monomials,tuple(stations)
    matrix = np.asarray(rows)
    singular = np.linalg.svd(matrix,compute_uv=False)
    if singular[-1]<1.e-6 or singular[0]/singular[-1]>1.e4:
        raise ValueError('The selected triangular points cannot be constrained independently.')
    values = np.linalg.pinv(matrix,rcond=1.e-12)@np.asarray(residuals)
    if (not np.all(np.isfinite(values)) or np.max(np.abs(values))>12.*width
            or np.max(np.abs(matrix@values-residuals))>_TOL*.25):
        raise ValueError('The selected triangular Patch exceeds its bounded height range.')
    # Multiply the free affine polynomial by (1-u-v)*u*v and each
    # rail's affine equation. No rim or complete rail can change.
    correction = np.zeros((5,5))
    for (i,j), value in zip(basis,values,strict=True):
        correction[i+1,j+1] += value
        correction[i+2,j+1] -= value
        correction[i+1,j+2] -= value
    for line in lines:
        extended = np.zeros((correction.shape[0]+1,correction.shape[1]+1))
        _add_affine_product(extended,correction,line)
        correction = extended
    size = max(monomials.shape[0],correction.shape[0])
    corrected = np.zeros((size,size))
    corrected[:monomials.shape[0],:monomials.shape[1]] = monomials
    corrected[:correction.shape[0],:correction.shape[1]] += correction
    return corrected,tuple(stations)


def verify_triangular_rail(support, uu, vv, poles):
    degree = len(poles)-1
    for t in np.linspace(0.,1.,2*(support.UDegree()+support.VDegree())+3):
        coefficients = np.array([math.comb(degree,i)*t**i*(1.-t)**(degree-i)
                                 for i in range(degree+1)])
        actual = np.array(support.Value(float(uu(t)),float(vv(t))).Coord())
        if np.linalg.norm(actual-coefficients@poles) > _TOL:
            raise ValueError('The triangular surface did not preserve the complete native rail.')


def fit_triangular_rail_family(boundary,sources,points=()):
    from UI.model.rail_patch import RAIL_PATCH_KIND, native_bezier_rail
    from UI.model.surface_body import SurfaceBody
    from UI.model.triangular_patch import triangular_spatial_patch

    if (not isinstance(boundary,SurfaceBody) or boundary.face.geom_type != cad.GeomType.BEZIER
            or len(boundary.face.edges()) != 3 or boundary.face.inner_wires()):
        raise ValueError('Choose an earlier native triangular Spatial Patch.')
    native = tuple(native_bezier_rail(body,side)[1] for body,side in sources)
    original = boundary.face
    result = triangular_spatial_patch(list(original.edges()),rails=native,points=points).face
    if result.normal_at(.25,.25).dot(original.normal_at(.25,.25)) < 0.:
        from OCP.TopoDS import TopoDS
        result = cad.Face(TopoDS.Face_s(result.wrapped.Reversed()))
    return SurfaceBody(result,RAIL_PATCH_KIND)


def fit_triangular_rail(boundary,rail_body,side,points=()):
    return fit_triangular_rail_family(boundary,((rail_body,side),),points)
