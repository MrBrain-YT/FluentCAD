"""Exact finite cylindrical Closest Point for transverse native splines.

The transverse plane fixes axial height. Positive rational splines
permit a complete angular monotonicity and axis-avoidance certificate
using the homogeneous Bezier numerators; their nearest cylinder image
is therefore one exact circular edge, with finite angular/axial clamps.
"""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.cylindrical_surface_offset import cylindrical_rectangle
from UI.model.parallel_sweep_native import _convert_edge
from UI.model.sketch_ellipse_cylinder_closest import RadialTrace
from UI.model.sketch_spline_polygon_closest import SPLINE_KINDS,_evaluate,_roots,_rational_derivative
from UI.model.sketch_trimmed_round_closest import NativeAxes,_curve_arc,_verify_face
from UI.model.variable_ring_loft import bernstein_product

SPLINE_CYLINDER_CLOSEST='closest_spline_cylinder'
SPLINE_CYLINDER_ARCHIVE=364
_TOL=1.e-7


def _dot_product(a,b):
    return sum(np.array(bernstein_product(a[:,i],b[:,i])) for i in range(2))


def _det_product(a,b):
    return np.array(bernstein_product(a[:,0],b[:,1]))-np.array(bernstein_product(a[:,1],b[:,0]))


def _unique(values):
    result=[]
    for t in sorted(values):
        if not result or t-result[-1]>1.e-10:
            result.append(float(t))
        elif t==1.:
            result[-1]=1.
    return result


@dataclass(frozen=True)
class RadialSplineSpan:
    xy: np.ndarray
    weights: np.ndarray
    height: float

    @classmethod
    def from_native(cls,span,axes):
        coords=np.array([axes.coords(point) for point in span.poles],dtype=float)
        weights=np.asarray(span.weights,dtype=float)
        if (len(weights)>9 or not np.isfinite(coords).all() or np.max(np.abs(coords))>1.e6
                or np.min(weights)<1.e-6):
            raise ValueError('Transverse spline Closest Point supports degree up to eight and bounded positive weights.')
        height=float(coords[0,2])
        if np.max(np.abs(coords[:,2]-height))>_TOL:
            raise ValueError('The complete spline must be in a plane perpendicular to the cylinder axis.')
        return cls(coords[:,:2],weights,height)

    @property
    def homogeneous(self):
        return self.xy*self.weights[:,None]

    def position(self,t):
        return _evaluate(self.homogeneous,t)/float(_evaluate(self.weights,t))

    def radial_events(self):
        h=self.homogeneous
        r=_dot_product(h,h)
        ww=np.array(bernstein_product(self.weights,self.weights))
        return _unique((0.,*_roots(_rational_derivative(r,ww)),1.))

    def angular_certificate(self):
        h=self.homogeneous
        angular=_det_product(h,(len(h)-1)*np.diff(h,axis=0))
        scale=float(np.max(np.abs(angular)))
        radial=[self.position(t) for t in self.radial_events()]
        if any(np.linalg.norm(point)<=_TOL for point in radial):
            raise ValueError('The spline reaches the cylinder axis; choose a curve away from the axis.')
        cuts=_unique((0.,1.,*_roots(angular),*_roots(h[:,0]),*_roots(h[:,1])))
        if len(cuts)>128:
            raise ValueError('The spline closest azimuth exceeds the native event budget.')
        signs=set()
        sweep=0.
        for lo,hi in zip(cuts,cuts[1:]):
            if hi-lo<=1.e-10:
                continue
            sign=float(_evaluate(angular,(lo+hi)*.5))
            threshold=max(1.e-14,scale*1.e-12)
            if abs(sign)>threshold:
                signs.add(1 if sign>0. else -1)
            a,b=(self.position(t) for t in (lo,hi))
            angle=math.atan2(float(np.linalg.det(np.stack((a,b)))),float(a@b))
            if abs(angle)>math.pi/2.+1.e-8 or angle*sign< -1.e-12:
                raise ValueError('Could not establish a continuous closest spline azimuth.')
            if abs(sign)<=threshold and abs(angle)>1.e-9:
                raise ValueError('The spline closest azimuth is numerically ambiguous.')
            sweep+=angle
        if len(signs)>1:
            raise ValueError('The spline reverses its closest azimuth; divide the source into monotone arcs.')
        return (next(iter(signs)) if signs else 0),sweep


def closest_spline_on_cylinder(source,face):
    if source.geom_type not in SPLINE_KINDS or not source.is_valid or source.length<=_TOL:
        raise ValueError('Choose a nondegenerate native spline for cylindrical Closest Point.')
    cylinder,_,full,_,_=cylindrical_rectangle(face)
    support=BRepAdaptor_Surface(face.wrapped,True)
    axes=NativeAxes.of(cylinder)
    spans=_convert_edge(source)
    if not 1<=len(spans)<=16:
        raise ValueError('Cylindrical spline Closest Point supports up to sixteen native spans.')
    native=tuple(RadialSplineSpan.from_native(span,axes) for span in spans)
    height=native[0].height
    if any(abs(span.height-height)>_TOL for span in native[1:]):
        raise ValueError('The complete spline must have one transverse axial height.')
    # The converter preserves traversal, including reversed edges and
    # periodic spline seams. Preserve that order in the final circle.
    first=native[0].position(0.)
    last=native[-1].position(1.)
    signs=set()
    sweeps=[]
    for span in native:
        sign,sweep=span.angular_certificate()
        if sign:
            signs.add(sign)
        sweeps.append(sweep)
    if len(signs)!=1:
        raise ValueError('The spline collapses or reverses its closest azimuth; divide the source first.')
    sign=next(iter(signs))
    sweep=math.fsum(sweeps)
    if source.is_closed:
        if not full or not math.isclose(sweep,sign*math.tau,abs_tol=1.e-8,rel_tol=0.):
            raise ValueError('The closed spline must have one continuous turn on a complete cylindrical side.')
        sweep=sign*math.tau
    elif not _TOL<abs(sweep)<math.tau-1.e-9:
        raise ValueError('The spline has no distinct projected endpoints or traverses more than one turn.')
    end_angle=math.atan2(last[1],last[0])
    start_angle=math.atan2(first[1],first[0])
    if abs(math.remainder(start_angle+sweep-end_angle,math.tau))>1.e-8:
        raise ValueError('The exact spline azimuth did not preserve its directed endpoints.')
    trace=RadialTrace(start_angle,sweep).on_cylinder(support.FirstUParameter(),support.LastUParameter(),full=full)
    z=min(support.LastVParameter(),max(support.FirstVParameter(),height))
    center=axes.center+axes.normal*z
    edge=_curve_arc(center,axes.x,axes.y,cylinder.Radius(),trace.start,trace.sweep,_TOL)
    return _verify_face(edge,face,_TOL)
