"""Coupled height change at an actual three-owner Form T vertex.

One polynomial is restricted to the two original short chart domains.
Exact knot insertion expresses it in every original coarse basis; no
long-edge split, local field, chart provenance or external boundary changes.
The operation preserves C0 incidence, not arbitrary T-spline smoothness.
"""
from copy import deepcopy
from dataclasses import replace
import math

import build123d as cad
from OCP.Standard import Standard_Failure

from UI.model.form_plane import form_chart
from UI.model.form_mosaic_joint_edit import (_editable_original,_endpoint_blend,
    _lift_polynomial,_verify_lifted_delta)
from UI.model.form_t_junction import (FORM_T_JUNCTION_KIND,review_t_sources,review_saved_t_junction,
    _native_spline,_side_curve,_curve_basis,_common_basis)

_EDIT_REJECT='Restore the reviewed original three-chart Form T junction before a coupled edit.'
_TOL=2.e-8


def native_t_junction_vertex(body):
    """The unique actual vertex shared by all three saved native faces."""
    if (getattr(body,'operation',None)!=FORM_T_JUNCTION_KIND or len(body.source_faces)!=3
            or len(body.source_ids)!=3 or len(set(body.source_ids))!=3):
        raise ValueError(_EDIT_REJECT)
    vertices=tuple(vertex for vertex in body.shell.vertices()
                   if all(sum(vertex.is_same(other) for other in face.vertices())==1
                          for face in body.source_faces))
    if len(vertices)!=1:raise ValueError(_EDIT_REJECT)
    return vertices[0]


def _polynomial_coefficients(split,lo,hi):
    """Cubic Bernstein representation of the restriction of f(t).

    f(t)=t(1-t)/(split(1-split)). Endpoint values and derivatives are
    taken on the long chart, then exactly transformed to short-chart t.
    """
    denominator=split*(1.-split)
    def value(t):return t*(1.-t)/denominator
    def derivative(t):return (1.-2.*t)/denominator
    width=hi-lo
    return (value(lo),value(lo)+width*derivative(lo)/3.,
            value(hi)-width*derivative(hi)/3.,value(hi))


def _joint_source_replacement(graph,owner,side,split,lo,hi,delta):
    source,u_knots,v_knots,chart=_editable_original(graph,owner)
    normal_knots,tangent_knots=(u_knots,v_knots) if side.startswith('u') else (v_knots,u_knots)
    normal=_endpoint_blend(side,normal_knots)
    tangent=_lift_polynomial(_polynomial_coefficients(split,lo,hi),tangent_knots)
    weights_u,weights_v=(normal,tangent) if side.startswith('u') else (tangent,normal)
    args=deepcopy(source.parameters)
    nu,nv=(value+3 for value in args['spans'])
    if len(weights_u)!=nu or len(weights_v)!=nv:raise ValueError(_EDIT_REJECT)
    heights=args['heights']
    args['heights']=[height+delta*weights_u[i]*weights_v[j]
                     for j in range(nv) for i,height in enumerate(heights[j*nu:(j+1)*nu])]
    if not all(map(math.isfinite,args['heights'])):raise ValueError(_EDIT_REJECT)
    changed=form_chart(args)
    _verify_lifted_delta(chart,changed,u_knots,v_knots,heights,args['heights'])
    return replace(source,parameters=args)


def reviewed_t_junction(graph,identity):
    """Revalidate the saved shell and original charts before allowing editing."""
    from UI.model.form_body_preflight import inspect_form_body
    step=graph.feature_step(identity)
    if (step is None or step.suppressed or step.kind!=FORM_T_JUNCTION_KIND
            or identity not in graph.results or identity in graph.blocked
            or graph.link_issues.get(identity)):
        raise ValueError(_EDIT_REJECT)
    review=review_t_sources(step.parameters,graph.features,graph.results)
    body,findings=review_saved_t_junction(step,graph.features,graph.results)
    if findings:raise ValueError(_EDIT_REJECT)
    for owner in review.owners:
        _editable_original(graph,owner)
        inspected=inspect_form_body(graph,owner)
        if not inspected.passed or owner in graph.blocked or graph.link_issues.get(owner):
            raise ValueError(_EDIT_REJECT)
    return step,review,native_t_junction_vertex(body)


def joint_t_junction_candidate(graph,identity,delta):
    """Prepare a separate replacement graph, or refuse without source changes."""
    if type(delta) not in (int,float) or not math.isfinite(delta) or not 1.e-9<abs(delta)<=10000.:
        raise ValueError('Enter a nonzero finite Form T junction height change within 10000 mm.')
    try:
        step,review,vertex=reviewed_t_junction(graph,identity)
        split=review.split
        # The bump may exceed one away from the split; bound its true maximum.
        if abs(delta)/(4.*split*(1.-split))>10000.:
            raise ValueError('The coupled Form T junction change exceeds the supported height range.')
        side=review.direction
        opposite=side[0]+('-' if side.endswith('+') else '+')
        roles=((side,0.,1.),(opposite,0.,split),(opposite,split,1.))
        replacements={owner:_joint_source_replacement(graph,owner,role,split,lo,hi,float(delta))
                      for owner,(role,lo,hi) in zip(review.owners,roles,strict=True)}
        candidate=graph.replacing_many(replacements)
        if (candidate.feature_step(identity)!=step or identity not in candidate.results
                or candidate.blocked.keys()-graph.blocked.keys()
                or any(owner not in candidate.results for owner in replacements)
                or any(set(issues)-set(graph.link_issues.get(owner,{})) for owner,issues in candidate.link_issues.items())):
            raise ValueError('The coupled Form T junction edit would leave a dependent feature unavailable.')
        next_step,after,new_vertex=reviewed_t_junction(candidate,identity)
        if next_step!=step or after.owners!=review.owners or after.groups!=review.groups or abs(after.split-split)>1.e-12:
            raise ValueError(_EDIT_REJECT)
        first=graph.feature_step(review.owners[0])
        support=graph.results[first.input_id] if first.input_id is not None else cad.Plane.XY
        expected=vertex.center()+support.z_dir*float(delta)
        if (new_vertex.center()-expected).length>_TOL:
            raise ValueError('The actual three-owner Form T vertex did not move by the reviewed height.')
        # Compare the complete actual polynomial of each exterior side, not
        # only its vertices. The saved shell copies have also been proven to
        # carry these same original supports and exact atomic boundaries.
        before=tuple(_native_spline(face) for face in review.faces)
        changed=tuple(_native_spline(face) for face in after.faces)
        for group in review.groups[3:]:
            atom,=group
            old=_curve_basis(_side_curve(before[atom.owner],atom.side),atom.lo,atom.hi)
            new=_curve_basis(_side_curve(changed[atom.owner],atom.side),atom.lo,atom.hi)
            if not _common_basis(old,new):raise ValueError(_EDIT_REJECT)
        return candidate
    except Standard_Failure as error:
        raise ValueError(_EDIT_REJECT) from error
