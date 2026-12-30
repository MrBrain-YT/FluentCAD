"""Atomic coupled height edits on the actual original charts of a Form mosaic.

This supports cubic tensor cages and explicitly additive local refinement fields. A shared
edge receives one identical endpoint-zero polynomial on both incident
charts. A common vertex receives identical tensor-product endpoint blends
on every incident chart. Exact knot insertion expresses the polynomial in
each *original* coarse basis; verify the exact lifted native control-net change
without modifying an authored local field. No fitting, densifying, baking or shadow surface.
"""
from bisect import bisect_right
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass,replace
import math

from UI.model.form_plane import FORM_PLANE_KIND,form_chart,_insert_row,_knots
from UI.model.form_plane_mosaic import (FORM_MOSAIC_KIND,mosaic_tiles,review_saved_mosaic,_roles)


_REGULAR_KEYS=frozenset(('origin','span','spans','heights','offsets_uv','global_knots','weighted_uv_metric'))
_ADDITIVE_FIELDS=frozenset(('local_row','local_column','local_cross','local_lattice'))
_SUPPORTED_KEYS=_REGULAR_KEYS|_ADDITIVE_FIELDS


@dataclass(frozen=True,slots=True)
class MosaicJoint:
    kind: str
    owners: tuple  # (original feature ID, (native side or two native sides))

    @property
    def key(self):
        owner,sides=self.owners[0]
        return self.kind,owner,sides


def _mosaic_step(graph,identity):
    step=graph.feature_step(identity)
    if step is None or step.suppressed or step.kind!=FORM_MOSAIC_KIND or identity not in graph.results:
        raise ValueError('Choose an active finished Form mosaic for a coupled edit.')
    return step


def _editable_original(graph,owner):
    source=graph.feature_step(owner)
    if (source is None or source.kind!=FORM_PLANE_KIND or source.suppressed or owner not in graph.results
            or not source.parameters.keys() <= _SUPPORTED_KEYS
            or len(_ADDITIVE_FIELDS & source.parameters.keys())>1):
        raise ValueError('Joint mosaic editing requires supported original regular or additive local cages; unsupported refinements are not baked.')
    chart=form_chart(source.parameters)
    nu,nv=(value+3 for value in source.parameters['spans'])
    if len(source.parameters['heights'])!=nu*nv:
        raise ValueError('The original mosaic cage does not retain its authored coarse control basis.')
    if _ADDITIVE_FIELDS & source.parameters.keys():
        # These fields use the original uniform cubic bases. The full chart
        # has already passed its own (possibly weighted) XY proof; do not
        # demand a separate projection proof of an unshown coarse substitute.
        if 'global_knots' in source.parameters:
            raise ValueError('The original mosaic additive refinement has an unsupported coarse basis.')
        u,v=(_knots(value) for value in source.parameters['spans'])
    else:
        u,v=chart.u_knots,chart.v_knots
        if len(chart.native_rows)!=nv or len(chart.native_rows[0])!=nu:
            raise ValueError('The original mosaic cage does not retain its authored coarse control basis.')
    return source,u,v,chart


def _lift_delta(poles,old,new):
    # The actual refined basis must be precisely a knot refinement of the
    # authored coarse one; no approximated or unknown basis substitution.
    if Counter(old)-Counter(new):
        raise ValueError('The original local Form knots are not an exact refinement.')
    current=old
    for knot,count in sorted((Counter(new)-Counter(old)).items()):
        if not current[0]<knot<current[-1]:
            raise ValueError('The original local Form domain changed during refinement.')
        for _ in range(count):
            poles=_insert_row(current,poles,knot)
            position=bisect_right(current,knot)
            current=(*current[:position],knot,*current[position:])
    if current!=new:
        raise ValueError('The original local Form knots are not an exact refinement.')
    return poles


def _verify_lifted_delta(before,after,coarse_u,coarse_v,heights_before,heights_after):
    if before.u_knots!=after.u_knots or before.v_knots!=after.v_knots:
        raise ValueError('The coupled edit changed the original native refinement basis.')
    nu=len(coarse_u)-4;nv=len(coarse_v)-4
    coarse=tuple(tuple((heights_after[j*nu+i]-heights_before[j*nu+i],) for i in range(nu)) for j in range(nv))
    first=tuple(_lift_delta(row,coarse_u,before.u_knots) for row in coarse)
    expected=tuple(zip(*(_lift_delta(col,coarse_v,before.v_knots) for col in zip(*first,strict=True)),strict=True))
    if (len(before.native_rows)!=len(expected) or len(after.native_rows)!=len(expected)
            or any(len(a)!=len(b) or len(a)!=len(d) for a,b,d in zip(before.native_rows,after.native_rows,expected,strict=True))):
        raise ValueError('The coupled edit changed the original native refinement dimensions.')
    for first_row,second_row,deltas in zip(before.native_rows,after.native_rows,expected,strict=True):
        for a,b,d in zip(first_row,second_row,deltas,strict=True):
            if math.dist((b[0]-a[0],b[1]-a[1],b[2]-a[2]),(0.,0.,d[0]))>1.e-8:
                raise ValueError('The original local fields did not retain the exact coupled height change.')


def mosaic_joints(graph,identity,*,require_editable=True):
    """Stable authored joint identities, not native explorer indices."""
    from UI.model.form_body_preflight import inspect_form_body
    step=_mosaic_step(graph,identity)
    preflight=inspect_form_body(graph,identity)
    if not preflight.passed or not preflight.saved_geometry:
        raise ValueError('Restore the reviewed original mosaic topology before a coupled edit.')
    tiles=mosaic_tiles(step.parameters)
    edges,corners=_roles(tiles)
    joints=[]
    for kind,groups in (('seam',edges),('junction',corners)):
        for group in groups:
            if len(group)<2:continue
            owners=tuple((tiles[index].owner,(role,) if isinstance(role,str) else role) for index,role in group)
            if require_editable:
                try:
                    for owner,_ in owners:_editable_original(graph,owner)
                except ValueError:
                    continue
            joints.append(MosaicJoint(kind,owners))
    return tuple(joints)


def mosaic_joint(graph,identity,key):
    if (not isinstance(key,tuple) or len(key)!=3 or key[0] not in ('seam','junction')
            or not isinstance(key[1],str) or not isinstance(key[2],tuple)):
        raise ValueError('Choose a reviewed original mosaic seam or junction.')
    matches=tuple(joint for joint in mosaic_joints(graph,identity,require_editable=False)
                  if joint.kind==key[0] and (key[1],key[2]) in joint.owners)
    if len(matches)!=1:
        raise ValueError('Choose a reviewed original mosaic seam or junction.')
    for owner,_ in matches[0].owners:_editable_original(graph,owner)
    return matches[0]


def _lift_polynomial(coefficients,knots):
    current=(0.,)*4+(1.,)*4
    poles=tuple((value,) for value in coefficients)
    for knot in knots[4:-4]:
        poles=_insert_row(current,poles,knot)
        position=bisect_right(current,knot)
        current=(*current[:position],knot,*current[position:])
    if current!=knots:
        raise ValueError('Could not retain the exact original mosaic knot basis.')
    return tuple(pole[0] for pole in poles)


def _endpoint_blend(side,knots):
    if side not in ('u-','u+','v-','v+'):
        raise ValueError('A mosaic junction has an invalid native side.')
    coeff=(1.,1.,0.,0.) if side.endswith('-') else (0.,0.,1.,1.)
    return _lift_polynomial(coeff,knots)


def _joint_draft(source,u_knots,v_knots,chart,kind,sides,delta):
    args=deepcopy(source.parameters)
    heights=list(args['heights'])
    nu,nv=(value+3 for value in args['spans'])
    if kind=='seam':
        side,=sides
        # Bézier degree-3 representation of 4*t*(1-t), maximum at t=.5.
        if side[0]=='u':
            axis=0 if side.endswith('-') else nu-1
            for row,weight in enumerate(_lift_polynomial((0.,4./3.,4./3.,0.),v_knots)):
                heights[row*nu+axis]+=delta*weight
        else:
            axis=0 if side.endswith('-') else nv-1
            for col,weight in enumerate(_lift_polynomial((0.,4./3.,4./3.,0.),u_knots)):
                heights[axis*nu+col]+=delta*weight
    else:
        u,v=sides
        weights_u=_endpoint_blend(u,u_knots)
        weights_v=_endpoint_blend(v,v_knots)
        # Same polynomial on both sides of every edge incident to this vertex,
        # regardless of differing knot vectors. Opposite sides remain fixed.
        for row,b in enumerate(weights_v):
            for col,a in enumerate(weights_u):
                heights[row*nu+col]+=delta*a*b
    args['heights']=heights
    actual=form_chart(args)  # full original recipe, including local authored fields
    _verify_lifted_delta(chart,actual,u_knots,v_knots,source.parameters['heights'],heights)
    return replace(source,parameters=args)


def joint_mosaic_candidate(graph,identity,key,delta):
    """One replacement graph containing all coupled source changes, or none."""
    if type(delta) not in (int,float) or not math.isfinite(delta) or not 1.e-9<abs(delta)<=10000.:
        raise ValueError('Enter a nonzero finite mosaic height change within 10000 mm.')
    joint=mosaic_joint(graph,identity,key)
    replacements={}
    for owner,sides in joint.owners:
        source,u,v,chart=_editable_original(graph,owner)
        replacements[owner]=_joint_draft(source,u,v,chart,joint.kind,sides,float(delta))
    candidate=graph.replacing_many(replacements)
    if (identity not in candidate.results or candidate.blocked.keys()-graph.blocked.keys()
            or any(owner not in candidate.results for owner in replacements)
            or any(set(issues)-set(graph.link_issues.get(owner,{})) for owner,issues in candidate.link_issues.items())):
        raise ValueError('The coupled mosaic edit would leave a dependent feature unavailable.')
    from UI.model.form_body_preflight import inspect_form_body
    checked=inspect_form_body(candidate,identity)
    if not checked.passed or not checked.saved_geometry:
        raise ValueError('The coupled mosaic edit did not preserve the exact reviewed seams and junctions.')
    return candidate


def native_mosaic_joint(body,joint):
    """Return the one witnessed actual seam edge or vertex of a checked shell."""
    from UI.model.form_bridge_quilt import _chart_boundary_edges
    from UI.model.form_plane_mosaic import _corner
    shapes=[]
    for owner,sides in joint.owners:
        if body.source_ids.count(owner)!=1:
            raise ValueError('The saved mosaic no longer has the selected original chart.')
        chart=_chart_boundary_edges(body.source_faces[body.source_ids.index(owner)])
        shapes.append(chart[sides[0]] if joint.kind=='seam' else _corner(chart,sides))
    if not shapes or any(not shapes[0].is_same(other) for other in shapes[1:]):
        raise ValueError('The saved mosaic no longer has the selected shared joint.')
    return shapes[0]
