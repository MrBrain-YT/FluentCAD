"""Exact rational native spline projection on finite circular planar faces."""

from dataclasses import dataclass
import math

import build123d as cad
import numpy as np

from UI.model.parallel_sweep_native import _convert_edge
from UI.model.sketch_conic_round_closest import RoundFrame,_dot_product,_det_product
from UI.model.sketch_intersection_groups import (
    END_TOLERANCE,SectionGroup,_check_interior_contacts,_track_nodes,
)
from UI.model.sketch_spline_polygon_closest import (
    ProjectedSpan,SPLINE_KINDS,_roots,_rational_derivative,_evaluate,_unique,
)
from UI.model.sketch_trimmed_round_closest import _curve_arc
from UI.model.variable_ring_loft import bernstein_product

PLANAR_SPLINE_DISK_CLOSEST='closest_planar_disk_spline'
PLANAR_SPLINE_ANNULUS_CLOSEST='closest_planar_annulus_spline'
PLANAR_SPLINE_ROUND_MODES=(PLANAR_SPLINE_DISK_CLOSEST,PLANAR_SPLINE_ANNULUS_CLOSEST)
PLANAR_SPLINE_ROUND_ARCHIVE=363
_TOL=1.e-7


@dataclass(frozen=True)
class RadialSpan:
    projected: ProjectedSpan

    @property
    def frame(self):
        return self.projected.frame

    def xy(self,t):
        return self.projected.xy(t)

    def angular_speed(self):
        h=self.projected.homogeneous
        degree=len(h)-1
        return _det_product(h,degree*np.diff(h,axis=0))

    def events(self):
        h=self.projected.homogeneous
        weights=self.projected.weights
        numerator=_dot_product(h,h)
        denominator=np.array(bernstein_product(weights,weights))
        events=[0.,1.]
        for radius in (self.frame.inner,self.frame.outer):
            if radius:
                events.extend(_roots(numerator-radius*radius*denominator))
        events.extend(_roots(_rational_derivative(numerator,denominator)))
        events.extend(_roots(self.angular_speed()))
        for axis in (0,1):
            events.extend(_roots(h[:,axis]))
            events.extend(_roots(self.projected.scalar_speed(np.eye(2)[axis])))
        result=_unique(events)
        if len(result)>256:
            raise ValueError('The round spline projection exceeds its native boundary event budget.')
        return result

    def regime(self,t):
        p=self.xy(t)
        radius=float(np.linalg.norm(p))
        if self.frame.inner and radius<=_TOL:
            raise ValueError('A spline crossing the center of the annulus has no unique nearest point.')
        rim=(self.frame.inner if radius<self.frame.inner-1.e-10
             else self.frame.outer if radius>self.frame.outer+1.e-10 else 0.)
        if not rim:
            return (0.,self.projected.speed_sign(t,np.eye(2)[0]),self.projected.speed_sign(t,np.eye(2)[1]))
        speeds=self.angular_speed()
        value=float(_evaluate(speeds,t))
        sign=0 if abs(value)<=1.e-12*max(1.,float(np.max(np.abs(speeds)))) else 1 if value>0. else -1
        return (rim,sign)

    def intervals(self):
        events=self.events()
        if self.frame.inner and min(np.linalg.norm(self.xy(t)) for t in events)<=_TOL:
            raise ValueError('A spline crossing the center of the annulus has no unique nearest point.')
        result=[]
        for lo,hi in zip(events,events[1:]):
            if hi-lo<=1.e-10:
                continue
            regime=self.regime((lo+hi)*.5)
            if any(self.regime(lo+(hi-lo)*s)!=regime for s in (.13,.37,.63,.87)):
                raise ValueError('The round spline nearest active regions are numerically ambiguous.')
            sweep=0.
            if regime[0]:
                a,b=(self.xy(t) for t in (lo,hi))
                sweep=math.atan2(float(np.linalg.det(np.stack((a,b)))),float(a@b))
                if abs(sweep)>math.pi/2.+1.e-8 or sweep*regime[1]<-1.e-9:
                    raise ValueError('Could not establish a finite angular interval on the round spline.')
                if regime[1]==0 and abs(sweep)*regime[0]>_TOL:
                    raise ValueError('The round spline rim map has ambiguous traversal.')
            if result and result[-1][2]==regime:
                previous=result[-1]
                result[-1]=(previous[0],hi,regime,previous[3]+sweep)
            else:
                result.append((lo,hi,regime,sweep))
        return result


@dataclass
class RimRun:
    radius: float
    sign: int
    start: float
    sweep: float

    def create(self,frame):
        if abs(self.sweep)>math.tau+1.e-9:
            raise ValueError('The nearest round spline path winds around a rim more than once.')
        sweep=self.sign*math.tau if abs(abs(self.sweep)-math.tau)<=1.e-9 else self.sweep
        if abs(sweep)*self.radius<=_TOL:
            return None
        return _curve_arc(frame.axes.center,frame.x_axis,frame.y_axis,self.radius,self.start,sweep,_TOL)

    def append(self,start,sweep):
        expected=self.start+self.sweep
        error=math.atan2(math.sin(start-expected),math.cos(start-expected))
        if abs(error)*self.radius>_TOL:
            raise ValueError('The nearest round spline rim arcs are disconnected.')
        self.sweep+=sweep


def nearest_spline_on_round_face(source,face,*,annular=False):
    if source.geom_type not in SPLINE_KINDS or not source.is_valid or source.length<=_TOL:
        raise ValueError('Choose a nondegenerate native spline for round planar Closest Point.')
    frame=RoundFrame.from_face(face,annular=annular)
    source_spans=_convert_edge(source)
    if len(source_spans)>16:
        raise ValueError('The round spline nearest path supports at most sixteen source spans.')
    pieces=[]
    run=None

    def flush():
        nonlocal run
        if run is not None:
            edge=run.create(frame)
            if edge is not None:
                pieces.append(edge)
            run=None

    for native in source_spans:
        span=RadialSpan(ProjectedSpan.from_span(native,frame))
        for lo,hi,regime,sweep in span.intervals():
            if not regime[0]:
                flush()
                if not any(regime[1:]):
                    raise ValueError('The round spline nearest path collapses or doubles back.')
                edge=span.projected.exact_edge(lo,hi)
                pieces.append(edge)
            else:
                radius,sign=regime
                p=span.xy(lo)
                start=math.atan2(p[1],p[0])
                # Keep contiguous native arc runs across source knot spans.
                # A collapsed radial interval can keep the same endpoint,
                # but should not invent another topological branch.
                if abs(sweep)*radius<=_TOL:
                    continue
                if run is not None and run.radius==radius and run.sign==sign:
                    run.append(start,sweep)
                else:
                    flush()
                    run=RimRun(radius,sign,start,sweep)
                edge=_curve_arc(frame.axes.center,frame.x_axis,frame.y_axis,radius,start,sweep,_TOL)
            if not edge.is_valid or edge.length<=_TOL:
                raise ValueError('The round spline nearest path contains invalid native geometry.')
            for t in np.linspace(lo,hi,7):
                expected=cad.Vertex(*frame.point(frame.clamp(span.xy(float(t)))))
                if edge.distance_to(expected)>_TOL or face.distance_to(expected)>_TOL:
                    raise ValueError('The round spline nearest path failed its finite-face certificate.')
    flush()
    if not 1<=len(pieces)<=16:
        raise ValueError('The round spline nearest path must have between one and sixteen native pieces.')
    for a,b in zip(pieces,pieces[1:]):
        if (a.position_at(1.)-b.position_at(0.)).length>END_TOLERANCE:
            raise ValueError('The round spline nearest path does not form a connected chain.')
    closed=(pieces[0].position_at(0.)-pieces[-1].position_at(1.)).length<=END_TOLERANCE
    if closed!=source.is_closed:
        raise ValueError('The round spline nearest path changed its open or closed topology.')
    nodes,directed=_track_nodes(pieces)
    _check_interior_contacts(pieces,cad.Plane(face),directed,nodes)
    return SectionGroup(tuple((f'section:1:{i}',edge) for i,edge in enumerate(pieces,1)),
                        ((closed,tuple(edge.geom_type.name for edge in pieces)),))
