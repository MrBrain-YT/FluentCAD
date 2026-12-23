"""Exact finite affine UV restrictions of polynomial Bézier and B-spline faces."""

import math

import build123d as cad
import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.Geom import Geom_BezierSurface, Geom_BSplineSurface
from OCP.GeomConvert import GeomConvert_BSplineSurfaceToBezierSurface
from OCP.Standard import Standard_Failure

from UI.model.triangular_patch import _trim_edge

_TOL = 1.e-7
_UV_TOL = 1.e-9
_MAX_EDGES = 96
_MAX_CELLS = 256


def _split_basis(control,t):
    rows = [control]
    while len(rows[-1])>1:
        last = rows[-1]
        rows.append(last[:-1]*(1.-t)+last[1:]*t)
    return np.array([row[0] for row in rows]),np.array([row[-1] for row in reversed(rows)])


def _affine_curve_basis(degree,a,b):
    """Control coefficients for the original basis evaluated along a+(b-a)*t."""
    if not (-_UV_TOL<=a<=1.+_UV_TOL and -_UV_TOL<=b<=1.+_UV_TOL):
        raise ValueError('The exact spline restriction leaves its native parameter span.')
    if a>b:
        return _affine_curve_basis(degree,b,a)[::-1]
    a,b = max(0.,min(a,1.)),max(0.,min(b,1.))
    eye = np.eye(degree+1)
    if b-a<=1.e-14:
        point = _split_basis(eye,a)[0][-1]
        return np.tile(point,(degree+1,1))
    left = _split_basis(eye,b)[0] if b<1. else eye
    return _split_basis(left,a/b)[1] if a>0. else left


def _restricted_controls(poles,start,end):
    du,dv = poles.shape[0]-1,poles.shape[1]-1
    up = _affine_curve_basis(du,start[0],end[0])
    vp = _affine_curve_basis(dv,start[1],end[1])
    pairs = np.einsum('ai,bj,ijc->abc',up,vp,poles)
    total = du+dv
    output = np.zeros((total+1,3))
    # Product of Bernstein basis functions: B_i^m B_j^n =
    # C(m,i)C(n,j)/C(m+n,i+j) B_{i+j}^{m+n}.
    for i in range(du+1):
        for j in range(dv+1):
            output[i+j] += pairs[i,j]*math.comb(du,i)*math.comb(dv,j)/math.comb(total,i+j)
    return output


def _dense_poles(surface):
    return np.array([[surface.Pole(i,j).Coord() for j in range(1,surface.NbVPoles()+1)]
                     for i in range(1,surface.NbUPoles()+1)])


class PolynomialRestriction:
    """A reusable lazy matrix of native polynomial knot cells."""
    def __init__(self,chart):
        self.chart = chart
        self.cache = {}
        surface = chart.support
        self.u_nodes,self.v_nodes = tuple(sorted(set(chart.knots[0]))),tuple(sorted(set(chart.knots[1])))
        if (len(self.u_nodes)-1)*(len(self.v_nodes)-1)>_MAX_CELLS:
            raise ValueError('The native polygon would cross an excessive spline knot grid.')
        if isinstance(surface,Geom_BezierSurface):
            self.converter = None
            self.cache[0,0] = chart.poles
        elif isinstance(surface,Geom_BSplineSurface):
            self.converter = GeomConvert_BSplineSurfaceToBezierSurface(surface)
            if (self.converter.NbUPatches(),self.converter.NbVPatches())!=(len(self.u_nodes)-1,len(self.v_nodes)-1):
                raise ValueError('The certified native spline knot grid could not be recovered.')
        else:
            raise ValueError('Choose a finite nonrational Bézier or B-spline support.')

    def _cell(self,coordinate, nodes):
        return max(0,min(len(nodes)-2,int(np.searchsorted(nodes,coordinate,side='right'))-1))

    def _poles(self,i,j):
        key = i,j
        if key not in self.cache:
            self.cache[key] = _dense_poles(self.converter.Patch(i+1,j+1))
        return self.cache[key]

    def _segment_breaks(self,a,b):
        values = [0.,1.]
        for x,y,nodes in zip(a,b,(self.u_nodes,self.v_nodes),strict=True):
            if abs(y-x)<=1.e-13:
                continue
            for knot in nodes[1:-1]:
                station = (knot-x)/(y-x)
                if _UV_TOL<station<1.-_UV_TOL:
                    values.append(float(station))
        breaks=[]
        for value in sorted(values):
            if not breaks or value-breaks[-1]>_UV_TOL:
                breaks.append(value)
        return breaks

    def edges(self,start,end):
        a,b = np.array(start,dtype=float),np.array(end,dtype=float)
        if np.linalg.norm(a-b)<=_UV_TOL:
            raise ValueError('A polygonal spline side is degenerate.')
        breaks = self._segment_breaks(a,b)
        for lo,hi in zip(breaks,breaks[1:]):
            first,last = a+(b-a)*lo,a+(b-a)*hi
            mid = .5*(first+last)
            i,j = self._cell(mid[0],self.u_nodes),self._cell(mid[1],self.v_nodes)
            origin = np.array((self.u_nodes[i],self.v_nodes[j]))
            extent = np.array((self.u_nodes[i+1],self.v_nodes[j+1]))-origin
            controls = _restricted_controls(self._poles(i,j),(first-origin)/extent,(last-origin)/extent)
            uv0,uv1 = self.chart.native_uv(*first),self.chart.native_uv(*last)
            edge = _trim_edge(controls,uv0,uv1,self.chart.support)
            # Independent check of the native surface restriction and the
            # 3D/pcurve parameter correspondence on every exact knot cell.
            for t in np.linspace(0.,1.,len(controls)+2):
                uv=uv0[0]+float(t)*(uv1[0]-uv0[0]),uv0[1]+float(t)*(uv1[1]-uv0[1])
                if self.chart.support.Value(*uv).Distance(edge.geom_adaptor().Value(float(t)))>_TOL*.65:
                    raise ValueError('The exact polygonal edge could not be verified on its native spline.')
            yield edge


def polygon_signed_area(points):
    return .5*math.fsum(a[0]*b[1]-a[1]*b[0] for a,b in zip(points,points[1:]+points[:1],strict=True))


def validated_convex_polygon(points):
    raw = tuple(tuple(float(v) for v in point) for point in points)
    if (not 3<=len(raw)<=32 or any(len(p)!=2 or any(not math.isfinite(v) or not 0.<=v<=1. for v in p) for p in raw)):
        raise ValueError('Choose a polygon inside the finite native spline domain.')
    signed = polygon_signed_area(raw)
    if abs(signed)<1.e-8:
        raise ValueError('The polygonal spline trim does not enclose a measurable region.')
    if signed<0.:
        raw = raw[::-1]
    for i,point in enumerate(raw):
        next_point = raw[(i+1)%len(raw)]
        u,v = next_point[0]-point[0],next_point[1]-point[1]
        for j,target in enumerate(raw):
            if j in (i,(i+1)%len(raw)):
                continue
            turn = u*(target[1]-point[1])-v*(target[0]-point[0])
            if turn<=1.e-9:
                raise ValueError('This spline range edit requires a strictly convex native parameter polygon.')
    return raw


def build_polynomial_polygon(chart,points):
    """Create a new exact face, without changing any clipping input topology."""
    return build_certified_polynomial_region(chart, validated_convex_polygon(points))


def build_certified_polynomial_region(chart, polygon):
    """Build the exact closed boundary after a separate UV region proof."""
    try:
        restriction=PolynomialRestriction(chart)
        edges = tuple(edge for start,end in zip(polygon,polygon[1:]+polygon[:1],strict=True)
                      for edge in restriction.edges(start,end))
        if len(edges)>_MAX_EDGES:
            raise ValueError('The native polygon would cross an excessive spline knot grid.')
        wire=cad.Wire(edges,sequenced=True)
        maker=BRepBuilderAPI_MakeFace(chart.support,wire.wrapped,True)
        if not maker.IsDone():
            raise ValueError('Could not build the exact spline polygon.')
        face=cad.Face(maker.Face())
        if (not BRepCheck_Analyzer(face.wrapped,True,False,True).IsValid()
                or not face.outer_wire().is_closed or len(face.edges())!=len(edges)
                or face.inner_wires()):
            raise ValueError('Could not build the exact spline polygon.')
        return face
    except Standard_Failure as error:
        raise ValueError('Could not build the exact spline polygon.') from error
