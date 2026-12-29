"""Oriented source boundaries for an already checked native Form Bridge."""
from dataclasses import dataclass
import math

import numpy as np
from OCP.BRep import BRep_Tool
from OCP.Geom import Geom_BSplineCurve
from OCP.gp import gp_Pnt, gp_Vec


@dataclass(frozen=True)
class FormBridgeSeam:
    source_id: str
    native_side: str
    samples: tuple
    # Arrow tip and two wing points. The shaft ends at the tip in
    # increasing transverse parameter order, regardless of which body.
    arrow: tuple


def _native_iso(surface, axis, at):
    curve = surface.UIso(at) if axis=='u' else surface.VIso(at)
    if (not isinstance(curve,Geom_BSplineCurve) or curve.IsRational() or curve.Degree()!=3
            or not math.isclose(curve.FirstParameter(),0.,abs_tol=1.e-12)
            or not math.isclose(curve.LastParameter(),1.,abs_tol=1.e-12)):
        raise ValueError('Form Bridge requires a complete native cubic source boundary.')
    return curve


def _seam_parameters(old, new):
    # Both curves are polynomial cubic on every interval of this union.
    # Four distinct evaluations on each interval test correspondence,
    # including a reversed or shifted transverse parameterization.
    breaks=sorted({curve.Knot(i) for curve in (old,new) for i in range(1,curve.NbKnots()+1)})
    for a,b in zip(breaks,breaks[1:]):
        yield from (a+(b-a)*t for t in (0.,.23,.54,.81))
    yield breaks[-1]


def _edge_samples(curve):
    # Include source knot boundaries in addition to the display tessellation.
    parameters=sorted(set(np.linspace(0.,1.,65))|
                      {curve.Knot(i) for i in range(1,curve.NbKnots()+1)})
    return tuple(tuple(curve.Value(float(t)).Coord()) for t in parameters)


def _smooth_arrow_station(curve, bridge_curve, preferred=.61):
    breaks = sorted({item.Knot(i) for item in (curve, bridge_curve) for i in range(1, item.NbKnots()+1)})
    gap = 1.e-7
    if any(a + gap < preferred < b - gap for a, b in zip(breaks, breaks[1:])):
        return preferred
    interiors = [(a + b) * .5 for a, b in zip(breaks, breaks[1:]) if b - a > 2. * gap]
    if not interiors:
        raise ValueError('The Bridge seam has no definite transverse direction.')
    return min(interiors, key=lambda inside: (abs(inside-preferred), inside))


def _direction_arrow(curve, bridge_curve, bridge_surface, axis, bridge_at, samples):
    t=_smooth_arrow_station(curve, bridge_curve)
    uv=(bridge_at,t) if axis=='u' else (t,bridge_at)
    position,du,dv=gp_Pnt(),gp_Vec(),gp_Vec()
    bridge_surface.D1(*uv,position,du,dv)
    cross,into=(dv,du) if axis=='u' else (du,dv)
    tangent=np.asarray(cross.Coord(),dtype=float)
    normal=np.asarray(into.Coord(),dtype=float)
    if bridge_at:
        normal=-normal
    norm=np.linalg.norm(tangent)
    if not math.isfinite(norm) or norm<=1.e-10:
        raise ValueError('The Bridge seam has no definite transverse direction.')
    tangent/=norm
    normal-=np.dot(normal,tangent)*tangent
    length=np.linalg.norm(normal)
    if not math.isfinite(length) or length<=1.e-10:
        raise ValueError('The Bridge seam has no definite inward direction.')
    normal/=length
    total=float(np.linalg.norm(np.diff(samples,axis=0),axis=1).sum())
    size=min(total*.065,12.)
    if not math.isfinite(size) or size<=1.e-8:
        raise ValueError('The Bridge seam is too short to show a direction.')
    tip=np.asarray(curve.Value(t).Coord())
    heel=tip-size*tangent
    return tuple(map(tuple,(tip,heel+normal*size*.42,heel-normal*size*.42)))


def reviewed_form_bridge_seams(body, source_ids, source_bodies, axis):
    """Prove and draw only the two source boundary identities used by the builder."""
    if axis not in ('u','v') or len(source_ids)!=2 or len(set(source_ids))!=2 or len(source_bodies)!=2:
        raise ValueError('Choose two different Form Planes for the bridge.')
    bridge=BRep_Tool.Surface_s(body.face.wrapped)
    seams=[]
    for source_id,source,source_at,bridge_at in zip(source_ids,source_bodies,(1.,0.),(0.,1.),strict=True):
        native=BRep_Tool.Surface_s(source.face.wrapped)
        curve=_native_iso(native,axis,source_at)
        target=_native_iso(bridge,axis,bridge_at)
        if any(curve.Value(t).Distance(target.Value(t))>2.e-7 for t in _seam_parameters(curve,target)):
            raise ValueError('The Bridge no longer matches the complete selected source boundary.')
        samples=_edge_samples(curve)
        arrow=_direction_arrow(curve,target,bridge,axis,bridge_at,samples)
        side=('+' if source_at else '−')+axis.upper()
        seams.append(FormBridgeSeam(source_id,side,samples,arrow))
    return tuple(seams)
