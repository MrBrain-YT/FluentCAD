"""Compose an affine spline chart with a bounded polynomial source curve."""
import math

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.Geom import Geom_BezierSurface
from OCP.GeomConvert import GeomConvert_BSplineSurfaceToBezierSurface,GeomConvert_CompCurveToBSplineCurve

from UI.model.curve_spans import native_curve
from UI.model.parallel_sweep_native import BezierSpan,_convert_edge

_TOL=2.e-7


def _product(a,b):
    """Multiply scalar or scalar-vector Bernstein polynomials."""
    m,n=len(a)-1,len(b)-1
    return tuple(sum((a[i]*b[k-i]*(math.comb(m,i)*math.comb(n,k-i)/math.comb(m+n,k))
                      for i in range(max(0,k-n),min(m,k)+1)),start=a[0]*b[0]*0.)
                 for k in range(m+n+1))


def _powers(coefficients,degree):
    values=[(1.,)]
    for _ in range(degree):
        values.append(_product(values[-1],coefficients))
    return values


def _basis(coefficients,degree):
    a=_powers(coefficients,degree)
    b=_powers(tuple(1.-c for c in coefficients),degree)
    return tuple(tuple(value*math.comb(degree,i) for value in _product(a[i],b[degree-i]))
                 for i in range(degree+1))


def _compose(patch,uv,source,ray,transverse):
    m,n=patch.UDegree(),patch.VDegree()
    source_degree=len(source)-1
    degree=source_degree*(m+n)
    if degree>12:
        raise ValueError('The projected polynomial spline exceeds the exact degree budget of 12.')
    u_basis=_basis(tuple(p[0] for p in uv),m)
    v_basis=_basis(tuple(p[1] for p in uv),n)
    poles=[cad.Vector() for _ in range(degree+1)]
    for i,ui in enumerate(u_basis):
        for j,vj in enumerate(v_basis):
            point=cad.Vector(patch.Pole(i+1,j+1).Coord())
            for k,coefficient in enumerate(_product(ui,vj)):
                poles[k]+=point*coefficient
    raised=_product((1.,)*(degree-source_degree+1),source)
    for result,original in zip(poles,raised,strict=True):
        delta=result-original
        if transverse(delta).length>_TOL or delta.dot(ray)<-_TOL:
            raise ValueError('The complete native spline curve is not certified first-forward along this vector.')
    return BezierSpan(tuple(poles),(1.,)*len(poles)).edge()


def _knot_intervals(surface,axis):
    knot=getattr(surface,axis+'Knot')
    values=tuple(knot(i) for i in range(1,getattr(surface,'Nb'+axis+'Knots')()+1))
    return tuple(zip(values[:-1],values[1:],strict=True))


def _choose_patch(surface,converter,uv):
    if converter is None:
        return surface,uv
    indices,intervals=[],[]
    for i,axis in enumerate(('U','V')):
        coordinates=[p[i] for p in uv]
        choices=[(j,lo,hi) for j,(lo,hi) in enumerate(_knot_intervals(surface,axis),1)
                 if lo-1.e-10<=min(coordinates) and max(coordinates)<=hi+1.e-10]
        if len(choices)!=1:
            raise ValueError('Each polynomial source span must lie within one unambiguous native knot patch.')
        j,lo,hi=choices[0]
        indices.append(j)
        intervals.append((lo,hi))
    local=tuple(tuple(max(0.,min(1.,(p[i]-lo)/(hi-lo))) for i,(lo,hi) in enumerate(intervals)) for p in uv)
    return converter.Patch(*indices),local


def project_polynomial_spans(edge,surface,trim,coordinates,ray,transverse):
    spans=_convert_edge(edge)
    if not 1<=len(spans)<=32:
        raise ValueError('Use at most 32 native polynomial spans for a directed spline projection.')
    converter=None if isinstance(surface,Geom_BezierSurface) else GeomConvert_BSplineSurfaceToBezierSurface(surface)
    if converter is not None and converter.NbUPatches()*converter.NbVPatches()>256:
        raise ValueError('The target exceeds the native spline knot patch budget.')
    limits=tuple(zip(trim[::2],trim[1::2],strict=True))
    curves=[]
    for span in spans:
        if max(span.weights)-min(span.weights)>1.e-10:
            raise ValueError('Only polynomial source spline spans are supported for directed spline projection.')
        uv=tuple(coordinates(p) for p in span.poles)
        if any(value<lo-1.e-9 or value>hi+1.e-9
               for point in uv for value,(lo,hi) in zip(point,limits,strict=True)):
            raise ValueError('The source control hull exceeds the finite native spline trim.')
        patch,local=_choose_patch(surface,converter,uv)
        projected=_compose(patch,local,span.poles,ray,transverse)
        curve,_,_=native_curve(projected)
        curves.append(curve)
    if len(curves)==1:
        result=cad.Edge(BRepBuilderAPI_MakeEdge(curves[0]).Edge())
    else:
        joined=GeomConvert_CompCurveToBSplineCurve(curves[0])
        for curve in curves[1:]:
            if not joined.Add(curve,1.e-9,True,True,curve.Degree()):
                raise ValueError('The projected polynomial spans are not one continuous native curve.')
        result=cad.Edge(BRepBuilderAPI_MakeEdge(joined.BSplineCurve()).Edge())
    if not result.is_valid or result.length<=_TOL:
        raise ValueError('The projected native spline curve is invalid.')
    for source,target in zip((edge.position_at(0.),edge.position_at(1.)),
                             (result.position_at(0.),result.position_at(1.)),strict=True):
        delta=target-source
        if transverse(delta).length>_TOL or delta.dot(ray)<-_TOL:
            raise ValueError('The native spline curve did not retain both source rays.')
    return result
