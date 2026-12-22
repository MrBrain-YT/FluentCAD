"""Exact common-knot cubic B-spline filling with native Form Plane boundary rails."""
from collections import Counter
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from scipy.interpolate import BSpline
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge,BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BSplineCurve,Geom_BSplineSurface
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TopoDS import TopoDS

from UI.model.form_shared_box import _knot_arrays
from UI.model.form_plane import FORM_PLANE_KIND,_greville
from UI.model.multi_rail_patch import (_point_chart,_point_constraints,_inverse,
                                      _checked_family,_TOL)
from UI.model.rail_patch import RAIL_PATCH_KIND,RAIL_SIDES,native_bezier_rail

_MAX_POLES=20
_MIN_KNOT_GAP=1.e-5


@dataclass(frozen=True)
class NativePatchRail:
    axis: int
    station: float
    heights: tuple
    knots: tuple
    native: object
    forward: bool


def native_spline_rail(body,side):
    from UI.model.surface_body import SurfaceBody,BEZIER_SURFACE_KIND

    if side not in RAIL_SIDES or not isinstance(body,SurfaceBody):
        raise ValueError('Choose a complete native boundary rail.')
    if body.operation==BEZIER_SURFACE_KIND:
        curve,edge=native_bezier_rail(body,side)
        return curve,edge,(0.,)*4+(1.,)*4
    if body.operation!=FORM_PLANE_KIND or body.face.inner_wires() or len(body.face.edges())!=4:
        raise ValueError('Choose a full boundary of a Bézier Surface or Form Plane.')
    surface=BRep_Tool.Surface_s(body.face.wrapped)
    if not isinstance(surface,Geom_BSplineSurface) or surface.IsUPeriodic() or surface.IsVPeriodic():
        raise ValueError('Choose a bounded nonperiodic Form Plane boundary.')
    axis,label=side.split()
    fixed=0. if label=='min' else 1.
    curve=surface.UIso(fixed) if axis=='U' else surface.VIso(fixed)
    if (not isinstance(curve,Geom_BSplineCurve) or curve.Degree()!=3 or curve.IsRational()
            or curve.IsPeriodic() or curve.NbPoles()>_MAX_POLES
            or abs(curve.FirstParameter())>_TOL or abs(curve.LastParameter()-1.)>_TOL):
        raise ValueError('Choose a bounded nonrational cubic B-spline rail.')
    knots=tuple(curve.Knot(i) for i in range(1,curve.NbKnots()+1) for _ in range(curve.Multiplicity(i)))
    if knots[:4]!=(0.,)*4 or knots[-4:]!=(1.,)*4 or len(knots)!=curve.NbPoles()+4:
        raise ValueError('Choose a clamped cubic Form Plane boundary.')
    builder=BRepBuilderAPI_MakeEdge(curve,0.,1.)
    if not builder.IsDone():
        raise ValueError('The selected native rail could not be evaluated.')
    edge=cad.Edge(builder.Edge())
    matches=[candidate for candidate in body.face.edges()
             if abs(candidate.length-edge.length)<=_TOL and all(
                 cad.Vertex(*curve.Value(t).Coord()).distance_to(candidate)<=_TOL
                 for t in (0.,.11,.29,.5,.75,.91,1.))]
    if len(matches)!=1:
        raise ValueError('The selected native Form Plane rail no longer matches the complete boundary.')
    return curve,edge,knots


def _native_chart(body,side,a,u,v,normal):
    curve,_,knots=native_spline_rail(body,side)
    frame=(u,v)
    coords=[]
    for i in range(1,curve.NbPoles()+1):
        p=cad.Vector(curve.Pole(i).Coord())-a
        coords.append((p.dot(u)/u.length**2,p.dot(v)/v.length**2,p.dot(normal)))
    matches=[]
    for axis in (0,1):
        forward=coords[-1][axis]>coords[0][axis]
        rows=coords if forward else coords[::-1]
        stations=knots if forward else tuple(1.-k for k in reversed(knots))
        along=_greville(stations)
        fraction=rows[0][1-axis]
        error=max(max(abs(p[axis]-s)*frame[axis].length,
                      abs(p[1-axis]-fraction)*frame[1-axis].length)
                  for p,s in zip(rows,along,strict=True))
        if (.12<=fraction<=.88 and error<=_TOL and
                max(abs(rows[0][2]),abs(rows[-1][2]))<=_TOL):
            heights=(0.,*(row[2] for row in rows[1:-1]),0.)
            matches.append(NativePatchRail(axis,fraction,heights,stations,curve,forward))
    if len(matches)!=1:
        raise ValueError('Native rails must have an affine straight projection across opposite edges and endpoints on the rim.')
    return matches[0]


def common_knots(running,station_count,point_count):
    counts=Counter({0.:4,1.:4})
    for rail in running:
        counts|=Counter(rail.knots)
    values=sorted(counts)
    if any(b-a<_MIN_KNOT_GAP for a,b in zip(values,values[1:])):
        raise ValueError('Native rail knot stations are too close to combine exactly.')
    # Add simple stations, only as needed for independent transverse
    # constraints. Existing source knots and multiplicities never change.
    minimum=station_count+point_count+2
    while sum(counts.values())-4<max(4,minimum):
        values=sorted(counts)
        left,right=max(zip(values,values[1:]),key=lambda pair:pair[1]-pair[0])
        counts[(left+right)/2.]=1
    if sum(counts.values())-4>_MAX_POLES:
        raise ValueError('Too many combined native rail knots. Simplify the source rail cages.')
    return tuple(value for value in sorted(counts) for _ in range(counts[value]))


def _refine_coefficients(rail,knots):
    original=BSpline(rail.knots,np.asarray(rail.heights),3,extrapolate=False)
    result=original
    target=Counter(knots)
    for value,count in (target-Counter(rail.knots)).items():
        result=result.insert_knot(value,m=count)
    if tuple(result.t)!=knots:
        raise ValueError('The common native knot basis could not be constructed exactly.')
    if max(abs(float(result(t)-original(t))) for t in np.linspace(0.,1.,41))>_TOL*.1:
        raise ValueError('Common-knot refinement changed a source rail.')
    return result.c


def _basis(knots):
    return BSpline(knots,np.eye(len(knots)-4),3,extrapolate=False)


def _net(horizontal,vertical,point_chart,limit):
    ku=common_knots(horizontal,len(vertical),len(point_chart))
    kv=common_knots(vertical,len(horizontal),len(point_chart))
    bu,bv=_basis(ku),_basis(kv)
    nu,nv=len(ku)-4,len(kv)-4
    u_matrix=np.array([bu(r.station)[1:-1] for r in vertical]).reshape(len(vertical),nu-2)
    v_matrix=np.array([bv(r.station)[1:-1] for r in horizontal]).reshape(len(horizontal),nv-2)
    values_u=np.array([_refine_coefficients(r,ku)[1:-1] for r in horizontal]).reshape(len(horizontal),nu-2)
    values_v=np.array([_refine_coefficients(r,kv)[1:-1] for r in vertical]).reshape(len(vertical),nv-2).T
    if len(horizontal) and len(vertical) and np.max(np.abs(values_u@u_matrix.T-v_matrix@values_v))>_TOL*.25:
        raise ValueError('Crossing rails disagree at an interior intersection.')
    interior=_inverse(v_matrix)@values_u
    if len(vertical):
        interior+=(values_v-interior@u_matrix.T)@_inverse(u_matrix).T
    interior=_point_constraints(interior,u_matrix,v_matrix,point_chart,3,3,basis_u=bu,basis_v=bv)
    if ((len(horizontal) and np.max(np.abs(v_matrix@interior-values_u))>_TOL*.25) or
            (len(vertical) and np.max(np.abs(interior@u_matrix.T-values_v))>_TOL*.25)):
        raise ValueError('The native rail interpolation could not be verified.')
    if not np.all(np.isfinite(interior)) or np.max(np.abs(interior))>limit:
        raise ValueError('The interior rails exceed the supported patch height range.')
    heights=np.zeros((nv,nu))
    heights[1:-1,1:-1]=interior
    return ku,kv,heights


def rectangular_native_rail_patch(boundary,sources,points=()):
    from UI.model.surface_body import SurfaceBody,rectangular_surface_edges

    outline=rectangular_surface_edges(boundary)
    a=outline[0].position_at(0.)
    u=outline[1].position_at(0.)-a
    v=outline[3].position_at(0.)-a
    normal=boundary.face.normal_at()
    limit=min(u.length,v.length)
    if limit<.01 or max(u.length,v.length)>10000.:
        raise ValueError('Rail Patch supports rectangular sides between 0.01 and 10,000 mm.')
    if not 1<=len(sources)<=8 or len(points)>4:
        raise ValueError('Choose one to eight native interior rails and up to four construction points.')
    rails=tuple(_native_chart(body,side,a,u,v,normal) for body,side in sources)
    point_chart=_point_chart(points,a,u,v,normal)
    if max([abs(h) for r in rails for h in r.heights]+[abs(p[2]) for p in point_chart])<=_TOL:
        raise ValueError('Choose at least one shaped rail above or below the rectangle.')
    horizontal=_checked_family(r for r in rails if r.axis==0)
    vertical=_checked_family(r for r in rails if r.axis==1)
    ku,kv,heights=_net(horizontal,vertical,point_chart,limit)
    gu,gv=_greville(ku),_greville(kv)
    poles=TColgp_Array2OfPnt(1,len(gu),1,len(gv))
    for j,y in enumerate(gv):
        for i,x in enumerate(gu):
            p=a+u*x+v*y+normal*float(heights[j,i])
            poles.SetValue(i+1,j+1,p.to_pnt())
    uk,um=_knot_arrays(ku)
    vk,vm=_knot_arrays(kv)
    support=Geom_BSplineSurface(poles,uk,vk,um,vm,3,3,False,False)
    maker=BRepBuilderAPI_MakeFace(support,0.,1.,0.,1.,_TOL)
    if not maker.IsDone():
        raise ValueError('Could not construct the common-knot native patch.')
    result=cad.Face(maker.Face())
    edges=tuple(result.edges())
    if (not result.is_valid or result.inner_wires() or not result.outer_wire().is_closed or len(edges)!=4
            or any(sum(abs(source.length-edge.length)<=_TOL and
                       all(cad.Vertex(*source.position_at(t)).distance_to(edge)<=_TOL
                           for t in (0.,.25,.5,.75,1.)) for edge in edges)!=1 for source in outline)):
        raise ValueError('The rectangular boundary could not be preserved.')
    for rail in rails:
        for t in (0.,.11,.29,.5,.71,.89,1.):
            uv=(t,rail.station) if rail.axis==0 else (rail.station,t)
            if support.Value(*uv).Distance(rail.native.Value(t if rail.forward else 1.-t))>_TOL:
                raise ValueError('The exact native interior rail could not be preserved.')
    for point,(x,y,_) in zip(points,point_chart,strict=True):
        if support.Value(x,y).Distance(point.to_pnt())>_TOL:
            raise ValueError('The exact interior point constraint could not be verified.')
    if result.normal_at(.5,.5).dot(normal)<0.:
        result=cad.Face(TopoDS.Face_s(result.wrapped.Reversed()))
    return SurfaceBody(result,RAIL_PATCH_KIND)
