"""Conservative exact hit testing for the explicitly armed Form Bridge side."""
from dataclasses import dataclass
import math

import numpy as np
from OCP.BRep import BRep_Tool
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from OCP.Standard import Standard_Failure
from OCP.gp import gp_Dir, gp_Lin, gp_Pnt
from scipy.optimize import minimize_scalar

from UI.model.form_bridge_seams import _native_iso
from UI.model.native_surface_selection import native_faces

_CLICK_RADIUS = 7.
_AMBIGUITY_PX = 1.5
_DEPTH_TOLERANCE = 2.e-5


@dataclass(frozen=True)
class BridgeBoundaryHit:
    source_id: str
    native_side: str
    parameter: float
    world: tuple
    pixels: float


def _screen_distance(project, curve, cursor, t):
    screen=project(curve.Value(float(t)).Coord())
    return float(np.linalg.norm(screen[:2]-cursor)) if screen is not None else math.inf


def _locate_visible_span(project, curve, cursor):
    stations=np.linspace(0.,1.,97)
    measurements=[_screen_distance(project,curve,cursor,t) for t in stations]
    if min(measurements[0],measurements[-1])<=_CLICK_RADIUS:
        return None  # The corner belongs to two possible boundary directions.
    lows=[i for i in range(1,len(stations)-1)
          if measurements[i]<=min(measurements[i-1],measurements[i+1]) and measurements[i]<math.inf]
    if len(lows)>12:
        return None  # Edge-on or uncertain projection.
    exact=[]
    for i in lows:
        best=minimize_scalar(lambda t:_screen_distance(project,curve,cursor,t),
                             bounds=(stations[i-1],stations[i+1]),method='bounded',
                             options={'xatol':1.e-10})
        if best.success and best.fun<=_CLICK_RADIUS:
            exact.append((float(best.fun),float(best.x)))
    exact.sort()
    if not exact:
        return None
    distance,t=exact[0]
    if not .015<t<.985 or any(delta<=distance+_AMBIGUITY_PX and abs(alt-t)>.025 for delta,alt in exact[1:]):
        return None
    return distance,t


def _visible_owner(hit, source_bodies, project, ray_at):
    screen=project(hit.world)
    ray=ray_at(screen[:2]) if screen is not None else None
    if ray is None:
        return False
    start,direction=ray
    offset=np.asarray(hit.world)-start
    distance=float(np.dot(offset,direction))
    if distance<=0. or np.linalg.norm(offset-distance*direction)>_DEPTH_TOLERANCE:
        return False
    line=gp_Lin(gp_Pnt(*start),gp_Dir(*direction))
    matching=[]
    try:
        for identity,body in source_bodies:
            for face in native_faces(body):
                detector=IntCurvesFace_ShapeIntersector()
                detector.Load(face.wrapped,1.e-7)
                detector.Perform(line,0.,distance+_DEPTH_TOLERANCE)
                if not detector.IsDone():
                    return False
                for index in range(1,detector.NbPnt()+1):
                    depth=detector.WParameter(index)
                    if depth<distance-_DEPTH_TOLERANCE:
                        return False
                    if abs(depth-distance)<=_DEPTH_TOLERANCE:
                        matching.append(identity)
    except (ValueError,RuntimeError,Standard_Failure):
        return False
    return set(matching)=={hit.source_id}


def pick_form_bridge_boundary(eligible, displayed, axis, side, cursor, *, project, ray_at):
    """Match one exact owner. Never prefer an arbitrary nearest or hidden edge."""
    if axis not in ('u','v') or side not in ('start','end') or not eligible or len(displayed)>24:
        return None
    cursor=np.asarray(cursor,dtype=float)
    if cursor.shape!=(2,) or not np.isfinite(cursor).all():
        return None
    owners=dict(displayed)
    if len(owners)!=len(displayed) or len(eligible)!=len(set(eligible)):
        return None
    boundary=1. if side=='start' else 0.
    label=('+' if boundary else '−')+axis.upper()
    hits=[]
    try:
        for identity in eligible:
            if identity not in owners:
                continue
            surface=BRep_Tool.Surface_s(owners[identity].face.wrapped)
            native=_native_iso(surface,axis,boundary)
            match=_locate_visible_span(project,native,cursor)
            if match is None:
                continue
            pixels,t=match
            hits.append(BridgeBoundaryHit(identity,label,t,tuple(native.Value(t).Coord()),pixels))
    except (AttributeError,ValueError,RuntimeError,Standard_Failure):
        return None
    hits.sort(key=lambda hit:hit.pixels)
    if not hits or len(hits)>1 and hits[1].pixels<=hits[0].pixels+_AMBIGUITY_PX:
        return None
    hit=hits[0]
    return hit if _visible_owner(hit,displayed,project,ray_at) else None
