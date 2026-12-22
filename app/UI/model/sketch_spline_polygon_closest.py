"""Finite nearest image of positive-weight native spline spans on convex polygons.

Positive rational weights preserve the sign of every affine halfspace
numerator. Split at its Bernstein roots and at zeros of the scalar edge
projection derivatives. Interior pieces retain their exact rational
control polygons; exterior pieces are monotone native line segments.
"""
from dataclasses import dataclass

import build123d as cad
import numpy as np
from OCP.Geom import Geom_BezierCurve
from OCP.TColgp import TColgp_Array1OfPnt
from OCP.TColStd import TColStd_Array1OfReal

from UI.model.curve_spans import make_curve_edge
from UI.model.parallel_sweep_native import _convert_edge
from UI.model.sketch_convex_closest import PolygonFrame,_det
from UI.model.sketch_intersection_groups import (
    END_TOLERANCE,SectionGroup,_check_interior_contacts,_track_nodes,
)
from UI.model.variable_ring_loft import bernstein_product

PLANAR_SPLINE_CONVEX_CLOSEST='closest_planar_convex_spline'
PLANAR_SPLINE_CONVEX_ARCHIVE=360
SPLINE_KINDS=(cad.GeomType.BEZIER,cad.GeomType.BSPLINE)
_TOL=1.e-7


def _evaluate(values,t):
    work=np.array(values,dtype=float,copy=True)
    while len(work)>1:
        work=(1.-t)*work[:-1]+t*work[1:]
    return work[0]


def _derivative(values):
    return (len(values)-1)*np.diff(values)


def _unique(values,tolerance=1.e-10):
    result=[]
    for value in sorted(values):
        if not result or value-result[-1]>tolerance:
            result.append(value)
        elif value==1.:
            result[-1]=value
    return result


def _roots(values):
    """Isolate all roots on [0,1] via extrema of a Bernstein polynomial.

    No conversion to poorly conditioned monomials. Each recursive
    derivative partitions its parent into monotone intervals. Even
    multiplicity contacts are found at derivative roots, while simple
    crossings are bisected. Constant zero contributes no isolated event.
    """
    values=np.asarray(values,dtype=float)
    scale=float(np.max(np.abs(values)))
    if not np.isfinite(values).all():
        raise ValueError('The spline nearest event polynomial is invalid.')
    if len(values)<2 or scale<1.e-14:
        return ()
    values=values/scale
    if np.min(values)>0. or np.max(values)<0.:
        return ()
    extrema=_unique((0.,*_roots(_derivative(values)),1.))
    samples=[float(_evaluate(values,t)) for t in extrema]
    roots=[t for t,v in zip(extrema,samples,strict=True) if abs(v)<=2.e-12]
    for lo,hi,a,b in zip(extrema,extrema[1:],samples,samples[1:],strict=False):
        if a*b>=0.:
            continue
        for _ in range(56):
            mid=(lo+hi)*.5
            v=float(_evaluate(values,mid))
            if a*v<=0.:
                hi,b=mid,v
            else:
                lo,a=mid,v
        roots.append((lo+hi)*.5)
    return tuple(_unique(roots))


def _rational_derivative(numerator,weights):
    a=bernstein_product(_derivative(numerator),weights)
    b=bernstein_product(numerator,_derivative(weights))
    return np.array(a)-np.array(b)


@dataclass(frozen=True)
class ProjectedSpan:
    frame: PolygonFrame
    poles: np.ndarray
    weights: np.ndarray

    @classmethod
    def from_span(cls,span,frame):
        poles=np.array([frame.coordinates(point) for point in span.poles])
        weights=np.asarray(span.weights,dtype=float)
        if (len(weights)>9 or np.max(np.abs(poles))>1.e5
                or np.min(weights)<1.e-6):
            raise ValueError('Finite spline Closest Point supports degree up to eight and bounded positive weights.')
        return cls(frame,poles,weights)

    @property
    def homogeneous(self):
        return self.poles*self.weights[:,None]

    def xy(self,t):
        return _evaluate(self.homogeneous,t)/float(_evaluate(self.weights,t))

    def scalar(self,direction,origin):
        return (self.poles-origin)@direction*self.weights

    def scalar_speed(self,direction):
        return _rational_derivative(self.homogeneous@direction,self.weights)

    def events(self):
        events=[0.,1.]
        for anchor,edge in zip(self.frame.vertices,self.frame.directions,strict=True):
            along=edge/np.linalg.norm(edge)
            normal=np.array((-along[1],along[0]))
            for direction,origin in ((normal,anchor),(along,anchor),(along,anchor+edge)):
                events.extend(_roots(self.scalar(direction,origin)))
            events.extend(_roots(self.scalar_speed(along)))
        # Every interior subspan must be monotone on at least one plane axis,
        # so a single emitted native edge cannot hide a self-intersection.
        for axis in (np.array((1.,0.)),np.array((0.,1.))):
            events.extend(_roots(self.scalar_speed(axis)))
        events=_unique(events)
        if len(events)>300:
            raise ValueError('The finite spline nearest path exceeds its active-region event budget.')
        return events

    def speed_sign(self,t,direction):
        speed=self.scalar_speed(direction)
        value=float(_evaluate(speed,t))
        if abs(value)<=1.e-12*max(1.,float(np.max(np.abs(speed)))):
            return 0
        return 1 if value>0. else -1

    def regime(self,t):
        p=self.xy(t)
        foot=self.frame.nearest(p)
        if np.linalg.norm(p-foot)<=1.e-10:
            return ('spline',self.speed_sign(t,np.array((1.,0.))),
                    self.speed_sign(t,np.array((0.,1.))))
        for i,vertex in enumerate(self.frame.vertices):
            if np.linalg.norm(foot-vertex)<=1.e-10:
                return ('vertex',i)
        for i,(anchor,edge) in enumerate(zip(self.frame.vertices,self.frame.directions,strict=True)):
            if abs(_det(edge,foot-anchor))/np.linalg.norm(edge)<=1.e-10:
                return ('edge',i,self.speed_sign(t,edge/np.linalg.norm(edge)))
        raise ValueError('Could not establish the finite spline nearest feature.')

    def intervals(self):
        times=self.events()
        intervals=[]
        for lo,hi in zip(times,times[1:]):
            if hi-lo<=1.e-10:
                continue
            regime=self.regime((lo+hi)*.5)
            if any(self.regime(lo+(hi-lo)*s)!=regime for s in (.13,.37,.63,.87)):
                raise ValueError('The spline nearest active regions are numerically ambiguous.')
            if intervals and intervals[-1][2]==regime:
                intervals[-1]=(intervals[-1][0],hi,regime)
            else:
                intervals.append((lo,hi,regime))
        return intervals

    def exact_edge(self,lo,hi):
        count=len(self.weights)
        points=TColgp_Array1OfPnt(1,count)
        weights=TColStd_Array1OfReal(1,count)
        for i,(point,weight) in enumerate(zip(self.poles,self.weights,strict=True),1):
            points.SetValue(i,self.frame.point(point).to_pnt())
            weights.SetValue(i,float(weight))
        curve=Geom_BezierCurve(points,weights)
        curve.Segment(lo,hi)
        return make_curve_edge(curve)


def _merge_lines(pieces):
    merged=[]
    for edge in pieces:
        if merged and merged[-1].geom_type==edge.geom_type==cad.GeomType.LINE:
            previous=merged[-1]
            a,b,c=(previous.position_at(0.),previous.position_at(1.),edge.position_at(1.))
            if ((b-edge.position_at(0.)).length<=_TOL and (b-a).dot(c-b)>0.
                    and (b-a).normalized().cross((c-b).normalized()).length<=1.e-9):
                merged[-1]=cad.Edge.make_line(a,c)
                continue
        merged.append(edge)
    return merged


def nearest_spline_on_convex_polygon(source,face):
    if source.geom_type not in SPLINE_KINDS or not source.is_valid or source.length<=_TOL:
        raise ValueError('Choose a nondegenerate native spline for finite convex Closest Point.')
    frame=PolygonFrame.from_face(face)
    native_spans=_convert_edge(source)
    if len(native_spans)>16:
        raise ValueError('The finite spline nearest path supports at most sixteen source spans.')
    pieces=[]
    for native_span in native_spans:
        span=ProjectedSpan.from_span(native_span,frame)
        for lo,hi,regime in span.intervals():
            a,b=(frame.nearest(span.xy(t)) for t in (lo,hi))
            if regime[0]=='vertex':
                if np.linalg.norm(a-b)>_TOL:
                    raise ValueError('A vertex nearest region did not remain stationary.')
                continue
            if regime[0]=='spline':
                if not any(regime[1:]):
                    raise ValueError('The nearest spline span collapses or doubles back.')
                edge=span.exact_edge(lo,hi)
            else:
                if np.linalg.norm(a-b)<=_TOL:
                    continue
                if not regime[2]:
                    raise ValueError('The nearest spline edge projection is not monotone.')
                edge=cad.Edge.make_line(frame.point(a),frame.point(b))
            if not edge.is_valid or edge.length<=_TOL:
                raise ValueError('The nearest spline path contains invalid native geometry.')
            for t in np.linspace(lo,hi,7):
                expected=cad.Vertex(*frame.point(frame.nearest(span.xy(float(t)))))
                if edge.distance_to(expected)>_TOL or face.distance_to(expected)>_TOL:
                    raise ValueError('The finite spline nearest path failed its native geometry certificate.')
            pieces.append(edge)
    pieces=_merge_lines(pieces)
    if not 1<=len(pieces)<=16:
        raise ValueError('The nearest spline path must have between one and sixteen native curve pieces.')
    for a,b in zip(pieces,pieces[1:]):
        if (a.position_at(1.)-b.position_at(0.)).length>END_TOLERANCE:
            raise ValueError('The nearest spline path does not form one connected chain.')
    closed=(pieces[-1].position_at(1.)-pieces[0].position_at(0.)).length<=END_TOLERANCE
    if closed!=source.is_closed:
        raise ValueError('The nearest spline path changed its open or closed topology.')
    nodes,directed=_track_nodes(pieces)
    _check_interior_contacts(pieces,cad.Plane(face),directed,nodes)
    return SectionGroup(tuple((f'section:1:{i}',edge) for i,edge in enumerate(pieces,1)),
                        ((closed,tuple(edge.geom_type.name for edge in pieces)),))
