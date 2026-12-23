"""Fixed-plane Sweep with true piecewise rational rotation over station height."""
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepGProp import BRepGProp
from OCP.Geom import Geom_BezierSurface
from OCP.GProp import GProp_GProps
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array2OfReal

from UI.model.parallel_sweep_native import (
    BezierSpan, _cap, _native_area, _spans, certify_monotone_projection,
)
from UI.model.variable_ring_loft import bernstein_product, sew_periodic_solid


EXACT_PARALLEL_TWIST = 'exact_parallel_twist'
EXACT_PARALLEL_TWIST_ARCHIVE = 519
_TOL = 1.e-7


def exact_parallel_twist_used(args):
    if EXACT_PARALLEL_TWIST not in args:
        return False
    if args[EXACT_PARALLEL_TWIST] is not True:
        raise ValueError('Invalid Exact Parallel Twist mode.')
    return True


def _divide(span, t):
    weighted = tuple((p*w,w) for p,w in zip(span.poles,span.weights,strict=True))
    start,end=[weighted[0]],[weighted[-1]]
    while len(weighted)>1:
        weighted=tuple((a*(1.-t)+b*t,wa*(1.-t)+wb*t)
                       for (a,wa),(b,wb) in zip(weighted,weighted[1:]))
        start.append(weighted[0])
        end.append(weighted[-1])
    def span_from(items):
        return BezierSpan(tuple(point/weight for point,weight in items),tuple(weight for _,weight in items))
    return span_from(start),span_from(end[::-1])


def _at_height(span, axis, bound):
    first,last=0.,1.
    for _ in range(50):
        t=(first+last)*.5
        a,b=_divide(span,t)
        if a.poles[-1].dot(axis)<bound:
            first=t
        else:
            last=t
    if not 1.e-10<t<1.-1.e-10 or abs(a.poles[-1].dot(axis)-bound)>_TOL:
        raise ValueError('Could not isolate an exact twist boundary on the native Sweep path.')
    return a,b


def _bands(relative_path, axis, height, count):
    result=[]
    step=height/count
    epsilon=max(2.e-8,step*2.e-10)
    band=0
    for span in relative_path:
        start,end=span.poles[0].dot(axis),span.poles[-1].dot(axis)
        if end-start <= epsilon:
            raise ValueError('Exact Parallel Twist needs nonvanishing native station spans.')
        while band+1<count and end>(band+1)*step+epsilon:
            boundary=(band+1)*step
            if boundary <= start+epsilon:
                raise ValueError('A twist boundary is ambiguous at a native Sweep seam.')
            a,span=_at_height(span,axis,boundary)
            result.append((band,a))
            start=boundary
            band+=1
        result.append((band,span))
        if band+1<count and abs(end-(band+1)*step)<=epsilon:
            band+=1
    if band != count-1 or not result or len(result)>128:
        raise ValueError('Exact Parallel Twist exceeds the certified station span budget.')
    return result


def _rotation_curve(travel, axis, h0, h1, a0, a1):
    w=travel.weights
    # q = tan((a1-a0)/4) * (2*(h-h0)/(h1-h0)-1).
    # If h=H/W, the rotation denominator is W²+Q². Products
    # with the native path are taken in the Bernstein basis.
    factor=math.tan((a1-a0)/4.)
    q=tuple(wi*factor*(2.*(point.dot(axis)-h0)/(h1-h0)-1.) for point,wi in zip(travel.poles,w,strict=True))
    if any(abs(qi)>=.85*wi for qi,wi in zip(q,w,strict=True)):
        raise ValueError('Could not certify positive Exact Parallel Twist weights inside a band.')
    ww,qq,wq=bernstein_product(w,w),bernstein_product(q,q),bernstein_product(w,q)
    base=(a0+a1)*.5
    c,s=math.cos(base),math.sin(base)
    denominator=tuple(x+y for x,y in zip(ww,qq,strict=True))
    cosine=tuple(c*(x-y)-2.*s*z for x,y,z in zip(ww,qq,wq,strict=True))
    sine=tuple(s*(x-y)+2.*c*z for x,y,z in zip(ww,qq,wq,strict=True))
    product=lambda controls:bernstein_product(w,controls)
    weights=product(denominator)
    # P translates by H_path/W; multiply by the rotation denominator.
    components=tuple(bernstein_product(tuple(tuple(point)[i]*wi for point,wi in zip(travel.poles,w,strict=True)),denominator)
                     for i in range(3))
    return weights,product(cosine),product(sine),tuple(cad.Vector(*row) for row in zip(*components,strict=True))


def _side(section, rotation, axis):
    w,c,s,translation=rotation
    rows,cols=len(section.poles),len(w)
    poles=TColgp_Array2OfPnt(1,rows,1,cols)
    weights=TColStd_Array2OfReal(1,rows,1,cols)
    for i,(p,u) in enumerate(zip(section.poles,section.weights,strict=True),1):
        turn=axis.cross(p)
        for j,(d,a,b,t) in enumerate(zip(w,c,s,translation,strict=True),1):
            poles.SetValue(i,j,((p*a+turn*b+t)/d).to_pnt())
            weights.SetValue(i,j,u*d)
    maker=BRepBuilderAPI_MakeFace(Geom_BezierSurface(poles,weights),0.,1.,0.,1.,_TOL)
    if not maker.IsDone() or not cad.Face(maker.Face()).is_valid:
        raise ValueError('Could not construct an exact native Parallel Twist patch.')
    return maker.Face()


def exact_parallel_twist(profile, segments, twist):
    """Preserve trimmed section area and holes under a true height-based twist."""
    if (not isinstance(profile,cad.Face) or profile.geom_type!=cad.GeomType.PLANE or not profile.is_valid
            or not segments or any(not isinstance(edge,cad.Edge) or edge.is_closed for edge in segments)
            or not math.isfinite(twist) or not 1.e-7<abs(twist)<=720.):
        raise ValueError('Exact Parallel Twist needs a planar profile, open path and a nonzero twist up to 720°.')
    path=_spans(segments)
    start,end=path[0].poles[0],path[-1].poles[-1]
    normal=profile.normal_at().normalized()
    signed_height=(end-start).dot(normal)
    if abs((start-profile.center()).dot(normal))>_TOL or abs(signed_height)<=_TOL:
        raise ValueError('Exact Parallel Twist must start on the profile plane and advance away from it.')
    axis=normal if signed_height>0 else -normal
    height=abs(signed_height)
    certify_monotone_projection(path,start,axis)
    boundaries=[]
    for wire in (profile.outer_wire(),*profile.inner_wires()):
        spans=_spans(wire.order_edges())
        if ((spans[-1].poles[-1]-spans[0].poles[0]).length>_TOL or
                any(abs((p-start).dot(axis))>_TOL for span in spans for p in span.poles)):
            raise ValueError('Exact Parallel Twist needs closed coplanar profile boundaries.')
        boundaries.append(tuple(span.shifted(-start) for span in spans))
    theta=math.radians(twist)
    count=max(1,math.ceil(abs(twist)/60.))
    stations=_bands(tuple(span.shifted(-start) for span in path),axis,height,count)
    if len(stations)*sum(map(len,boundaries))>640 or any(len(span.poles)>9 for _,span in stations):
        raise ValueError('Exact Parallel Twist exceeds the native patch or path-degree budget.')
    rotations=tuple(_rotation_curve(span,axis,height*i/count,height*(i+1)/count,theta*i/count,theta*(i+1)/count)
                    for i,span in stations)
    begin=_cap(boundaries,cad.Vector(0,0,0))
    def turn(p):
        return p*math.cos(theta)+axis.cross(p)*math.sin(theta)
    end_wires=tuple(tuple(BezierSpan(tuple(turn(p) for p in span.poles),span.weights) for span in wire)
                    for wire in boundaries)
    final=_cap(end_wires,end-start)
    area=_native_area(profile)
    if area<=1.e-9 or any(abs(_native_area(cap)-area)>2.e-6*max(1.,area) for cap in (begin,final)):
        raise ValueError('Exact Parallel Twist did not preserve the source cap area.')
    sides=[_side(span,rotation,axis) for wire in boundaries for span in wire for rotation in rotations]
    solid=sew_periodic_solid([*sides,begin.wrapped,final.wrapped],_TOL)
    if (any(BRep_Tool.Tolerance_s(edge.wrapped)>5.e-6 for edge in solid.edges())
            or any(BRep_Tool.Tolerance_s(vertex.wrapped)>5.e-6 for vertex in solid.vertices())):
        raise ValueError('The Exact Parallel Twist seam exceeds the native geometry tolerance.')
    output=solid.translate(start)
    props=GProp_GProps()
    BRepGProp.VolumeProperties_s(output.wrapped,props,1.e-10)
    volume=props.Mass()
    if not output.is_valid or len(output.solids())!=1 or not math.isclose(volume,area*height,rel_tol=2.e-6,abs_tol=1.e-7):
        raise ValueError('Exact Parallel Twist did not preserve the source area and sweep volume.')
    return output
