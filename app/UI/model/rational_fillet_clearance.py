"""Conservative whole-curve clearance bound for a native rational fillet edge."""

from math import comb, inf, isfinite

import numpy as np
from OCP.Geom import Geom_BezierCurve, Geom_BSplineCurve
from OCP.GeomConvert import GeomConvert_BSplineCurveToBezierCurve

from UI.model.curve_spans import native_curve


def _product(a, b, combine):
    n, m = len(a)-1, len(b)-1
    result = np.zeros((n+m+1, 3))
    for i, x in enumerate(a):
        for j, y in enumerate(b):
            result[i+j] += combine(x,y)*(comb(n,i)*comb(m,j)/comb(n+m,i+j))
    return result


def _derivative(poles):
    return (len(poles)-1)*np.diff(poles, axis=0)


def _half(poles):
    levels = [poles]
    while len(levels[-1]) > 1:
        row=levels[-1]
        levels.append(.5*(row[:-1]+row[1:]))
    return np.array([row[0] for row in levels]), np.array([row[-1] for row in reversed(levels)])


def _bound(weighted, weights, direction, depth=0):
    # For C=H/W, write A=H'W-H W'. Then C'=A/W² and
    # |kappa| = W² |A x A'| / |A|³. Bernstein convex hulls
    # bound the denominator away from zero and bound the numerator.
    tangent = (_product(_derivative(weighted),weights,lambda p,w:p*w)
               -_product(weighted,_derivative(weights),lambda p,w:p*w))
    lower = float(np.min(tangent@direction))
    if lower <= 1.e-10:
        if depth >= 7:
            raise ValueError('The rational radius law needs a monotone, nonsingular native edge.')
        left, right = _half(weighted)
        wl, wr = _half(weights)
        return min(_bound(left,wl,direction,depth+1), _bound(right,wr,direction,depth+1))
    cross = _product(tangent,_derivative(tangent),np.cross)
    upper = float(np.max(np.linalg.norm(cross,axis=1)))*float(np.max(weights))**2
    if not isfinite(lower) or not isfinite(upper):
        raise ValueError('The rational spline curvature clearance must be finite and well conditioned.')
    return inf if upper == 0. else lower**3/upper


def rational_radius_bound(edge):
    """Minimum verified source curvature radius over up to 24 exact spans."""
    curve, first, last = native_curve(edge)
    if (not isinstance(curve,(Geom_BezierCurve,Geom_BSplineCurve)) or not curve.IsRational()
            or edge.is_closed or curve.IsPeriodic() or not 2 <= curve.Degree() <= 5
            or curve.NbPoles() > 40 or not isfinite(first) or not isfinite(last) or last-first <= 1.e-10):
        raise ValueError('Choose an open rational spline of degree two through five.')
    curve = curve.Copy()
    if isinstance(curve,Geom_BezierCurve):
        if first != 0. or last != 1.:
            curve.Segment(first,last)
        spans = (curve,)
    else:
        curve.Segment(first,last)
        degree = curve.Degree()
        if any(curve.Multiplicity(i)>degree-2 for i in range(2,curve.NbKnots())):
            raise ValueError('A rational varying-radius edge must be C2 across all internal knots.')
        convert = GeomConvert_BSplineCurveToBezierCurve(curve)
        if not 1 <= convert.NbArcs() <= 24:
            raise ValueError('Choose a rational spline with at most 24 native spans.')
        spans = tuple(convert.Arc(i) for i in range(1,convert.NbArcs()+1))
    origin=np.array(spans[0].Pole(1).Coord())
    chord=np.array(spans[-1].Pole(spans[-1].NbPoles()).Coord())-origin
    length=float(np.linalg.norm(chord))
    if not isfinite(length) or length<=1.e-6:
        raise ValueError('The rational radius law needs distinct curve ends.')
    direction=chord/length
    bounds=[]
    for span in spans:
        count=span.NbPoles()
        poles=np.array([span.Pole(i).Coord() for i in range(1,count+1)])-origin
        weights=np.array([span.Weight(i) for i in range(1,count+1)])
        if not np.all(np.isfinite(poles)) or not np.all(np.isfinite(weights)) or np.min(weights)<=0.:
            raise ValueError('The rational spline contains invalid poles or weights.')
        weights/=np.max(weights)
        if np.min(weights) < 1.e-7:
            raise ValueError('The rational spline weights are too ill-conditioned for a radius law.')
        bounds.append(_bound(poles*weights[:,None],weights,direction))
    return min(bounds)
