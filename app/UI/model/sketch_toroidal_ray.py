"""First forward intersection on a regular ring torus and certified native trims."""
from dataclasses import dataclass
import math

import build123d as cad
from numpy.polynomial import polynomial as poly
from scipy.optimize import brentq
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.TopAbs import TopAbs_IN,TopAbs_ON
from OCP.gp import gp_Pnt2d

from UI.model.sketch_planar_point_projection import native_datum_source_point
from UI.model.sketch_rational_surface_ray import _ray_frame
from UI.model.sketch_toroidal_point_projection import toroidal_point_domain


_MAX_MM=100_000.
_FACE_TOLERANCE=2.e-7
_ROOT_WINDOW=1.125
_NO_HIT='The forward ray misses the retained toroidal face.'
_UNSTABLE='Could not isolate simple toroidal ray roots away from grazing contacts.'
_WITNESS='Could not verify the ray root on the original toroidal face.'


@dataclass(frozen=True)
class ToroidalRayFoot:
    point: cad.Vector
    distance: float
    role: str


def _roots_between(coefs,low,high):
    """Partition by real derivative roots, then bracket on monotone intervals.

    Endpoints are wider than the bounding sphere of the normalized torus.
    Indeterminate signs at a stationary point are rejected, not rounded to
    a double contact or mistaken for a pair of different ray hits.
    """
    degree=len(coefs)-1
    if not all(map(math.isfinite,coefs)) or abs(coefs[-1])<1.e-14:
        raise ValueError(_UNSTABLE)
    if degree==1:
        root=-coefs[0]/coefs[1]
        return (root,) if low<root<high else ()
    intervals=(low,*_roots_between(poly.polyder(coefs),low,high),high)
    values=tuple(float(poly.polyval(t,coefs)) for t in intervals)
    bound=sum(abs(c)*_ROOT_WINDOW**i for i,c in enumerate(coefs))
    eps=max(1.e-13,256.*math.ulp(max(1.,bound)))
    if any(not math.isfinite(v) or abs(v)<=eps for v in values):
        raise ValueError(_UNSTABLE)
    station=[]
    for a,b,y,z in zip(intervals[:-1],intervals[1:],values[:-1],values[1:],strict=True):
        if (y<0.)!=(z<0.):
            t=brentq(lambda x: float(poly.polyval(x,coefs)),a,b,xtol=2.e-14,maxiter=80)
            slope=abs(poly.polyval(t,poly.polyder(coefs)))
            if not math.isfinite(slope) or slope<1.e-8 or abs(poly.polyval(t,coefs))>eps:
                raise ValueError(_UNSTABLE)
            station.append(t)
    return tuple(station)


def _section_roots(nearest,vector,major,minor):
    # Shift t to the closest point on the line to the torus center and
    # scale by the outer radius. This avoids cancellation in the quartic
    # when the tool ray was authored far from a small part.
    norm=major+minor
    point=tuple(x/norm for x in nearest)
    if math.hypot(*point)>1.+1.e-10:
        return ()
    R,r=major/norm,minor/norm
    squares=tuple((p*p,2.*p*d,d*d) for p,d in zip(point,vector,strict=True))
    all_squares=tuple(math.fsum(column) for column in zip(*squares,strict=True))
    section=(all_squares[0]+R*R-r*r,*all_squares[1:])
    azimuth=tuple(-4.*R*R*(a+b) for a,b in zip(*squares[:2],strict=True))
    coefs=poly.polyadd(poly.polymul(section,section),azimuth)
    if len(coefs)!=5:
        raise ValueError(_UNSTABLE)
    return tuple(s*norm for s in _roots_between(coefs,-_ROOT_WINDOW,_ROOT_WINDOW))


def _in_angle(value,limits,full,eps,roles):
    low,high=limits
    offset=(value-low)%math.tau
    if full:
        return low+offset,None
    if min(offset,math.tau-offset)<=eps:
        return low,roles[0]
    if abs(offset-(high-low))<=eps:
        return high,roles[1]
    return (low+offset,None) if offset<high-low else (None,None)


def forward_toroidal_point(source,direction,face,*,expected=None):
    if native_datum_source_point(source) is None:
        raise ValueError('Choose a finite standalone point for the toroidal projection.')
    trim=toroidal_point_domain(face,expected=expected)
    unit=cad.Vector(*_ray_frame(direction)[0])
    offset=source-trim.center
    norm=max(1.,offset.length,trim.major+trim.minor,*map(abs,source),*map(abs,trim.center))
    if norm>_MAX_MM:
        raise ValueError('The selected point is outside the certified toroidal projection range.')
    position=trim.model.Position()
    frame=tuple(cad.Vector(f.Coord()) for f in (position.XDirection(),position.YDirection(),position.Direction()))
    base=-offset.dot(unit)
    nearest=offset+unit*base
    roots=_section_roots(tuple(nearest.dot(axis) for axis in frame),tuple(unit.dot(axis) for axis in frame),
                         trim.major,trim.minor)
    tolerance=max(1.e-10,128.*math.ulp(norm))
    eps=tolerance/min(trim.minor,trim.major-trim.minor)
    for root in roots:
        distance=base+root
        if distance<=tolerance:
            continue
        point=source+unit*distance
        delta=point-trim.center
        x,y,z=(delta.dot(axis) for axis in frame)
        u,azimuth=_in_angle(math.atan2(y,x),trim.bounds[:2],trim.full_u,eps,('first-azimuth','last-azimuth'))
        v,meridian=_in_angle(math.atan2(z,math.hypot(x,y)-trim.major),trim.bounds[2:],trim.full_v,eps,
                             ('first-tube-rim','last-tube-rim'))
        if u is None or v is None:
            continue
        native=trim.point(u,v)
        classifier=BRepClass_FaceClassifier(face.wrapped,gp_Pnt2d(u,v),eps)
        if ((point-native).length>_FACE_TOLERANCE*.1 or classifier.State() not in (TopAbs_IN,TopAbs_ON)):
            raise ValueError(_WITNESS)
        role='/'.join(label for label in (azimuth,meridian) if label) or 'torus-interior'
        return ToroidalRayFoot(point,distance,role)
    raise ValueError(_NO_HIT)


TOROIDAL_RAY_ARCHIVE = 810
TOROIDAL_RAY_MODES = (
    'along_torus_named_point','along_torus_datum_point',
    'along_trimmed_torus_named_point','along_trimmed_torus_datum_point',
    'along_axis_torus_named_point','along_axis_torus_datum_point',
    'along_axis_trimmed_torus_named_point','along_axis_trimmed_torus_datum_point',
)
