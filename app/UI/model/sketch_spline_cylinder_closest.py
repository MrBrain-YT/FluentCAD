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
SPLINE_CYLINDER_COVERAGE='closest_spline_cylinder_coverage'
SPLINE_CYLINDER_COVERAGE_ARCHIVE=626
SPLINE_SECTOR_COVERAGE='closest_spline_cylinder_sector_coverage'
SPLINE_SECTOR_COVERAGE_ARCHIVE=627
TRANSVERSE_SPLINE_CYLINDER_MODES=(SPLINE_CYLINDER_CLOSEST,SPLINE_CYLINDER_COVERAGE,SPLINE_SECTOR_COVERAGE)


class SplineAzimuthReversal(ValueError):
    """A certified radial trace changes direction without touching the axis."""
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

    def angular_steps(self):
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
        steps=[]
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
            steps.append(angle)
        return signs, tuple(steps)

    def angular_certificate(self):
        signs, steps = self.angular_steps()
        if len(signs)>1:
            raise SplineAzimuthReversal('The spline reverses its closest azimuth; divide the source into monotone arcs.')
        return (next(iter(signs)) if signs else 0),sum(steps)


def _native_transverse_spline(source,face):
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
    for left, right in zip(native, native[1:]):
        if np.linalg.norm(left.position(1.) - right.position(0.)) > _TOL:
            raise ValueError('The transverse spline does not have connected native spans.')
    return cylinder, full, support, axes, native, height


def closest_spline_on_cylinder(source,face):
    cylinder, full, support, axes, native, height = _native_transverse_spline(source, face)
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
    if len(signs)>1:
        raise SplineAzimuthReversal('The spline reverses its closest azimuth; divide the source into monotone arcs.')
    if not signs:
        raise ValueError('The spline collapses in its closest azimuth.')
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


def closest_spline_coverage_on_cylinder(source, face, *, sector=False):
    """Return the exact nearest image once, without overlapping retraced edges.

    Between angular extrema the radial trace is monotone. Unwrapped, the
    continuous image is an interval including both its minimum and maximum.
    If this interval spans a turn, the nearest image is one complete circle.
    """
    cylinder, full, support, axes, native, height = _native_transverse_spline(source, face)
    if sector and full:
        raise ValueError('Choose a cylindrical sector for the saved finite spline projection.')
    if not sector and not full:
        raise ValueError('A retraced spline image requires a complete cylindrical side.')
    first = native[0].position(0.)
    start = math.atan2(first[1], first[0])
    turn = low = high = 0.
    for span in native:
        _, steps = span.angular_steps()
        for advance in steps:
            turn += advance
            low, high = min(low, turn), max(high, turn)
    last = native[-1].position(1.)
    if abs(math.remainder(start + turn - math.atan2(last[1], last[0]), math.tau)) > 1.e-8:
        raise ValueError('The exact spline coverage did not preserve its continuous azimuth.')
    width = high - low
    if width <= 1.e-10:
        raise ValueError('The spline collapses in its closest azimuth.')
    if math.isclose(width, math.tau, rel_tol=0., abs_tol=1.e-9):
        if not (source.is_closed and abs(turn) > math.pi):
            raise ValueError('The retraced spline is too close to a complete turn to represent exactly.')
        width = math.tau
    phase = start + low
    if sector:
        if width >= math.tau:
            raise ValueError('The spline spans the ambiguous nearest boundary of the cylindrical sector.')
        trace = RadialTrace(phase, width).on_cylinder(
            support.FirstUParameter(), support.LastUParameter(), full=False)
        phase, width = trace.start, trace.sweep
        if width <= 1.e-10:
            raise ValueError('The closest spline image collapses at the cylindrical sector boundary.')
    elif width >= math.tau:
        width, phase = math.tau, 0.
    z = min(support.LastVParameter(), max(support.FirstVParameter(), height))
    center = axes.center + axes.normal * z
    result = _curve_arc(center, axes.x, axes.y, cylinder.Radius(), phase, width, _TOL)
    return _verify_face(result, face, _TOL)
