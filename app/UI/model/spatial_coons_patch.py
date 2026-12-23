"""Exact four-sided spatial Coons patch from polynomial native solid edges.

Common polynomial knot bases preserve all four boundary curves. A projected
displacement derivative contraction certifies global one-to-one projection
of the native tensor chart, rather than relying on sampled visual shape.
"""
from collections import Counter
import math

import build123d as cad
import numpy as np
from scipy.interpolate import BSpline
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BSplineSurface,Geom_BSplineCurve,Geom_BezierCurve
from OCP.Standard import Standard_Failure
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TopoDS import TopoDS

from UI.model.curve_spans import native_curve
from UI.model.form_shared_box import _knot_arrays

COONS_SPATIAL_BOUNDARY='coons_spatial_boundary'
COONS_PATCH_ARCHIVE=355
HIGH_ORDER_COONS_BOUNDARY = 'higher_polynomial_spatial_boundary'
HIGH_ORDER_COONS_ARCHIVE = 479
_HIGH_ORDER_LIMIT = 6
_MAX_POLES=20
_MAX_HIGH_ORDER_POLES = 36
_TOL=1.e-7


def _greville_stations(knots, degree):
    return np.array([sum(knots[i + 1:i + degree + 1]) / degree
                     for i in range(len(knots) - degree - 1)])


def _spline_degrees(edges):
    return tuple(edge.geom_adaptor().Degree()
                 if edge.geom_type in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE) else 1
                 for edge in edges)


def higher_polynomial_boundary(edges):
    return any(degree > 3 for degree in _spline_degrees(edges))


def _elevate(points,degree):
    points=np.asarray(points,dtype=float)
    while len(points)<degree+1:
        n=len(points)
        middle=[(i/n)*points[i-1]+(1-i/n)*points[i] for i in range(1,n)]
        points=np.concatenate((points[:1],middle,points[-1:]),axis=0)
    return points


def _native_polynomial(edge, degree, limit):
    if edge.geom_type==cad.GeomType.LINE:
        endpoints=np.array([tuple(edge.position_at(t)) for t in (0.,1.)])
        return (0.,)*(degree+1)+(1.,)*(degree+1),_elevate(endpoints,degree)
    if edge.geom_type not in (cad.GeomType.BEZIER,cad.GeomType.BSPLINE):
        raise ValueError('Spatial Coons Patch requires straight or nonrational polynomial spline edges.')
    try:
        native,first,last=native_curve(edge)
        curve=native.Copy()
        if (not isinstance(curve,(Geom_BezierCurve,Geom_BSplineCurve)) or curve.IsRational()
                or curve.IsPeriodic() or not 1<=curve.Degree()<=degree or not last>first):
            raise ValueError('Spatial Coons Patch requires bounded, nonperiodic, nonrational polynomial curves.')
        if isinstance(curve,Geom_BezierCurve):
            if first!=0. or last!=1.:
                curve.Segment(first,last)
            knots=(0.,)*(degree+1)+(1.,)*(degree+1)
            points=_elevate([curve.Pole(i).Coord() for i in range(1,curve.NbPoles()+1)],degree)
        else:
            curve.Segment(first,last)
            curve.IncreaseDegree(degree)
            if curve.NbPoles()>limit:
                raise ValueError('Spatial Coons Patch has too many spline poles.')
            lo,hi=curve.FirstParameter(),curve.LastParameter()
            knots=tuple((curve.Knot(i)-lo)/(hi-lo) for i in range(1,curve.NbKnots()+1)
                        for _ in range(curve.Multiplicity(i)))
            points=np.asarray([curve.Pole(i).Coord() for i in range(1,curve.NbPoles()+1)])
            if knots[:degree+1]!=(0.,)*(degree+1) or knots[-degree-1:]!=(1.,)*(degree+1):
                raise ValueError('Spatial Coons Patch requires clamped polynomial spline edges.')
    except Standard_Failure as error:
        raise ValueError('Could not extract the selected native polynomial boundary.') from error
    start=np.array(tuple(edge.position_at(0.)))
    end=np.array(tuple(edge.position_at(1.)))
    if np.linalg.norm(points[-1]-start)<np.linalg.norm(points[0]-start):
        points=points[::-1]
        knots=tuple(1.-t for t in reversed(knots))
    if max(np.linalg.norm(points[0]-start),np.linalg.norm(points[-1]-end))>_TOL:
        raise ValueError('The selected polynomial boundary endpoints are inconsistent.')
    return knots,points


def _common_basis(first,second,degree,limit):
    counts=Counter(first[0])|Counter(second[0])
    stations=sorted(counts)
    if any(b-a<1.e-5 for a,b in zip(stations,stations[1:])):
        raise ValueError('Opposite Spatial Patch spline knot stations are too close to combine.')
    knots=tuple(value for value in stations for _ in range(counts[value]))
    if len(knots)-degree-1>limit:
        raise ValueError('The Spatial Patch common knot basis would contain too many poles.')
    curves=[]
    for old,poles in (first,second):
        spline=BSpline(old,poles,degree,extrapolate=False)
        refined=spline
        for station,count in (counts-Counter(old)).items():
            refined=refined.insert_knot(station,m=count)
        if tuple(refined.t)!=knots:
            raise ValueError('Could not obtain an exact common Spatial Patch knot basis.')
        if np.max(np.linalg.norm(spline(np.linspace(0.,1.,33))-refined(np.linspace(0.,1.,33)),axis=1))>_TOL*.1:
            raise ValueError('Refining the Spatial Patch knot basis changed the original curve.')
        curves.append(refined.c)
    return knots,*curves


def _coons_net(bottom,right,top,left,du,dv,limit):
    ku,bottom,top=_common_basis(bottom,top,du,limit)
    kv,left,right=_common_basis(left,right,dv,limit)
    a,b=bottom[0],bottom[-1]
    d,c=top[0],top[-1]
    if max(np.linalg.norm(x-y) for x,y in ((a,left[0]),(d,left[-1]),(b,right[0]),(c,right[-1])))>_TOL:
        raise ValueError('Spatial Patch boundary curves do not share coincident corners.')
    x=_greville_stations(ku,du)
    y=_greville_stations(kv,dv)
    u=x[None,:,None]
    v=y[:,None,None]
    bilinear=(1-u)*(1-v)*a+u*(1-v)*b+(1-u)*v*d+u*v*c
    poles=(1-v)*bottom[None,:,:]+v*top[None,:,:]+(1-u)*left[:,None,:]+u*right[:,None,:]-bilinear
    # Certify all projected derivative controls relative to the affine
    # corner frame. This bounds the infinity norm of the displacement
    # Jacobian everywhere, including knot intervals. If less than one,
    # projection is injective and its orientation cannot reverse.
    frame=np.column_stack((b-a,d-a))
    singular=np.linalg.svd(frame,compute_uv=False)
    if singular[-1]<.01 or singular[0]>10000. or singular[0]/singular[-1]>100.:
        raise ValueError('The Spatial Patch corner frame is degenerate or too elongated.')
    local=(poles-a)@np.linalg.pinv(frame).T
    X,Y=np.meshgrid(x,y)
    offsets=local-np.stack((X,Y),axis=-1)
    bounds=np.zeros(2)
    for axis,knots,degree in ((1,ku,du),(0,kv,dv)):
        n=offsets.shape[axis]
        gaps=np.array([knots[i+degree+1]-knots[i+1] for i in range(n-1)])
        shape=[1,1,1];shape[axis]=-1
        bounds+=np.max(np.abs(np.diff(offsets,axis=axis)*degree/gaps.reshape(shape)),axis=(0,1))
    if not np.all(np.isfinite(bounds)) or np.any(bounds>.8):
        raise ValueError('The Spatial Patch boundary does not certify a fold-free projection.')
    if np.max(np.linalg.norm(poles-a,axis=2))>4.*singular[0]:
        raise ValueError('The Spatial Patch exceeds its bounded spatial range.')
    normal=cad.Vector(tuple(np.cross(b-a,d-a))).normalized()
    return ku,kv,poles,normal


def coons_spatial_patch(edges,*,body_location=None,higher_order=False):
    from UI.model.surface_body import (SurfaceBody,BOUNDARY_PATCH_KIND,_ordered_patch_boundary,
                                       _patch_display_normal)

    if len(edges)!=4:
        raise ValueError('Spatial Coons Patch needs exactly four connected polynomial solid edges.')
    ordered=_ordered_patch_boundary(edges,polynomial=True)
    # Opposite curves must run in like tensor directions.
    oriented = ordered[0],ordered[1],ordered[2].reversed(),ordered[3].reversed()
    degrees = _spline_degrees(oriented)
    if higher_order:
        if not 4 <= max(degrees) <= _HIGH_ORDER_LIMIT:
            raise ValueError('Higher-order Spatial Patch needs at least one polynomial edge of degree four to six.')
    elif max(degrees) > 3:
        raise ValueError('Spatial Coons Patch requires spline edges of degree at most three in this mode.')
    du,dv = max(3,degrees[0],degrees[2]),max(3,degrees[1],degrees[3])
    limit = _MAX_HIGH_ORDER_POLES if higher_order else _MAX_POLES
    charts=tuple(_native_polynomial(edge,degree,limit) for edge,degree in
                 zip(oriented,(du,dv,du,dv),strict=True))
    ku,kv,points,normal=_coons_net(*charts,du,dv,limit)
    nv,nu=points.shape[:2]
    poles=TColgp_Array2OfPnt(1,nu,1,nv)
    for j in range(nv):
        for i in range(nu):
            poles.SetValue(i+1,j+1,cad.Vector(tuple(points[j,i])).to_pnt())
    uk,um=_knot_arrays(ku)
    vk,vm=_knot_arrays(kv)
    support=Geom_BSplineSurface(poles,uk,vk,um,vm,du,dv,False,False)
    maker=BRepBuilderAPI_MakeFace(support,0.,1.,0.,1.,_TOL)
    if not maker.IsDone():
        raise ValueError('Could not construct the exact native Spatial Coons Patch.')
    face=cad.Face(maker.Face())
    if not face.is_valid or face.inner_wires() or not face.outer_wire().is_closed or len(face.edges())!=4:
        raise ValueError('Could not construct the exact native Spatial Coons Patch.')
    # Check every source boundary on common normalized parameter stations,
    # including internal knot stations and intervals between them.
    for index,((knots,control),degree) in enumerate(zip(charts,(du,dv,du,dv),strict=True)):
        curve=BSpline(knots,control,degree)
        breaks=sorted(set(knots))
        samples=(*breaks,*(.5*(a+b) for a,b in zip(breaks,breaks[1:])))
        for t in samples:
            uv=((t,0.),(1.,t),(t,1.),(0.,t))[index]
            if np.linalg.norm(curve(t)-np.asarray(support.Value(*uv).Coord()))>_TOL:
                raise ValueError('The native Spatial Coons Patch changed a selected boundary.')
    result_edges=tuple(face.edges())
    matches=[{i for i,target in enumerate(result_edges)
              if math.isclose(target.length,source.length,rel_tol=1.e-8,abs_tol=_TOL)
              and all(cad.Vertex(*source.position_at(t)).distance_to(target)<=_TOL
                      for t in (0.,.11,.29,.5,.75,.9,1.))} for source in ordered]
    if any(len(group)!=1 for group in matches) or len(set.union(*matches))!=4:
        raise ValueError('The native Spatial Coons Patch changed a selected boundary.')
    if face.normal_at(.5,.5).dot(_patch_display_normal(normal,body_location))<0.:
        face=cad.Face(TopoDS.Face_s(face.wrapped.Reversed()))
    return SurfaceBody(face,BOUNDARY_PATCH_KIND)
