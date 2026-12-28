"""Certificate and face witness for graph-like rational tensor surfaces."""
from dataclasses import dataclass
from itertools import chain
import math

import build123d as cad
import numpy as np
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_IN,TopAbs_ON
from OCP.gp import gp_Dir,gp_Lin,gp_Pnt,gp_Vec

from UI.model.sketch_bezier_point_projection import _FACE_TOLERANCE,_LIMIT_MM,_UV_EDGE,_derivative,_elevate,_tensor_dot
from UI.model.sketch_planar_point_projection import native_datum_source_point
from UI.model.sketch_rational_bspline_point_projection import _hole_side


_MAX_DEFECT = .85


@dataclass(frozen=True)
class RayWitnessPolicy:
    certificate: str
    no_hit: str
    witness: str
    interior: str


@dataclass(frozen=True)
class RationalSurfaceRayFoot:
    point: cad.Vector
    uv: tuple[float, float]
    distance: float
    role: str


def _ray_frame(direction):
    try:
        axis = np.asarray(tuple(direction),dtype=float)
    except (TypeError,ValueError,OverflowError) as error:
        raise ValueError('Choose a finite nonzero projection direction.') from error
    if axis.shape!=(3,) or not np.isfinite(axis).all() or not .00000001<max(abs(axis))<=1.e12:
        raise ValueError('Choose a finite nonzero projection direction.')
    axis /= np.linalg.norm(axis)
    helper = np.eye(3)[np.argmin(abs(axis))]
    across = np.cross(axis,helper)
    across /= np.linalg.norm(across)
    return axis,np.stack((across,np.cross(axis,across)))


def _defect_bound(poles,weights,linear,anchor,scale,policy):
    # p(u,v) is expressed in the orthogonal plane and normalized by a
    # constant reference Jacobian. Compare (P'W-PW')/W² against I in
    # Bernstein coefficients. Positive denominators make each entry
    # a convex combination of the coefficient ratios.
    p = ((poles-anchor)@linear.T)*weights
    w2 = _tensor_dot(weights,weights)
    if not np.isfinite(w2).all() or np.min(w2)<=0.:
        raise ValueError(policy.certificate)
    defect = np.empty((2,2))
    for i in range(2):
        scalar = p[...,i:i+1]
        for j in range(2):
            n = (_tensor_dot(_derivative(scalar,j),weights)
                 - _tensor_dot(scalar,_derivative(weights,j)))*scale[j]
            elevated = _elevate(n,w2.shape)
            difference = elevated/w2-(1. if i==j else 0.)
            defect[i,j] = np.max(np.abs(difference))
    return float(np.linalg.norm(defect,ord='fro'))


def _certify_projection(chart,domain,frame,nets,policy):
    # Certify over the entire exterior rectangle, including the absent
    # interior holes, so a straight segment between any two UVs lies in
    # the certified domain. Integrating the derivative defect along it
    # proves the transverse projection cannot identify different points.
    first = next(nets,None)
    if first is None:
        raise ValueError(policy.certificate)
    bounds = first[0]
    p,du,dv = gp_Pnt(),gp_Vec(),gp_Vec()
    chart.D1(.5*(bounds[0]+bounds[1]),.5*(bounds[2]+bounds[3]),p,du,dv)
    whole_span = np.asarray((domain[1]-domain[0],domain[3]-domain[2]))
    derivative = np.column_stack((du.Coord(),dv.Coord()))*whole_span
    reference = frame @ derivative
    try:
        if np.linalg.cond(reference)>1.e4 or abs(np.linalg.det(reference))<1.e-10:
            raise ValueError(policy.certificate)
        linear = np.linalg.solve(reference,frame)
    except np.linalg.LinAlgError as error:
        raise ValueError(policy.certificate) from error
    if not np.isfinite(linear).all():
        raise ValueError(policy.certificate)
    anchor=np.asarray(p.Coord())
    for bounds,poles,weights in chain((first,),nets):
        factor = whole_span / np.asarray((bounds[1]-bounds[0],bounds[3]-bounds[2]))
        bound = _defect_bound(poles,weights,linear,anchor,factor,policy)
        if not math.isfinite(bound) or bound >= _MAX_DEFECT:
            raise ValueError(policy.certificate)


def _witness_hits(face,chart,domain,holes,start,axis,policy, *, outer_role=None):
    ray = gp_Lin(gp_Pnt(*start),gp_Dir(*axis))
    pick = IntCurvesFace_ShapeIntersector()
    pick.Load(face.wrapped,_FACE_TOLERANCE*.05)
    pick.Perform(ray,0.,4.*_LIMIT_MM)
    if not pick.IsDone():
        raise ValueError(policy.witness)
    found = []
    for i in range(1,pick.NbPnt()+1):
        u,v,dist = pick.UParameter(i),pick.VParameter(i),pick.WParameter(i)
        if (not all(map(math.isfinite,(u,v,dist))) or dist<=_FACE_TOLERANCE
                or pick.State(i) not in (TopAbs_IN,TopAbs_ON)
                or not domain[0]-_UV_EDGE<=u<=domain[1]+_UV_EDGE
                or not domain[2]-_UV_EDGE<=v<=domain[3]+_UV_EDGE):
            raise ValueError(policy.witness)
        if any(a+_UV_EDGE<u<b-_UV_EDGE and c+_UV_EDGE<v<d-_UV_EDGE for a,b,c,d in holes):
            raise ValueError(policy.witness)
        boundary_role = outer_role((u,v)) if outer_role is not None else ''
        if boundary_role is None:
            # The intersection library can classify a tiny extension of a
            # trim edge as ON; the signed material proof still rejects it.
            continue
        world = np.asarray(chart.Value(u,v).Coord())
        residual = np.linalg.norm(world-(start+dist*axis))
        if not math.isfinite(residual) or residual>_FACE_TOLERANCE*.1:
            raise ValueError(policy.witness)
        point = cad.Vector(*world)
        report = face.distance_to(cad.Vertex(*world))
        if not math.isfinite(report) or report>_FACE_TOLERANCE:
            raise ValueError(policy.witness)
        found.append((point,(u,v),dist,boundary_role))
    if not found:
        raise ValueError(policy.no_hit)
    point,uv,dist,boundary_role=found[0]
    for other,other_uv,other_dist,other_role in found[1:]:
        if (other_role!=boundary_role or (point-other).length>_FACE_TOLERANCE*.1
                or abs(dist-other_dist)>_FACE_TOLERANCE*.1
                or max(abs(a-b) for a,b in zip(uv,other_uv,strict=True))>_UV_EDGE):
            raise ValueError(policy.witness)
    def snap(value,candidates):
        return next((x for x in candidates if abs(value-x)<=_UV_EDGE),value)
    canonical=tuple(snap(value,sorted({*domain[2*i:2*i+2],*(q for hole in holes for q in hole[2*i:2*i+2])}))
                    for i,value in enumerate(uv))
    roles=[]
    for i,label in enumerate(('u','v')):
        value=canonical[i]
        low,high=domain[2*i:2*i+2]
        if value in (low,high):
            roles.append(label+('-min' if value==low else '-max'))
        elif (side:=next((edge for hole in holes if (edge:=_hole_side(hole,canonical,i))),None)):
            roles.append('opening-'+label+side)
    if boundary_role:
        roles.append(boundary_role)
    return RationalSurfaceRayFoot(point,uv,dist,'/'.join(roles) or policy.interior)


def certified_surface_ray(source,direction,face,chart,domain,holes,nets,policy, *, outer_role=None):
    if native_datum_source_point(source) is None or max(map(abs,source))>_LIMIT_MM:
        raise ValueError('Choose a finite standalone point for the spline projection.')
    try:
        axis,frame = _ray_frame(direction)
        _certify_projection(chart,domain,frame,iter(nets),policy)
        return _witness_hits(face,chart,domain,holes,np.asarray(tuple(source),dtype=float),axis,policy,
                             outer_role=outer_role)
    except Standard_Failure as error:
        raise ValueError(policy.witness) from error
