"""Conservative cyclic normal-tube clearance for a complete native closed spline.

Exact positive-rational Bézier decomposition, local common forward directions
on overlapping neighboring spans (including the wrap), and nonlocal convex
control-hull separation. No sampled curvature or sampled self-clearance is
used as the clearance bound. The periodic seam may be numerically G1
within native CAD tolerances rather than structurally C1; the completed
closed shell and volume are checked separately by the Pipe builder. Private
subdivision never changes the saved axis.
"""
import math

import build123d as cad

from UI.model.bezier_pipe_certificate import _derivative_hulls
from UI.model.parallel_sweep_native import BezierSpan,_convert_edge
from UI.model.curve_spans import native_curve

_MAX_SPANS=128
_MAX_SUBDIVISIONS=24000
_TOL=2.e-7


def _half(span):
    """Homogeneous de Casteljau at 1/2, preserving the rational curve."""
    level=tuple(zip(span.poles,span.weights,strict=True))
    left,right=[level[0]],[level[-1]]
    while len(level)>1:
        refined=[]
        for (a,wa),(b,wb) in zip(level,level[1:]):
            denom=wa+wb
            refined.append(((a*wa+b*wb)/denom,denom*.5))
        level=tuple(refined);left.append(level[0]);right.append(level[-1])
    def make(items):
        poles,weights=zip(*items,strict=True)
        return BezierSpan(poles,weights)
    return make(left),make(tuple(reversed(right)))


def _tangent(span,at_end):
    delta=(span.poles[-1]-span.poles[-2] if at_end else span.poles[1]-span.poles[0])
    if not math.isfinite(delta.length) or delta.length<=1.e-10:
        raise ValueError('The closed spline Pipe needs a regular native tangent at every joint.')
    return delta.normalized()


def _join(first,second):
    if ((first.poles[-1]-second.poles[0]).length>_TOL
            or _tangent(first,True).dot(_tangent(second,False))<1.-1.e-12):
        raise ValueError('The closed spline Pipe needs directed tangent continuity at every joint.')


def _pair_radius(first,second):
    """Prove common monotone direction and regular local normal embedding."""
    chord=second.poles[-1]-first.poles[0]
    if chord.length<=1.e-7:
        raise ValueError('The closed spline Pipe cannot prove local forward progress.')
    axis=chord.normalized()
    m_values,M_values=[],[]
    for span in (first,second):
        points=tuple(pole-span.poles[0] for pole in span.poles)
        m,M=_derivative_hulls(points,span.weights,axis)
        m_values.append(m);M_values.append(M)
    m,M=min(m_values),max(M_values)
    if not math.isfinite(m) or m<=1.e-7 or not math.isfinite(M) or M<0.:
        raise ValueError('The closed spline Pipe cannot prove local forward progress.')
    # Parameterize the pair by consecutive unit intervals. Projection
    # progress >= m, and T is continuous across the joint with Lipschitz
    # bound K <= M/m on both intervals (speed may change). If two normal
    # disks of radius r intersect, parameter distance d <= 2r/m. Along
    # the initial unit tangent, displacement is >= m*d*(1-(K*d)^2/2),
    # whereas the second normal disk contributes at most r*K*d. At
    # r <= .2*m/K these bounds contradict each other. This also keeps r
    # below the local radius of curvature m/K.
    return math.inf if M==0. else .2*m*(m/M)


def _partition(spans):
    spans=list(spans)
    if len(spans)<3:
        spans=[half for span in spans for half in _half(span)]
    if len(spans)<3:
        spans=[half for span in spans for half in _half(span)]
    while len(spans)<=_MAX_SPANS:
        failed=set();radii=[]
        for i,first in enumerate(spans):
            second=spans[(i+1)%len(spans)]
            _join(first,second)
            try:radii.append(_pair_radius(first,second))
            except ValueError:failed.update((i,(i+1)%len(spans)))
        if not failed:
            if not all(radius>1.e-9 for radius in radii):
                raise ValueError('The closed spline Pipe has no positive local clear radius.')
            return tuple(spans),min(radii)
        spans=[half for i,span in enumerate(spans) for half in (_half(span) if i in failed else (span,))]
    raise ValueError('Could not certify local clearance within the closed spline span budget.')


def _bounds(span):
    return tuple((min(coords),max(coords)) for coords in zip(*(tuple(pole) for pole in span.poles),strict=True))


def _distance(a,b):
    return math.sqrt(sum(max(0.,lo_b-hi_a,lo_a-hi_b)**2 for (lo_a,hi_a),(lo_b,hi_b) in zip(a,b,strict=True)))


def _diameter(bounds):
    return sum((high-low)**2 for low,high in bounds)


def _nonlocal_lower(first,second,target,budget):
    """Lower bound from positive-weight convex hulls, not curve samples."""
    pending=[(first,second,0)];lower=math.inf
    while pending:
        a,b,depth=pending.pop();budget[0]-=1
        if budget[0]<0:
            raise ValueError('Could not certify nonlocal clearance within the closed spline subdivision budget.')
        box_a,box_b=_bounds(a),_bounds(b)
        distance=max(0.,_distance(box_a,box_b)-_TOL)
        if distance>=target or depth>=10:
            if distance<=1.e-9:
                raise ValueError('The closed spline has uncertified nonlocal self-clearance.')
            lower=min(lower,distance);continue
        # Splitting the larger convex hull can improve the valid lower
        # bound. If a disjoint pair truly gets close, the leaves give a
        # smaller but still conservative bound instead of assuming reach.
        if _diameter(box_a)>=_diameter(box_b):
            pending.extend((half,b,depth+1) for half in _half(a))
        else:
            pending.extend((a,half,depth+1) for half in _half(b))
    return lower


def certified_closed_spline_pipe_radius(edge):
    if (edge.geom_type!=cad.GeomType.BSPLINE or not edge.is_closed or len(edge.vertices())!=1
            or not edge.is_valid or not math.isfinite(edge.length) or edge.length<=1.e-6
            or edge.tangent_at(0.).dot(edge.tangent_at(1.))<1.-1.e-12):
        raise ValueError('Choose one complete regular directed closed native B-spline for this Pipe.')
    curve,first,last=native_curve(edge)
    if (any(first<curve.Knot(i)<last and curve.Multiplicity(i)>=curve.Degree() for i in range(1,curve.NbKnots()+1))
            or not curve.IsPeriodic() or abs((last-first)-curve.Period())>1.e-9):
        raise ValueError('The closed spline Pipe needs a complete native period and continuous interior tangents.')
    # The kernel can represent a genuinely near-G1 closure with full seam
    # multiplicity. Demand endpoint and control tangent agreement at the
    # native numerical tolerance, and separately validate the resulting
    # closed solid. This is not a manufacturing/gauge tolerance claim.
    original=_convert_edge(edge)
    if not original:
        raise ValueError('The closed spline has no complete native span decomposition.')
    # Center every control pole once, avoiding cancellation far from world origin.
    origin=original[0].poles[0]
    local=tuple(span.shifted(-origin) for span in original)
    spans,radius=_partition(local)
    if not math.isfinite(radius) or radius<=1.e-9:
        raise ValueError('The closed spline has no finite positive clearance certificate.')
    budget=[_MAX_SUBDIVISIONS];n=len(spans)
    for i,first in enumerate(spans):
        for j in range(i+2,n):
            if i==0 and j==n-1:continue # wrap adjacency proved above
            lower=_nonlocal_lower(first,spans[j],2.5*radius,budget)
            radius=min(radius,.43*lower)
            if radius<=1.e-9:
                raise ValueError('The closed spline has no certified positive clearance.')
    return radius
