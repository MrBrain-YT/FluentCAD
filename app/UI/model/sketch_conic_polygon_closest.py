"""Exact nearest image of a native conic on a finite convex planar polygon."""
import math
from dataclasses import dataclass

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.Geom import Geom_Circle,Geom_Ellipse
from OCP.gp import gp_Ax2,gp_Dir

from UI.model.sketch_convex_closest import PolygonFrame,_det
from UI.model.sketch_intersection_groups import (
    END_TOLERANCE,_check_interior_contacts,_track_nodes,SectionGroup,
)

PLANAR_CONIC_CONVEX_CLOSEST='closest_planar_convex_conic'
PLANAR_CONIC_CONVEX_ARCHIVE=359
_TOL=1.e-7


def _roots(c,a,b,low,high):
    """Solve c + a cos(t) + b sin(t) = 0 on a bounded native interval."""
    r=math.hypot(a,b)
    if r<=1.e-13:
        return ()
    target=-c/r
    if abs(target)>1.+1.e-12:
        return ()
    target=max(-1.,min(1.,target))
    phase=math.atan2(b,a)
    alpha=math.acos(target)
    result=[]
    for base in (phase-alpha,phase+alpha):
        first=math.floor((low-base)/math.tau)-1
        last=math.ceil((high-base)/math.tau)+1
        for n in range(first,last+1):
            t=base+n*math.tau
            if low+1.e-11<t<high-1.e-11:
                result.append(t)
    return tuple(result)


@dataclass(frozen=True)
class ProjectedConic:
    frame: PolygonFrame
    center: np.ndarray
    A: np.ndarray
    B: np.ndarray
    low: float
    high: float
    reversed: bool

    @classmethod
    def from_edge(cls,edge,frame):
        if (edge.geom_type not in (cad.GeomType.CIRCLE,cad.GeomType.ELLIPSE)
                or not edge.is_valid or edge.length<=_TOL):
            raise ValueError('Choose a nondegenerate named circular or elliptical sketch curve.')
        adaptor=BRepAdaptor_Curve(edge.wrapped)
        if edge.geom_type==cad.GeomType.CIRCLE:
            native=adaptor.Circle()
            major=minor=native.Radius()
        else:
            native=adaptor.Ellipse()
            major,minor=native.MajorRadius(),native.MinorRadius()
        center=cad.Vector(native.Location().Coord())
        pos=native.Position()
        a=cad.Vector(pos.XDirection().Coord())*major
        b=cad.Vector(pos.YDirection().Coord())*minor
        c=frame.coordinates(center)
        A=frame.coordinates(center+a)-c
        B=frame.coordinates(center+b)-c
        singular=np.linalg.svd(np.column_stack((A,B)),compute_uv=False)
        if singular[-1]<=_TOL or singular[0]>100000.:
            raise ValueError('The projected conic is collapsed or exceeds the supported range.')
        low,high=adaptor.FirstParameter(),adaptor.LastParameter()
        if not (math.isfinite(low) and math.isfinite(high) and 1.e-8<high-low<=math.tau+1.e-8):
            raise ValueError('Choose a finite circular or elliptical arc.')
        return cls(frame,c,A,B,low,high,not edge.is_forward)

    def xy(self,t):
        return self.center+self.A*math.cos(t)+self.B*math.sin(t)

    def derivative(self,t):
        return -self.A*math.sin(t)+self.B*math.cos(t)

    def exact_arc(self,lo,hi):
        axes,radii,_=np.linalg.svd(np.column_stack((self.A,self.B)),full_matrices=False)
        x,y=axes[:,0],axes[:,1]
        p=self.xy(lo)-self.center
        tangent=self.derivative(lo)
        if _det(p,tangent)*_det(x,y)<0.:y=-y
        a,b=map(float,radii)
        phase=math.atan2(float(np.dot(p,y))/b,float(np.dot(p,x))/a)%math.tau
        wx=self.frame.x_axis*float(x[0])+self.frame.y_axis*float(x[1])
        wy=self.frame.x_axis*float(y[0])+self.frame.y_axis*float(y[1])
        axis=gp_Ax2(self.frame.point(self.center).to_pnt(),gp_Dir(*tuple(wx.cross(wy).normalized())),
                    gp_Dir(*tuple(wx)))
        native=Geom_Circle(axis,a) if abs(a-b)<=1.e-10*max(1.,a) else Geom_Ellipse(axis,a,b)
        result=BRepBuilderAPI_MakeEdge(native,phase,phase+hi-lo)
        if not result.IsDone():
            raise ValueError('Could not construct an exact projected conic arc.')
        edge=cad.Edge(result.Edge())
        for s in (0.,.25,.5,.75,1.):
            expected=self.frame.point(self.xy(lo+(hi-lo)*s))
            if native.Value(phase+(hi-lo)*s).Distance(expected.to_pnt())>_TOL:
                raise ValueError('The projected native conic changed its parameter geometry.')
        return edge

    def events(self):
        times=[self.low,self.high]
        for point,vector in zip(self.frame.vertices,self.frame.directions,strict=True):
            # Boundaries between interior, edge strips and vertex cones.
            # Include derivative zeros of the edge scalar projection, so
            # every emitted line piece is traversed monotonically.
            times.extend(_roots(_det(vector,self.center-point),_det(vector,self.A),_det(vector,self.B),
                                self.low,self.high))
            for anchor in (point,point+vector):
                times.extend(_roots(float(np.dot(vector,self.center-anchor)),float(np.dot(vector,self.A)),
                                    float(np.dot(vector,self.B)),self.low,self.high))
            times.extend(_roots(0.,float(np.dot(vector,self.B)),-float(np.dot(vector,self.A)),
                                self.low,self.high))
        out=[]
        for t in sorted(times):
            if not out or t-out[-1]>1.e-10:
                out.append(t)
            elif t==self.high:
                out[-1]=t
        if len(out)>256:
            raise ValueError('The conic nearest path has too many active-feature transitions.')
        return out

    def regime(self,t):
        point=self.xy(t)
        foot=self.frame.nearest(point)
        if np.linalg.norm(point-foot)<=1.e-10:
            return ('conic',)
        for i,vertex in enumerate(self.frame.vertices):
            if np.linalg.norm(foot-vertex)<=1.e-10:
                return ('vertex',i)
        for i,(anchor,vector) in enumerate(zip(self.frame.vertices,self.frame.directions,strict=True)):
            if abs(_det(vector,foot-anchor))/np.linalg.norm(vector)<=1.e-10:
                direction=float(np.dot(vector,self.derivative(t)))
                return ('edge',i,1 if direction>0 else -1)
        raise ValueError('The conic nearest point feature is ambiguous.')


def _merged_intervals(conic):
    times=conic.events()
    intervals=[]
    for low,high in zip(times,times[1:]):
        if high-low<=1.e-11:continue
        regime=conic.regime((low+high)*.5)
        for s in (.15,.35,.65,.85):
            if conic.regime(low+(high-low)*s)!=regime:
                raise ValueError('The conic nearest active-feature transitions could not be certified.')
        if intervals and intervals[-1][2]==regime:
            intervals[-1]=(intervals[-1][0],high,regime)
        else:
            intervals.append((low,high,regime))
    return intervals


def nearest_conic_on_convex_polygon(source,face):
    frame=PolygonFrame.from_face(face)
    conic=ProjectedConic.from_edge(source,frame)
    pieces=[]
    for low,high,regime in _merged_intervals(conic):
        a,b=(frame.nearest(conic.xy(t)) for t in (low,high))
        if regime[0]=='vertex':
            if np.linalg.norm(b-a)>_TOL:
                raise ValueError('A vertex nearest region did not remain stationary.')
            continue
        if regime[0]=='conic':
            edge=conic.exact_arc(low,high)
        else:
            if np.linalg.norm(b-a)<=_TOL:continue
            edge=cad.Edge.make_line(frame.point(a),frame.point(b))
        if not edge.is_valid or edge.length<=_TOL:
            raise ValueError('The nearest conic path contains invalid native geometry.')
        for s in (0.,.25,.5,.75,1.):
            expected=cad.Vertex(*frame.point(frame.nearest(conic.xy(low+(high-low)*s))))
            if edge.distance_to(expected)>_TOL or face.distance_to(expected)>_TOL:
                raise ValueError('The finite conic nearest path failed its native geometry certificate.')
        pieces.append(edge)
    if conic.reversed:pieces=[edge.reversed() for edge in reversed(pieces)]
    if not 1<=len(pieces)<=16:
        raise ValueError('The nearest conic path must have between one and sixteen native curve pieces.')
    for a,b in zip(pieces,pieces[1:]):
        if (a.position_at(1.)-b.position_at(0.)).length>END_TOLERANCE:
            raise ValueError('The nearest conic path does not form one connected chain.')
    closed=(pieces[-1].position_at(1.)-pieces[0].position_at(0.)).length<=END_TOLERANCE
    if source.is_closed and not closed:
        raise ValueError('The nearest image of a closed conic must remain closed.')
    nodes,directed=_track_nodes(pieces)
    # Reject backtracking, duplicate arcs and crossed interior points. The
    # stable link order comes from the source parameter traversal, not
    # spatial extent ordering of the closed projected curve.
    _check_interior_contacts(pieces,cad.Plane(face),directed,nodes)
    return SectionGroup(tuple((f'section:1:{i}',edge) for i,edge in enumerate(pieces,1)),
                        ((closed,tuple(edge.geom_type.name for edge in pieces)),))
