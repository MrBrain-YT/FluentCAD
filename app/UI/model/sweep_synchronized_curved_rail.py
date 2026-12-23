"""Exact fixed-plane Sweep driven by two independent synchronous native curves."""
from collections import deque
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepGProp import BRepGProp
from OCP.Geom import Geom_BezierSurface
from OCP.GProp import GProp_GProps
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array2OfReal
from scipy.integrate import quad

from UI.model.parallel_sweep_native import BezierSpan, _cap, _native_area, _spans, certify_monotone_projection
from UI.model.sweep_exact_parallel_twist import _at_height
from UI.model.sweep_curved_rail import _casteljau, _homogeneous, _split_controls
from UI.model.variable_ring_loft import bernstein_product, sew_periodic_solid


SYNCHRONIZED_CURVED_RAIL = 'sweep_synchronized_curved_rail'
SYNCHRONIZED_CURVED_RAIL_ARCHIVE = 516
_TOL = 1.e-7


def synchronized_rail_mode(args):
    if SYNCHRONIZED_CURVED_RAIL not in args:
        return None
    mode=args[SYNCHRONIZED_CURVED_RAIL]
    if mode not in ('scale','stretch','rotate'):
        raise ValueError('Choose a valid Exact Synchronized Rail transformation.')
    return mode


@dataclass(frozen=True)
class _Band:
    spine: BezierSpan
    guide: BezierSpan
    common: tuple
    origin: tuple
    gap: tuple


def _coordinate(span,index):
    return tuple(tuple(point)[index]*weight for point,weight in zip(span.poles,span.weights,strict=True))


def _common_band(spine,guide,axis):
    wa,wb=spine.weights,guide.weights
    common=bernstein_product(wa,wb)
    ha=tuple(point.dot(axis)*w for point,w in zip(spine.poles,wa,strict=True))
    hb=tuple(point.dot(axis)*w for point,w in zip(guide.poles,wb,strict=True))
    first,second=bernstein_product(ha,wb),bernstein_product(hb,wa)
    # Identical endpoint planes and sampled intermediates are insufficient.
    # Bound the cross-multiplied station identity on the complete native span.
    if max(abs(x-y) for x,y in zip(first,second,strict=True))>_TOL*min(common):
        raise ValueError('The spine and guide must share the same exact rational station parameter.')
    a=tuple(bernstein_product(_coordinate(spine,i),wb) for i in range(3))
    b=tuple(bernstein_product(_coordinate(guide,i),wa) for i in range(3))
    origin=tuple(cad.Vector(*row)/w for row,w in zip(zip(*a,strict=True),common,strict=True))
    gap=tuple((cad.Vector(*y)-cad.Vector(*x))/w for x,y,w in zip(
        zip(*a,strict=True),zip(*b,strict=True),common,strict=True))
    return _Band(spine,guide,common,origin,gap)


def _pair(path, rail, axis):
    """Align the exact curve spans by splitting only at shared physical stations."""
    a,b=deque(path),deque(rail)
    result=[]
    while a and b:
        x,y=a.popleft(),b.popleft()
        if abs((x.poles[0]-y.poles[0]).dot(axis))>_TOL:
            raise ValueError('The spine and guide must have the same starting station.')
        hx,hy=x.poles[-1].dot(axis),y.poles[-1].dot(axis)
        if hx > hy+_TOL:
            x,tail=_at_height(x,axis,hy)
            a.appendleft(tail)
        elif hy > hx+_TOL:
            y,tail=_at_height(y,axis,hx)
            b.appendleft(tail)
        result.append(_common_band(x,y,axis))
        if len(result)>128:
            raise ValueError('The synchronized Sweep exceeds the paired span budget.')
    if a or b or not result:
        raise ValueError('The spine and guide must meet both identical end station planes.')
    return tuple(result)


def _certify_gap(band, radial, lateral, initial, rotate):
    projected=[(g.dot(radial)/initial,g.dot(lateral)/initial,w)
               for g,w in zip(band.gap,band.common,strict=True)]
    if not rotate:
        if not all(abs(y)<=_TOL and .001<=x<=1000. for x,y,_ in projected):
            raise ValueError('Scale and Stretch need one positive, non-rotating guide-gap direction.')
        return
    import numpy as np
    stack=[(np.array([(x*w,y*w,w) for x,y,w in projected]),0)]
    visited=0
    while stack:
        controls,depth=stack.pop()
        visited+=1
        points=controls[:,:2]/controls[:,2:3]
        mid=_casteljau(controls,.5)
        locked=mid[:2]/mid[2]
        norm=float(np.linalg.norm(locked))
        if not math.isfinite(norm) or not .001<=norm<=1000.:
            raise ValueError('The rotating guide gap must remain bounded and stay away from the spine.')
        if max(np.linalg.norm(points,axis=1))<=1000. and min(points@(locked/norm))>=.001:
            continue
        if depth>=12 or visited>=4096:
            raise ValueError('The complete rotating guide gap could not be certified away from the spine.')
        l,r=_split_controls(controls,.5)
        stack.extend(((l,depth+1),(r,depth+1)))


def _partial(bands, height, axis):
    if height is None:
        return bands
    result=[]
    for band in bands:
        start,end=band.spine.poles[0].dot(axis),band.spine.poles[-1].dot(axis)
        if height>=end-_TOL:
            result.append(band)
            if height<=end+_TOL:
                break
        elif height>start+_TOL:
            spine,_=_at_height(band.spine,axis,height)
            rail,_=_at_height(band.guide,axis,height)
            result.append(_common_band(spine,rail,axis))
            break
        else:
            break
    if not result or abs(result[-1].spine.poles[-1].dot(axis)-height)>_TOL:
        raise ValueError('Could not retain the exact synchronized Sweep path prefix.')
    return tuple(result)


def _move(point, gap, axis, radial, lateral, distance, mode):
    a=gap.dot(radial)/distance
    if mode=='scale':
        return point*a
    if mode=='stretch':
        return point+radial*(point.dot(radial)*(a-1.))
    return point*a+axis.cross(point)*(gap.dot(lateral)/distance)


def _side(section, band, law):
    rows,cols=len(section.poles),len(band.common)
    poles=TColgp_Array2OfPnt(1,rows,1,cols)
    weights=TColStd_Array2OfReal(1,rows,1,cols)
    for i,(p,w) in enumerate(zip(section.poles,section.weights,strict=True),1):
        for j,(center,gap,denom) in enumerate(zip(band.origin,band.gap,band.common,strict=True),1):
            poles.SetValue(i,j,(center+_move(p,gap,*law)).to_pnt())
            weights.SetValue(i,j,w*denom)
    maker=BRepBuilderAPI_MakeFace(Geom_BezierSurface(poles,weights),0.,1.,0.,1.,_TOL)
    if not maker.IsDone() or not cad.Face(maker.Face()).is_valid:
        raise ValueError('Could not build an exact synchronized Sweep side patch.')
    return maker.Face()


def _volume(bands, law, area):
    axis,radial,lateral,distance,mode=law
    total=0.
    for band in bands:
        native=_homogeneous(band.spine)
        guide=_homogeneous(band.guide)
        velocity=(len(native)-1)*(native[1:]-native[:-1])
        def integrand(t):
            row=_casteljau(native,t)
            rail=_casteljau(guide,t)
            derivative=_casteljau(velocity,t)
            point=row[:3]/row[-1]
            speed=cad.Vector(*((derivative[:3]-point*derivative[-1])/row[-1])).dot(axis)
            gap=cad.Vector(*(rail[:3]/rail[-1]-point))
            a,b=gap.dot(radial)/distance,gap.dot(lateral)/distance
            determinant=a if mode=='stretch' else a*a if mode=='scale' else a*a+b*b
            return determinant*speed
        value,error=quad(integrand,0.,1.,epsabs=1.e-9,epsrel=2.e-10)
        if not math.isfinite(value) or value<=0. or error>1.e-7*max(1.,value):
            raise ValueError('Could not integrate the independent synchronized section volume.')
        total+=value
    return total*area


def exact_synchronized_rail(profile,path,guide,mode,fraction=1.):
    if (not isinstance(profile,cad.Face) or profile.geom_type!=cad.GeomType.PLANE or not profile.is_valid
            or not path or not guide or any(not isinstance(edge,cad.Edge) or edge.is_closed for edge in (*path,*guide))
            or mode not in ('scale','stretch','rotate') or not math.isfinite(fraction) or not 0.<fraction<=1.):
        raise ValueError('Use one planar profile, two open native curves, and a valid synchronized Sweep mode.')
    from UI.model.sketch_sweep import finite_path_prefix

    source=_spans(path)
    rail=_spans(guide)
    start,end=source[0].poles[0],source[-1].poles[-1]
    normal=profile.normal_at().normalized()
    height=(end-start).dot(normal)
    if abs((start-profile.center()).dot(normal))>_TOL or abs(height)<=_TOL:
        raise ValueError('The synchronized spine must start on the profile plane and advance away from it.')
    axis=normal if height>0 else -normal
    if abs((rail[-1].poles[-1]-start).dot(axis))<=_TOL:
        rail=tuple(span.reversed() for span in reversed(rail))
    initial=rail[0].poles[0]-start
    distance=initial.length
    if distance<=_TOL or abs(initial.dot(axis))>_TOL:
        raise ValueError('The guide must start on the profile plane away from the spine.')
    radial=initial.normalized()
    lateral=axis.cross(radial).normalized()
    law=axis,radial,lateral,distance,mode
    certify_monotone_projection(source,start,axis)
    certify_monotone_projection(rail,start,axis)
    bands=_pair(tuple(span.shifted(-start) for span in source),tuple(span.shifted(-start) for span in rail),axis)
    for band in bands:
        _certify_gap(band,radial,lateral,distance,mode=='rotate')
    if fraction<1.:
        prefix=finite_path_prefix(path,fraction)
        terminal=(prefix[-1].position_at(1.)-start).dot(axis)
        bands=_partial(bands,terminal,axis)
    loops=[]
    for wire in (profile.outer_wire(),*profile.inner_wires()):
        current=_spans(wire.order_edges())
        if ((current[0].poles[0]-current[-1].poles[-1]).length>_TOL
                or any(abs((p-start).dot(axis))>_TOL for span in current for p in span.poles)):
            raise ValueError('The synchronized Sweep profile wires must be planar and closed.')
        loops.append(tuple(span.shifted(-start) for span in current))
    if sum(map(len,loops))*len(bands)>640 or any(len(band.common)>23 for band in bands):
        raise ValueError('The synchronized Sweep exceeds the native patch budget.')
    final=bands[-1]
    end_wires=tuple(tuple(BezierSpan(tuple(_move(p,final.gap[-1],*law) for p in span.poles),span.weights)
                          for span in loop) for loop in loops)
    caps=_cap(loops,cad.Vector(0,0,0)),_cap(end_wires,final.origin[-1])
    sides=[_side(section,band,law) for loop in loops for section in loop for band in bands]
    body=sew_periodic_solid([*sides,*(cap.wrapped for cap in caps)],_TOL)
    if (any(BRep_Tool.Tolerance_s(edge.wrapped)>5.e-6 for edge in body.edges())
            or any(BRep_Tool.Tolerance_s(vertex.wrapped)>5.e-6 for vertex in body.vertices())):
        raise ValueError('The synchronized Sweep seam exceeds the native geometry tolerance.')
    output=body.translate(start)
    props=GProp_GProps()
    BRepGProp.VolumeProperties_s(output.wrapped,props,1.e-10)
    expected=_volume(bands,law,_native_area(profile))
    if not output.is_valid or len(output.solids())!=1 or not math.isclose(props.Mass(),expected,rel_tol=2.e-6,abs_tol=1.e-7):
        raise ValueError('The synchronized Sweep did not preserve the certified section volume.')
    return output
