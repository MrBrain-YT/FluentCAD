"""Directed nearest native conic images on a circular disk or annulus.

Every source parameter interval is split at exact rational quadratic
circle-boundary roots and angular extrema. In material, the normal
projection remains an exact conic. Outside it, the image is a directed
circle arc on the appropriate finite rim. No sampled spline fit is used.
"""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np

from UI.model.sketch_annulus_closest import AnnulusFrame
from UI.model.sketch_disk_closest import DiskFrame
from UI.model.sketch_conic_polygon_closest import ProjectedConic
from UI.model.sketch_intersection_groups import (
    END_TOLERANCE,SectionGroup,_check_interior_contacts,_track_nodes,
)
from UI.model.sketch_spline_polygon_closest import _roots,_evaluate,_rational_derivative
from UI.model.sketch_trimmed_round_closest import _curve_arc
from UI.model.variable_ring_loft import bernstein_product

PLANAR_CONIC_DISK_CLOSEST='closest_planar_disk_conic'
PLANAR_CONIC_ANNULUS_CLOSEST='closest_planar_annulus_conic'
PLANAR_CONIC_ROUND_MODES=(PLANAR_CONIC_DISK_CLOSEST,PLANAR_CONIC_ANNULUS_CLOSEST)
PLANAR_CONIC_ROUND_ARCHIVE=362
_TOL=1.e-7


@dataclass(frozen=True)
class RoundFrame:
    axes: object
    inner: float
    outer: float

    @classmethod
    def from_face(cls,face,annular=False):
        if annular:
            frame=AnnulusFrame.from_face(face)
            return cls(frame.axes,frame.inner,frame.outer)
        frame=DiskFrame.from_face(face)
        return cls(frame.axes,0.,frame.radius)

    @property
    def x_axis(self):
        return self.axes.x

    @property
    def y_axis(self):
        return self.axes.y

    def coordinates(self,point):
        return np.array(self.axes.coords(point)[:2])

    def point(self,coordinates):
        return self.axes.center+self.x_axis*float(coordinates[0])+self.y_axis*float(coordinates[1])

    def clamp(self,point):
        radius=float(np.linalg.norm(point))
        if self.inner and radius<=_TOL:
            raise ValueError('A conic crossing the center of the annulus has no unique nearest point.')
        if radius<self.inner:
            return point*(self.inner/radius)
        if radius>self.outer:
            return point*(self.outer/radius)
        return point


def _dot_product(a,b):
    return sum((np.array(bernstein_product(a[:,axis],b[:,axis])) for axis in (0,1)))


def _det_product(a,b):
    return np.array(bernstein_product(a[:,0],b[:,1]))-np.array(bernstein_product(a[:,1],b[:,0]))


@dataclass(frozen=True)
class AngularChart:
    low: float
    high: float
    unit: np.ndarray
    weights: np.ndarray
    controls: np.ndarray

    @classmethod
    def from_conic(cls,conic,low,high):
        half=(high-low)*.5
        middle=(low+high)*.5
        weight=math.cos(half)
        weights=np.array((1.,weight,1.))
        unit=np.array([(math.cos(t),math.sin(t)) for t in (low,middle,high)])
        unit[1]/=weight
        controls=conic.center+unit[:,0,None]*conic.A+unit[:,1,None]*conic.B
        return cls(low,high,unit,weights,controls)

    @property
    def homogeneous(self):
        return self.controls*self.weights[:,None]

    def native_parameter(self,fraction):
        point=_evaluate(self.unit*self.weights[:,None],fraction)
        angle=math.atan2(point[1],point[0])
        middle=(self.low+self.high)*.5
        angle+=math.tau*round((middle-angle)/math.tau)
        return min(self.high,max(self.low,angle))

    def radial_events(self,frame):
        numerator=_dot_product(self.homogeneous,self.homogeneous)
        denominator=np.array(bernstein_product(self.weights,self.weights))
        events=[0.,1.]
        for radius in (frame.inner,frame.outer):
            if radius:
                events.extend(_roots(numerator-radius**2*denominator))
        derivative=_rational_derivative(numerator,denominator)
        events.extend(_roots(derivative))
        angular=_det_product(self.homogeneous,2.*np.diff(self.homogeneous,axis=0))
        events.extend(_roots(angular))
        # Quadrant boundaries make angular unwrapping independent of
        # chart eccentricity and of the source's positional phase.
        for axis in (0,1):
            events.extend(_roots(self.homogeneous[:,axis]))
        return tuple(self.native_parameter(t) for t in events)


def _events(conic):
    count=math.ceil((conic.high-conic.low)/(math.pi/2.))
    limits=np.linspace(conic.low,conic.high,count+1)
    events=[conic.low,conic.high]
    for low,high in zip(limits,limits[1:]):
        chart=AngularChart.from_conic(conic,float(low),float(high))
        events.extend(chart.radial_events(conic.frame))
    result=[]
    for value in sorted(events):
        if not result or value-result[-1]>1.e-10:
            result.append(value)
        elif value==conic.high:
            result[-1]=value
    if len(result)>128:
        raise ValueError('The round conic projection exceeds its exact boundary event budget.')
    return result


def _regime(conic,t):
    point=conic.xy(t)
    radius=float(np.linalg.norm(point))
    frame=conic.frame
    if frame.inner and radius<=_TOL:
        raise ValueError('A conic crossing the center of the annulus has no unique nearest point.')
    rim=frame.inner if radius<frame.inner-1.e-10 else frame.outer if radius>frame.outer+1.e-10 else 0.
    if not rim:
        return (0.,0)
    speed=float(np.linalg.det(np.stack((point,conic.derivative(t)))))
    return (rim,1 if speed>0. else -1)


def _angular_delta(conic,lo,hi,sign):
    """Unwrap by midpoint, avoiding a false seam jump at ±pi."""
    middle=(lo+hi)*.5
    points=[conic.xy(t) for t in (lo,middle,hi)]
    sweep=0.
    for a,b in zip(points,points[1:]):
        if min(np.linalg.norm(a),np.linalg.norm(b))<=_TOL:
            raise ValueError('Could not establish a finite angular interval on the round face.')
        diff=math.atan2(float(np.linalg.det(np.stack((a,b)))),float(a@b))
        if diff*sign<-1.e-10:
            diff+=sign*math.tau
        if abs(diff)>math.pi+1.e-10:
            raise ValueError('Could not establish a finite angular interval on the round face.')
        sweep+=diff
    return sweep


def nearest_conic_on_round_face(source,face,*,annular=False):
    frame=RoundFrame.from_face(face,annular=annular)
    conic=ProjectedConic.from_edge(source,frame)
    events=_events(conic)
    # Radial extrema include every possible zero radius, not just chart
    # endpoints or displayed samples. The annular inner hole is singular.
    if frame.inner and min(np.linalg.norm(conic.xy(t)) for t in events)<=_TOL:
        raise ValueError('A conic crossing the center of the annulus has no unique nearest point.')
    intervals=[]
    for low,high in zip(events,events[1:]):
        if high-low<=1.e-10:
            continue
        regime=_regime(conic,(low+high)*.5)
        if any(_regime(conic,low+(high-low)*s)!=regime for s in (.13,.37,.63,.87)):
            raise ValueError('The round conic projection has ambiguous boundary transitions.')
        sweep=_angular_delta(conic,low,high,regime[1]) if regime[0] else 0.
        if intervals and intervals[-1][2]==regime:
            previous=intervals[-1]
            intervals[-1]=(previous[0],high,regime,previous[3]+sweep)
        else:
            intervals.append((low,high,regime,sweep))
    pieces=[]
    for lo,hi,(rim,sign),sweep in intervals:
        if not rim:
            edge=conic.exact_arc(lo,hi)
        else:
            if abs(sweep)>math.tau+1.e-9:
                raise ValueError('The nearest round conic path winds around a rim more than once.')
            if abs(sweep)*rim<=_TOL:
                continue
            if abs(abs(sweep)-math.tau)<=1.e-9:
                sweep=sign*math.tau
            p=conic.xy(lo)
            edge=_curve_arc(frame.axes.center,frame.x_axis,frame.y_axis,rim,
                            math.atan2(p[1],p[0]),sweep,_TOL)
        if not edge.is_valid or edge.length<=_TOL:
            raise ValueError('The round conic nearest path contains invalid native geometry.')
        for t in np.linspace(lo,hi,9):
            vertex=cad.Vertex(*frame.point(frame.clamp(conic.xy(float(t)))))
            if edge.distance_to(vertex)>_TOL or face.distance_to(vertex)>_TOL:
                raise ValueError('The round conic nearest path failed its finite-face certificate.')
        pieces.append(edge)
    if conic.reversed:
        pieces=[edge.reversed() for edge in reversed(pieces)]
    if not 1<=len(pieces)<=16:
        raise ValueError('The round conic nearest path must have between one and sixteen native pieces.')
    for a,b in zip(pieces,pieces[1:]):
        if (a.position_at(1.)-b.position_at(0.)).length>END_TOLERANCE:
            raise ValueError('The round conic nearest path does not form a connected chain.')
    closed=(pieces[0].position_at(0.)-pieces[-1].position_at(1.)).length<=END_TOLERANCE
    if closed!=source.is_closed:
        raise ValueError('The round conic nearest path changed its open or closed topology.')
    nodes,directed=_track_nodes(pieces)
    _check_interior_contacts(pieces,cad.Plane(face),directed,nodes)
    return SectionGroup(tuple((f'section:1:{i}',edge) for i,edge in enumerate(pieces,1)),
                        ((closed,tuple(edge.geom_type.name for edge in pieces)),))
