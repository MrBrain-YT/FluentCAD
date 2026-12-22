"""Exact rectangular native tensor surface through compatible cubic rail families."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BezierSurface
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TopoDS import TopoDS

from UI.model.rail_patch import RAIL_PATCH_KIND,RAIL_SIDES,native_bezier_rail

MULTI_RAILS='rails'
MULTI_RAIL_PATCH_ARCHIVE=351
RAIL_POINTS='rail_points'
RAIL_POINT_PATCH_ARCHIVE=352
NATIVE_RAILS='native_rails'
NATIVE_RAIL_PATCH_ARCHIVE=353
_MAX_RAILS=8
_MAX_DIRECTION=4
_TOL=1.e-7


def multi_rail_arguments(args):
    if not isinstance(args,dict) or set(args)-{RAIL_POINTS,NATIVE_RAILS}!={MULTI_RAILS} or not isinstance(raw:=args[MULTI_RAILS],(tuple,list)):
        raise ValueError('Choose two to eight distinct earlier cubic rails.')
    if NATIVE_RAILS in args and args[NATIVE_RAILS] is not True:
        raise ValueError('Invalid native spline rail settings.')
    minimum=1 if RAIL_POINTS in args or NATIVE_RAILS in args else 2
    if not minimum<=len(raw)<=_MAX_RAILS:
        raise ValueError('Choose the required number of distinct earlier cubic rails.')
    output=[]
    for entry in raw:
        if (not isinstance(entry,(tuple,list)) or len(entry)!=2 or not isinstance(entry[0],str)
                or not 1<=len(entry[0])<=128 or entry[1] not in RAIL_SIDES):
            raise ValueError('Choose a previously authored Bézier boundary rail.')
        output.append(tuple(entry))
    if len(set(output))!=len(output):
        raise ValueError('Choose two to eight distinct earlier cubic rails.')
    return tuple(output)


def rail_point_arguments(args):
    if RAIL_POINTS not in args:
        return ()
    raw=args[RAIL_POINTS]
    if (not isinstance(raw,(list,tuple)) or not 1<=len(raw)<=4 or
            any(not isinstance(identity,str) or not 1<=len(identity)<=128 for identity in raw) or
            len(set(raw))!=len(raw)):
        raise ValueError('Choose one to four distinct interior construction points.')
    return tuple(raw)


@dataclass(frozen=True)
class PatchRail:
    axis: int
    station: float
    heights: tuple
    native: object
    forward: bool


def _rail_chart(body,side,origin,u,v,normal):
    curve,_=native_bezier_rail(body,side)
    frame=(u,v)
    coords=[]
    for i in range(1,5):
        d=cad.Vector(curve.Pole(i).Coord())-origin
        coords.append((d.dot(u)/u.length**2,d.dot(v)/v.length**2,d.dot(normal)))
    matches=[]
    for axis in (0,1):
        forward=coords[-1][axis]>coords[0][axis]
        data=coords if forward else coords[::-1]
        station=data[0][1-axis]
        error=max(max(abs(p[axis]-j/3.)*frame[axis].length,
                      abs(p[1-axis]-station)*frame[1-axis].length)
                  for j,p in enumerate(data))
        heights=(0.,data[1][2],data[2][2],0.)
        if (.12<=station<=.88 and error<=_TOL and
                max(abs(data[0][2]),abs(data[-1][2]))<=_TOL):
            matches.append(PatchRail(axis,station,heights,curve,forward))
    if len(matches)!=1:
        raise ValueError('Each rail must span opposite edges with a straight projection and endpoints on the rectangle.')
    return matches[0]


def _bernstein(n,t):
    return np.array([math.comb(n,i)*t**i*(1.-t)**(n-i) for i in range(n+1)])


def _elevate(values,degree):
    values=np.asarray(values,dtype=float)
    while len(values)<degree+1:
        n=len(values)
        values=np.concatenate((values[:1],[(i/n)*values[i-1]+(1-i/n)*values[i]
                                           for i in range(1,n)],values[-1:]))
    return values


def _checked_family(rails):
    ordered=tuple(sorted(rails,key=lambda r:r.station))
    if len(ordered)>_MAX_DIRECTION:
        raise ValueError('Use at most four rails in each parameter direction.')
    if any(b.station-a.station<.08 for a,b in zip(ordered,ordered[1:])):
        raise ValueError('Parallel interior rails must be separated by at least 8% of the rectangle side.')
    return ordered


def _interpolation_matrix(rails,degree):
    return np.array([_bernstein(degree,r.station)[1:-1] for r in rails],dtype=float).reshape((len(rails),degree-1))


def _inverse(matrix):
    if not len(matrix):
        return np.zeros((matrix.shape[1],0))
    if np.linalg.cond(matrix)>1.e4:
        raise ValueError('The selected rail stations are too close for a stable exact patch.')
    return np.linalg.pinv(matrix,rcond=1.e-12)


def _nullspace(matrix):
    if not len(matrix):
        return np.eye(matrix.shape[1])
    _,_,vectors=np.linalg.svd(matrix,full_matrices=True)
    return vectors[len(matrix):].T


def _point_constraints(interior,bu,bv,points,du,dv,*,basis_u=None,basis_v=None):
    if not points:
        return interior
    # A tensor product of the two nullspaces vanishes identically along
    # every existing rail. Thus point constraints cannot distort a rail.
    nu,nv=_nullspace(bu),_nullspace(bv)
    basis_u=basis_u or (lambda t:_bernstein(du,t))
    basis_v=basis_v or (lambda t:_bernstein(dv,t))
    rows=[]
    values=[]
    for u,v,h in points:
        pu,pv=basis_u(u)[1:-1],basis_v(v)[1:-1]
        delta=h-float(pv@interior@pu)
        basis=np.outer(pv@nv,pu@nu).ravel()
        if np.linalg.norm(basis)<1.e-10:
            if abs(delta)>_TOL*.25:
                raise ValueError('A construction point disagrees with a rail at its projected station.')
            continue
        rows.append(basis)
        values.append(delta)
    if not rows:
        return interior
    matrix=np.asarray(rows)
    singular=np.linalg.svd(matrix,compute_uv=False)
    if (singular[-1]<1.e-9 or singular[0]/singular[-1]>1.e5):
        raise ValueError('The construction points cannot be independently constrained without changing the rails.')
    coefficients=np.linalg.pinv(matrix,rcond=1.e-12)@np.asarray(values)
    correction=nv@coefficients.reshape((nv.shape[1],nu.shape[1]))@nu.T
    result=interior+correction
    for u,v,h in points:
        pu,pv=basis_u(u)[1:-1],basis_v(v)[1:-1]
        if abs(float(pv@result@pu)-h)>_TOL*.25:
            raise ValueError('The exact interior point constraint could not be verified.')
    return result


def _height_net(u_family,v_family,limit,points=()):
    # U-running rails constrain rows at constant V; V-running rails
    # constrain columns at constant U. Both families share one tensor net.
    du=max(3,len(v_family)+1+len(points))
    dv=max(3,len(u_family)+1+len(points))
    bu=_interpolation_matrix(v_family,du)
    bv=_interpolation_matrix(u_family,dv)
    target_u=np.array([_elevate(r.heights,du)[1:-1] for r in u_family]).reshape((len(u_family),du-1))
    target_v=np.array([_elevate(r.heights,dv)[1:-1] for r in v_family]).reshape((len(v_family),dv-1)).T
    # The crossing constraint is equality of the actual cubic heights at
    # every common projected intersection. Never silently average rails.
    if len(u_family) and len(v_family):
        if np.max(np.abs(target_u@bu.T-bv@target_v))>_TOL*.25:
            raise ValueError('Crossing rails disagree at an interior intersection.')
    # Minimum-norm solution for the first family, then a correction in
    # its nullspace. Compatibility guarantees the second residual lies in
    # that nullspace. Verify every Bernstein coefficient independently.
    interior=_inverse(bv)@target_u
    if len(v_family):
        residual=target_v-interior@bu.T
        interior+=residual@_inverse(bu).T
    interior=_point_constraints(interior,bu,bv,points,du,dv)
    if ((len(u_family) and np.max(np.abs(bv@interior-target_u))>_TOL*.25) or
            (len(v_family) and np.max(np.abs(interior@bu.T-target_v))>_TOL*.25)):
        raise ValueError('The native rail interpolation could not be verified.')
    if not np.all(np.isfinite(interior)) or np.max(np.abs(interior))>limit:
        raise ValueError('The interior rails exceed the supported patch height range.')
    heights=np.zeros((dv+1,du+1))
    heights[1:-1,1:-1]=interior
    return heights


def _point_chart(points,a,u,v,normal):
    chart=[]
    for point in points:
        if not isinstance(point,cad.Vector) or not all(math.isfinite(value) for value in tuple(point)):
            raise ValueError('Choose valid construction points for Patch.')
        delta=point-a
        x,y,h=delta.dot(u)/u.length**2,delta.dot(v)/v.length**2,delta.dot(normal)
        if not (.1<=x<=.9 and .1<=y<=.9):
            raise ValueError('Construction points must project inside the middle 80% of the rectangle.')
        if any(math.hypot(x-old_x,y-old_y)<.075 for old_x,old_y,_ in chart):
            raise ValueError('Interior construction point projections must be separated by at least 7.5%.')
        chart.append((x,y,h))
    return tuple(chart)


def rectangular_multi_rail_patch(boundary,sources,points=()):
    from UI.model.surface_body import SurfaceBody,rectangular_surface_edges

    outline=rectangular_surface_edges(boundary)
    a=outline[0].position_at(0.)
    u=outline[1].position_at(0.)-a
    v=outline[3].position_at(0.)-a
    normal=boundary.face.normal_at()
    limit=min(u.length,v.length)
    if limit<.01 or max(u.length,v.length)>10000.:
        raise ValueError('Rail Patch supports rectangular sides between 0.01 and 10,000 mm.')
    if not (1 if points else 2)<=len(sources)<=_MAX_RAILS or len(points)>4:
        raise ValueError('Choose the required number of distinct earlier cubic rails.')
    rails=tuple(_rail_chart(body,side,a,u,v,normal) for body,side in sources)
    point_chart=_point_chart(points,a,u,v,normal)
    if max([abs(h) for r in rails for h in r.heights]+[abs(p[2]) for p in point_chart])<=_TOL:
        raise ValueError('Choose at least one shaped rail above or below the rectangle.')
    horizontal=_checked_family(r for r in rails if r.axis==0)
    vertical=_checked_family(r for r in rails if r.axis==1)
    heights=_height_net(horizontal,vertical,limit,point_chart)
    nv,nu=heights.shape
    poles=TColgp_Array2OfPnt(1,nu,1,nv)
    for j in range(nv):
        for i in range(nu):
            p=a+u*(i/(nu-1))+v*(j/(nv-1))+normal*float(heights[j,i])
            poles.SetValue(i+1,j+1,p.to_pnt())
    support=Geom_BezierSurface(poles)
    maker=BRepBuilderAPI_MakeFace(support,0.,1.,0.,1.,_TOL)
    if not maker.IsDone():
        raise ValueError('The interior rails did not produce a valid native patch.')
    result=cad.Face(maker.Face())
    edges=tuple(result.edges())
    if (not result.is_valid or result.inner_wires() or not result.outer_wire().is_closed or len(edges)!=4
            or any(sum(abs(source.length-edge.length)<=_TOL and
                       all(cad.Vertex(*source.position_at(t)).distance_to(edge)<=_TOL
                           for t in (0.,.25,.5,.75,1.)) for edge in edges)!=1 for source in outline)):
        raise ValueError('The rectangular boundary could not be preserved.')
    for rail in rails:
        for t in (0.,.125,.25,.5,.75,.875,1.):
            uv=(t,rail.station) if rail.axis==0 else (rail.station,t)
            if support.Value(*uv).Distance(rail.native.Value(t if rail.forward else 1.-t))>_TOL:
                raise ValueError('The exact native interior rail could not be preserved.')
    for point,(x,y,_) in zip(points,point_chart,strict=True):
        if support.Value(x,y).Distance(point.to_pnt())>_TOL:
            raise ValueError('The exact interior point constraint could not be verified.')
    if result.normal_at(.5,.5).dot(normal)<0.:
        result=cad.Face(TopoDS.Face_s(result.wrapped.Reversed()))
    return SurfaceBody(result,RAIL_PATCH_KIND)
