"""Exact polynomial continuation beyond a Bézier patch's previous native bounds."""

import math

import build123d as cad
import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BezierSurface,Geom_BSplineSurface
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Pnt,gp_Vec

from UI.model.polygonal_spline_range import (
    _native_polygonal_range,_positive_distance,_resolve_side,_side_motion,
)
from UI.model.polynomial_surface_chart import finite_polynomial_chart
from UI.model.polynomial_surface_restriction import build_polynomial_polygon,validated_convex_polygon
from UI.model.split_face_review import native_face_area

BEZIER_POLYGON_CONTINUE_KIND = 'continue_polynomial_polygon_spline'
BEZIER_POLYGON_CONTINUE_ARCHIVE = 494
BSPLINE_POLYGON_CONTINUE_ARCHIVE = 495
BSPLINE_POLYGON_CONTINUE = 'native_bspline_continuation'

_MAX_EXPANSION=.2
_TOL=1.e-7


def _blossom_map(degree,first,last):
    # A Bézier control of the affine segment is the source blossom at a
    # multiset of repeated endpoint arguments. De Casteljau uses affine,
    # rather than convex, combinations beyond [0,1] and stays exact.
    identity=np.eye(degree+1)
    output=[]
    for index in range(degree+1):
        row=identity
        for t in (first,)*(degree-index)+(last,)*index:
            row=(1.-t)*row[:-1]+t*row[1:]
        output.append(row[0])
    return np.asarray(output)


def extended_bezier_chart(chart,bounds):
    if not isinstance(chart.support,Geom_BezierSurface):
        raise ValueError('Beyond-domain continuation needs a nonrational Bézier face.')
    u0,u1,v0,v1=bounds
    if (not all(math.isfinite(q) for q in bounds) or u0>0. or u1<1. or v0>0. or v1<1.
            or min(u0,v0)<-_MAX_EXPANSION or max(u1,v1)>1.+_MAX_EXPANSION):
        raise ValueError('Bézier continuation is limited to 20% of the original support span.')
    if bounds==(0.,1.,0.,1.):
        raise ValueError('The selected side is still within the original finite Bézier support.')
    du,dv=chart.degrees
    u_map=_blossom_map(du,u0,u1)
    v_map=_blossom_map(dv,v0,v1)
    control=np.einsum('ai,bj,ijc->abc',u_map,v_map,chart.poles)
    if not np.all(np.isfinite(control)):
        raise ValueError('Could not continue the exact original Bézier polynomial.')
    native=TColgp_Array2OfPnt(1,du+1,1,dv+1)
    for i in range(du+1):
        for j in range(dv+1):
            native.SetValue(i+1,j+1,gp_Pnt(*control[i,j]))
    support=Geom_BezierSurface(native)
    maker=BRepBuilderAPI_MakeFace(support,0.,1.,0.,1.,_TOL)
    if not maker.IsDone():
        raise ValueError('Could not continue the exact original Bézier polynomial.')
    new=finite_polynomial_chart(cad.Face(maker.Face()))
    # Independent values AND derivatives on both the original and added area.
    # The new whole-chart projection certificate also covers the extrapolation.
    for a in np.linspace(0.,1.,du+3):
        for b in np.linspace(0.,1.,dv+3):
            u,v=u0+(u1-u0)*float(a),v0+(v1-v0)*float(b)
            old_p,old_u,old_v,p,duv,dvv=gp_Pnt(),gp_Vec(),gp_Vec(),gp_Pnt(),gp_Vec(),gp_Vec()
            chart.support.D1(u,v,old_p,old_u,old_v)
            new.support.D1(float(a),float(b),p,duv,dvv)
            if (old_p.Distance(p)>_TOL
                    or (old_u.Multiplied(u1-u0)-duv).Magnitude()>_TOL
                    or (old_v.Multiplied(v1-v0)-dvv).Magnitude()>_TOL):
                raise ValueError('Could not continue the exact original Bézier polynomial.')
    return new


def _reach(point,velocity,low,high):
    bounds=[]
    for a,d in zip(point,velocity,strict=True):
        if d>_TOL:
            bounds.append((high-a)/d)
        elif d<-_TOL:
            bounds.append((low-a)/d)
    return max(0.,min(bounds,default=0.))


def _polynomial_required(chart,bspline):
    if not isinstance(chart.support,Geom_BSplineSurface if bspline else Geom_BezierSurface):
        raise ValueError('Beyond-domain continuation needs a finite nonrational B-spline face.' if bspline else
                         'Beyond-domain continuation needs a nonrational Bézier face.')


def bezier_continuation_sides(source,*,bspline=False):
    chart,polygon,_=_native_polygonal_range(source)
    _polynomial_required(chart,bspline)
    options=[]
    for index,(a,b) in enumerate(zip(polygon,polygon[1:]+polygon[:1],strict=True)):
        before,after,da,db,_=_side_motion(polygon,index,chart)
        finite=min(_reach(before,da,0.,1.),_reach(after,db,0.,1.))
        extended=min(_reach(before,da,-_MAX_EXPANSION,1.+_MAX_EXPANSION),
                     _reach(after,db,-_MAX_EXPANSION,1.+_MAX_EXPANSION))
        if extended-finite>_TOL:
            uv=chart.native_uv(*((np.asarray(a)+b)*.5))
            options.append(({'start':list(a),'end':list(b)},float(finite),float(extended),chart.support.Value(*uv).Coord()))
    return tuple(options)


def continue_bezier_polygon(source,reference,distance,*,bspline=False):
    from UI.model.surface_body import SurfaceBody
    if not _positive_distance(distance):
        raise ValueError('Choose a finite positive distance for the spline trim edit.')
    chart,polygon,_=_native_polygonal_range(source)
    _polynomial_required(chart,bspline)
    index=_resolve_side(reference,polygon)
    before,after,da,db,_=_side_motion(polygon,index,chart)
    next_before,next_after=before+distance*da,after+distance*db
    changed=list(polygon)
    changed[index],changed[(index+1)%len(changed)]=tuple(next_before),tuple(next_after)
    coordinates=np.asarray(changed)
    minimum = np.minimum(np.min(coordinates,axis=0),0.)
    maximum = np.maximum(np.max(coordinates,axis=0),1.)
    bounds=tuple(float(value) for value in (minimum[0],maximum[0],minimum[1],maximum[1]))
    if max(abs(bounds[0]),abs(bounds[1]-1.),abs(bounds[2]),abs(bounds[3]-1.))<=1.e-8:
        raise ValueError('The selected side is still within the original finite B-spline support.' if bspline else
                         'The selected side is still within the original finite Bézier support.')
    if bspline:
        from UI.model.bspline_polynomial_continuation import extended_bspline_chart
        new=extended_bspline_chart(chart,bounds)
    else:
        new=extended_bezier_chart(chart,bounds)
    def normalise(points):
        return tuple(tuple(float(v) for v in np.clip((np.asarray(p)-minimum)/(maximum-minimum),0.,1.)) for p in points)
    region=validated_convex_polygon(normalise(changed))
    extended=build_polynomial_polygon(new,region)
    strip=build_polynomial_polygon(new,normalise((before,after,next_after,next_before)))
    change=native_face_area(extended)-native_face_area(source.face)
    if change<=1.e-8 or not math.isclose(change,native_face_area(strip),rel_tol=8.e-8,abs_tol=1.e-7):
        raise ValueError('Spline continuation did not keep the complete unchanged source region.')
    orientation=source.face.wrapped.Orientation()
    extended=cad.Face(TopoDS.Face_s(extended.wrapped.Oriented(orientation)))
    strip=cad.Face(TopoDS.Face_s(strip.wrapped.Oriented(orientation)))
    return SurfaceBody(extended,BEZIER_POLYGON_CONTINUE_KIND),strip


def rebuild_bezier_polygon_continuation(source,args,evaluate):
    from UI.model.surface_body import PolygonalSplineEditBody

    bspline=isinstance(args,dict) and args.get(BSPLINE_POLYGON_CONTINUE) is True
    allowed={'side','distance',BSPLINE_POLYGON_CONTINUE} if bspline else {'side','distance'}
    if not isinstance(args,dict) or set(args)!=allowed or type(args['distance']) not in (float,int,str):
        raise ValueError('Choose one spline trim side and a continuation distance.')
    result,strip=continue_bezier_polygon(source,args['side'],evaluate(args['distance']),bspline=bspline)
    return PolygonalSplineEditBody(result.face,BEZIER_POLYGON_CONTINUE_KIND,strip)
