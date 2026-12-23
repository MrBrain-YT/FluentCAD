"""Finite, fold-free native polynomial surface charts for exact trim edits."""

from dataclasses import dataclass
import math

import numpy as np
from OCP.BRep import BRep_Tool
from OCP.Geom import Geom_BezierSurface, Geom_BSplineSurface
from OCP.Standard import Standard_Failure

_MAX_DEGREE = 8
_MAX_POLES = 48


@dataclass(frozen=True)
class PolynomialSurfaceChart:
    support: object
    domain: tuple
    poles: np.ndarray
    knots: tuple
    degrees: tuple
    origin: np.ndarray
    frame: np.ndarray
    derivative_bound: tuple

    def normalise(self,u,v):
        u0,u1,v0,v1=self.domain
        return (u-u0)/(u1-u0),(v-v0)/(v1-v0)

    def native_uv(self,u,v):
        u0,u1,v0,v1=self.domain
        return u0+(u1-u0)*u,v0+(v1-v0)*v


def _axis_knots(support,axis,degree,bounds):
    if isinstance(support,Geom_BezierSurface):
        return (0.,)*(degree+1)+(1.,)*(degree+1)
    count, knot, multiplicity = (
        (support.NbUKnots(),support.UKnot,support.UMultiplicity) if axis==0 else
        (support.NbVKnots(),support.VKnot,support.VMultiplicity))
    lo,hi = bounds
    values = tuple((knot(i)-lo)/(hi-lo) for i in range(1,count+1)
                   for _ in range(multiplicity(i)))
    if (values[:degree+1]!=(0.,)*(degree+1) or values[-degree-1:]!=(1.,)*(degree+1)
            or any(b-a<1.e-6 for a,b in zip(sorted(set(values)),sorted(set(values))[1:]))):
        raise ValueError('This trim edit needs a clamped finite polynomial support with separated knot stations.')
    return values


def _greville(knots,degree):
    return np.array([sum(knots[i+1:i+degree+1])/degree for i in range(len(knots)-degree-1)])


def _certify_projection(poles,knots,degrees):
    origin = poles[0,0]
    frame = np.column_stack((poles[-1,0]-origin,poles[0,-1]-origin))
    singular = np.linalg.svd(frame,compute_uv=False)
    if singular[-1]<.01 or singular[0]>10000. or singular[0]/singular[-1]>100.:
        raise ValueError('The finite polynomial support has a degenerate projection frame.')
    projected = (poles-origin)@np.linalg.pinv(frame).T
    grid = np.stack(np.meshgrid(*(_greville(k,d) for k,d in zip(knots,degrees,strict=True)),
                                indexing='ij'),axis=-1)
    offset = projected-grid
    bound = np.zeros(2)
    for axis,(stations,degree) in enumerate(zip(knots,degrees,strict=True)):
        gaps = np.array([stations[i+degree+1]-stations[i+1] for i in range(offset.shape[axis]-1)])
        if np.min(gaps)<=0.:
            raise ValueError('This trim edit needs a clamped finite polynomial support with separated knot stations.')
        broadcast = (-1,1,1) if axis==0 else (1,-1,1)
        derivatives = degree*np.diff(offset,axis=axis)/gaps.reshape(broadcast)
        bound += np.max(np.abs(derivatives),axis=(0,1))
    # The infinity-norm derivative bound applies over the entire native chart,
    # including the area outside the old trim. A contraction perturbation of
    # the identity is globally injective and cannot reverse orientation.
    if not np.all(np.isfinite(bound)) or np.max(bound)>.8:
        raise ValueError('The original finite spline support cannot be verified to stay fold-free.')
    if np.max(np.linalg.norm(poles-origin,axis=2))>16.*singular[0]:
        raise ValueError('The original finite spline support exceeds the reviewed spatial range.')
    return origin,frame,tuple(float(value) for value in bound)


def finite_polynomial_chart(face):
    try:
        support = BRep_Tool.Surface_s(face.wrapped)
        if (not isinstance(support,(Geom_BezierSurface,Geom_BSplineSurface))
                or support.IsURational() or support.IsVRational()
                or support.IsUPeriodic() or support.IsVPeriodic()):
            raise ValueError('Choose a finite nonrational Bézier or B-spline support.')
        domain = tuple(support.Bounds())
        du,dv = support.UDegree(),support.VDegree()
        nu,nv = support.NbUPoles(),support.NbVPoles()
        if (not all(math.isfinite(value) for value in domain)
                or min(domain[1]-domain[0],domain[3]-domain[2])<=1.e-9
                or not (1<=du<=_MAX_DEGREE and 1<=dv<=_MAX_DEGREE
                        and du<nu<=_MAX_POLES and dv<nv<=_MAX_POLES)):
            raise ValueError('The native polynomial spline exceeds the reviewed degree or pole limits.')
        knots = (_axis_knots(support,0,du,domain[:2]),_axis_knots(support,1,dv,domain[2:]))
        if (len(knots[0])-du-1,len(knots[1])-dv-1)!=(nu,nv):
            raise ValueError('The native polynomial spline knot and pole counts disagree.')
        poles = np.array([[support.Pole(i,j).Coord() for j in range(1,nv+1)] for i in range(1,nu+1)])
        if not np.all(np.isfinite(poles)):
            raise ValueError('The original finite spline control points must be finite.')
        origin,frame,bound = _certify_projection(poles,knots,(du,dv))
        return PolynomialSurfaceChart(support,domain,poles,knots,(du,dv),origin,frame,bound)
    except (Standard_Failure, np.linalg.LinAlgError) as error:
        raise ValueError('Could not certify the finite native polynomial support.') from error
