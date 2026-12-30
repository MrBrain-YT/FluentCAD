"""One real atomic half-seam edit; the other half and T vertex stay fixed.

The two original regular cubic charts receive exact shape-preserving knot
insertions followed by a compact C2 scalar displacement. A single B-spline
basis with support ending at the T split maps identically to the selected
short chart. This is a bounded local chart edit, not a general T-spline.
"""
from copy import deepcopy
from dataclasses import dataclass,replace
import math

import build123d as cad
from OCP.Standard import Standard_Failure
from scipy.interpolate import BSpline

from UI.model.form_plane import form_chart,insert_global_form_edge
from UI.model.form_mosaic_joint_edit import _endpoint_blend,_lift_delta,_verify_lifted_delta
from UI.model.form_t_junction import _native_spline,_side_curve,_curve_basis,_common_basis
from UI.model.form_t_junction_joint_edit import reviewed_t_junction

_REGULAR_KEYS=frozenset(('origin','span','spans','heights','offsets_uv','global_knots'))
_REJECT='The original Form T half seam cannot be changed in its exact regular cubic cages.'
_TOL=2.e-8


@dataclass(frozen=True,slots=True)
class THalfEdit:
    graph: object
    owners: tuple
    inserted_knots: tuple
    midpoint: tuple
    moved_midpoint: tuple


def _basis_recipe(split,half):
    short=(0.,)*4+(1./3.,2./3.)+(1.,)*4
    if half==0:
        long=(0.,)*4+(split/3.,2.*split/3.,split)+(1.,)*4
        indices=(2,2)
    else:
        span=1.-split
        long=(0.,)*4+(split,split+span/3.,split+2.*span/3.)+(1.,)*4
        indices=(4,3)
    coeff=[]
    for knots,index in zip((long,short),indices,strict=True):
        values=[0.]*(len(knots)-4);values[index]=1.
        coeff.append(tuple(values))
    factor=float(BSpline(short,coeff[1],3)(.5))
    if not math.isfinite(factor) or factor<=1.e-9:raise ValueError(_REJECT)
    return tuple((knots,tuple(x/factor for x in values)) for knots,values in zip((long,short),coeff,strict=True)),factor


def _refine_regular(source,axis,needed):
    if not source.parameters.keys() <= _REGULAR_KEYS:raise ValueError(_REJECT)
    args=deepcopy(source.parameters)
    original=form_chart(args)
    inserted=[]
    existing=original.u_knots if axis=='u' else original.v_knots
    for station in needed[4:-4]:
        if station in existing:continue
        # The existing helper rejects a near-coincident distinct knot or
        # more than 8 spans. Never snap to a different authored station.
        args=insert_global_form_edge(args,axis,station)
        inserted.append(station)
        current=form_chart(args)
        existing=current.u_knots if axis=='u' else current.v_knots
    refined=form_chart(args)
    # Verify exact original whole control net after the no-op basis change,
    # including the old nonplanar geometry and any authored UV offsets.
    first=tuple(_lift_delta(row,original.u_knots,refined.u_knots) for row in original.native_rows)
    expected=tuple(zip(*(_lift_delta(col,original.v_knots,refined.v_knots)
                        for col in zip(*first,strict=True)),strict=True))
    if (len(expected)!=len(refined.native_rows) or any(
            len(a)!=len(b) or any(math.dist(p,q)>1.e-8 for p,q in zip(a,b,strict=True))
            for a,b in zip(expected,refined.native_rows,strict=True))):raise ValueError(_REJECT)
    return args,refined,tuple(inserted)


def _half_replacement(source,side,recipe,delta):
    axis='v' if side.startswith('u') else 'u'
    basis,coeff=recipe
    args,refined,inserted=_refine_regular(source,axis,basis)
    u,v=refined.u_knots,refined.v_knots
    normal_knots,tangent_knots=(u,v) if side.startswith('u') else (v,u)
    normal=_endpoint_blend(side,normal_knots)
    tangent=tuple(pole[0] for pole in _lift_delta(tuple((value,) for value in coeff),basis,tangent_knots))
    weights_u,weights_v=(normal,tangent) if side.startswith('u') else (tangent,normal)
    heights=args['heights'];nu,nv=(value+3 for value in args['spans'])
    if len(weights_u)!=nu or len(weights_v)!=nv:raise ValueError(_REJECT)
    args['heights']=[height+delta*weights_u[i]*weights_v[j]
                     for j in range(nv) for i,height in enumerate(heights[j*nu:(j+1)*nu])]
    changed=form_chart(args)
    _verify_lifted_delta(refined,changed,u,v,heights,args['heights'])
    return replace(source,parameters=args),(source.id,axis,inserted)


def _native_point(surface,atom,station):
    return cad.Vector(*surface.Value(*atom.uv(station)).Coord())


def native_t_half_midpoint(body,review,half):
    """Actual midpoint in original long-side parameter, not half arclength."""
    if type(half) is not int or half not in (0,1) or tuple(body.source_ids)!=review.owners:
        raise ValueError(_REJECT)
    long,short=review.groups[half]
    first,second=body.source_faces[long.owner],body.source_faces[short.owner]
    edges=tuple(edge for edge in first.edges() if any(edge.is_same(other) for other in second.edges()))
    if len(edges)!=1:raise ValueError(_REJECT)
    point=_native_point(_native_spline(first),long,(long.lo+long.hi)*.5)
    if cad.Vertex(*point).distance_to(edges[0])>_TOL:raise ValueError(_REJECT)
    return point


def half_t_junction_candidate(graph,identity,half,delta):
    """Exact edit of one original short seam, reviewed midpoint displacement.

    Returned inserted_knots is the list of author-visible, shape-preserving
    basis changes. The incoming graph remains intact until explicit Apply.
    """
    if type(half) is not int or half not in (0,1):raise ValueError('Choose the first or second original Form T half seam.')
    if type(delta) not in (int,float) or not math.isfinite(delta) or not 1.e-9<abs(delta)<=10000.:
        raise ValueError('Enter a nonzero finite Form T half seam height change within 10000 mm.')
    try:
        step,review,t_vertex=reviewed_t_junction(graph,identity)
        recipes,factor=_basis_recipe(review.split,half)
        # A B-spline unit basis is at most 1; therefore the normalized
        # displacement bound is conservative everywhere, not a sampled max.
        if abs(delta)/factor>10000.:raise ValueError('The coupled Form T junction change exceeds the supported height range.')
        atoms=review.groups[half];selected=tuple(review.owners[atom.owner] for atom in atoms)
        replacements={};inserted=[]
        for atom,owner,recipe in zip(atoms,selected,recipes,strict=True):
            replacement,added=_half_replacement(graph.feature_step(owner),atom.side,recipe,float(delta))
            replacements[owner]=replacement;inserted.append(added)
        candidate=graph.replacing_many(replacements)
        if (candidate.feature_step(identity)!=step or identity not in candidate.results
                or candidate.blocked.keys()-graph.blocked.keys()
                or any(owner not in candidate.results for owner in replacements)
                or any(set(issues)-set(graph.link_issues.get(owner,{})) for owner,issues in candidate.link_issues.items())):
            raise ValueError('The coupled Form T junction edit would leave a dependent feature unavailable.')
        next_step,after,new_t=reviewed_t_junction(candidate,identity)
        if (next_step!=step or after.owners!=review.owners or after.groups!=review.groups
                or abs(after.split-review.split)>1.e-12 or (new_t.center()-t_vertex.center()).length>_TOL):
            raise ValueError(_REJECT)
        # Third original chart identity and recipe are untouched.
        remaining=review.owners[2 if half==0 else 1]
        if candidate.feature_step(remaining)!=graph.feature_step(remaining):raise ValueError(_REJECT)
        before_surfaces=tuple(_native_spline(face) for face in review.faces)
        after_surfaces=tuple(_native_spline(face) for face in after.faces)
        # The other half, the short-short seam, and all seven external
        # sides must retain the entire native spline curve, not just points.
        for index,group in enumerate(review.groups):
            if index==half:continue
            for atom in group:
                old=_curve_basis(_side_curve(before_surfaces[atom.owner],atom.side),atom.lo,atom.hi)
                new=_curve_basis(_side_curve(after_surfaces[atom.owner],atom.side),atom.lo,atom.hi)
                if not _common_basis(old,new):raise ValueError(_REJECT)
        first=graph.feature_step(review.owners[0]);support=graph.results[first.input_id] if first.input_id is not None else cad.Plane.XY
        old_points=tuple(_native_point(before_surfaces[a.owner],a,(a.lo+a.hi)*.5) for a in atoms)
        new_points=tuple(_native_point(after_surfaces[a.owner],a,(a.lo+a.hi)*.5) for a in atoms)
        if (any((p-q).length>_TOL for p,q in ((old_points[0],old_points[1]),(new_points[0],new_points[1])))
                or any((q-p-support.z_dir*float(delta)).length>_TOL for p,q in zip(old_points,new_points,strict=True))):
            raise ValueError('The actual Form T half seam did not move by the reviewed midpoint height.')
        return THalfEdit(candidate,selected,tuple(inserted),tuple(old_points[0]),tuple(new_points[0]))
    except Standard_Failure as error:
        raise ValueError(_REJECT) from error
