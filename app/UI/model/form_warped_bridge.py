"""Exact bridge between regular or locally refined warped Form Plane cages.

The two actual 3D seam curves and first (optionally second) longitudinal
derivatives are expressed in one exact common cubic transverse basis.
Clamped cubic bridge rows are solved from these endpoint jets in the
physical nominal coordinate, not by sampled rail fitting. The combined
source--bridge--source support projection must satisfy one global
contraction bound, proving no fold or overlap between the three patches.
"""
from bisect import bisect_right
from dataclasses import replace
from collections import Counter

import numpy as np

from UI.model.form_plane import (
    CREASE_FIELDS, FORM_EXTENSION_FIELDS, DEGREE, MAX_SPANS, MIN_KNOT_GAP,
    FormPlaneProjectionError, _certify_projection, _greville, _insert_row, _knots, form_chart, form_crease_specs,
)

WARPED_BRIDGE = 'warped_bridge'
WARPED_BRIDGE_ARCHIVE = 346
CURVATURE_BRIDGE = 'curvature_bridge'
CURVATURE_BRIDGE_ARCHIVE = 347
DONOR_CREASE_BRIDGE = 'longitudinal_donor_crease'
DONOR_CREASE_BRIDGE_ARCHIVE = 860


class BridgeProjectionRisk(ValueError):
    """The composed bridge did not pass the native support certificate."""

    def __init__(self, message, piece, witnesses=(), *, global_domain=False):
        super().__init__(message)
        self.piece=piece
        self.witnesses=tuple(witnesses)
        self.global_domain=global_domain


def _common_knots(first, second, *, retain_multiplicity=False):
    first_counts, second_counts = Counter(first[4:-4]), Counter(second[4:-4])
    combined = first_counts | second_counts
    internal = sorted(combined)
    bounds = (0., *internal, 1.)
    if len(internal) + 1 > MAX_SPANS or any(b - a < MIN_KNOT_GAP for a, b in zip(bounds, bounds[1:])):
        raise ValueError('The combined bridge stations exceed eight spans or are too close.')
    if retain_multiplicity:
        if max(combined.values(), default=0) > DEGREE:
            raise ValueError('The common bridge basis must remain continuous at every transverse crease.')
        internal = [knot for knot in internal for _ in range(combined[knot])]
    return (0.,) * 4 + tuple(internal) + (1.,) * 4


def _refine_rows(source, rows, target):
    # Rows flatten the endpoint jets, so a single Boehm interpolation
    # applies the same basis transformation to positions and derivatives.
    if len(rows) != len(source) - DEGREE - 1 or Counter(source) - Counter(target):
        raise ValueError('Could not establish an exact common transverse Form cage.')
    for at, amount in sorted((Counter(target) - Counter(source)).items()):
        if not 0. < at < 1. or target.count(at) > DEGREE:
            raise ValueError('Could not establish an exact common transverse Form cage.')
        for _ in range(amount):
            rows = _insert_row(source, rows, at)
            index = bisect_right(source, at)
            source = (*source[:index], at, *source[index:])
    if source != target:
        raise ValueError('Could not establish an exact common transverse Form cage.')
    return rows


def _endpoint_jets(row,knots,reverse):
    row=np.asarray(row,dtype=float)
    if reverse:
        row=row[::-1]
        knots=tuple(1.-u for u in reversed(knots))
    # Derivative controls of a clamped degree-three B-spline, then
    # derivative controls of that degree-two curve. The first control of
    # each derivative spline is its value at the clamped end.
    d0=DEGREE*(row[1]-row[0])/(knots[4]-knots[1])
    d1=DEGREE*(row[2]-row[1])/(knots[5]-knots[2])
    second=2.*(d1-d0)/(knots[4]-knots[2])
    return row[0],d0,second


def _bridge_controls(row,knots,source_length,gap,bridge_knots,*,reverse=False,curvature=False):
    point,into_source,second=_endpoint_jets(row,knots,reverse)
    # From either boundary the bridge travels away from its source.
    d0=-into_source*(gap/source_length)
    dd0=second*(gap/source_length)**2
    p1=point+d0*(bridge_knots[4]-bridge_knots[1])/DEGREE
    controls=[point,p1]
    if curvature:
        d1=d0+dd0*(bridge_knots[4]-bridge_knots[2])/2.
        controls.append(p1+d1*(bridge_knots[5]-bridge_knots[2])/DEGREE)
    return tuple(float(value) for pole in controls for value in pole)


def _certify_combined_projection(charts,arguments,global_span):
    """Prove a single contraction bound on the three-piece common rectangle.

    Each chart is based on its own rectangle. Express the displacement
    derivative hull in the *same* normalized coordinates across all three.
    Continuity at each exact seam then gives a global Lipschitz bound by
    integrating a segment through any of the adjacent chart pieces.
    """
    for piece,chart,args in zip(('start','bridge','end'),charts,arguments,strict=True):
        local=args['span']
        try:
            _,witnesses=_certify_projection(chart.native_rows,chart.u_knots,chart.v_knots,args['origin'],local,
                                               with_witnesses=True)
        except FormPlaneProjectionError as exc:
            raise BridgeProjectionRisk(str(exc),piece,exc.witnesses) from exc
        rejected=[]
        for i,record in enumerate(witnesses):
            def normalized(edge,j):
                return replace(edge,derivative=edge.derivative*local[i]/global_span[i]*global_span[j]/local[j])

            scaled=replace(record,u=normalized(record.u,0),v=normalized(record.v,1))
            if scaled.bound>.85:
                rejected.append(scaled)
        if rejected:
            raise BridgeProjectionRisk(
                'The combined warped Form Bridge may overlap a source. Reduce the cage shift or increase the gap.',
                piece,rejected,global_domain=True)


def _review_longitudinal_creases(start, end, axis, enabled):
    if any(FORM_EXTENSION_FIELDS & args.keys() for args in (start, end)):
        raise ValueError('Warped Bridge needs uncreased, unextended Form Planes.')
    present = any(CREASE_FIELDS & args.keys() for args in (start, end))
    if not enabled:
        if present:
            raise ValueError('Warped Bridge needs uncreased, unextended Form Planes.')
        return
    if not present:
        raise ValueError('Choose at least one original longitudinal crease for this warped bridge.')
    for source in (start, end):
        for spec in form_crease_specs(source):
            if not isinstance(spec, dict) or spec.get('axis', 'u') != axis:
                raise ValueError('The reviewed source creases must be defined in the bridge parameter direction.')


def warped_form_bridge_arguments(start,end,*,axis='u',curvature=False,longitudinal_crease=False):
    if axis not in ('u','v') or type(curvature) is not bool or type(longitudinal_crease) is not bool:
        raise ValueError('Choose the +U or +V bridge direction.')
    _review_longitudinal_creases(start, end, axis, longitudinal_crease)
    first, second, rows, ku, kv, origin, span, spans, global_span = _warped_bridge_net(
        start, end, axis, curvature, retain_multiplicity=False)
    u,v=_greville(ku),_greville(kv)
    heights,offsets=[],[]
    for j,row in enumerate(rows):
        for i,(x,y,z) in enumerate(row):
            dx,dy=x-(origin[0]+span[0]*u[i]),y-(origin[1]+span[1]*v[j])
            heights.append(z-origin[2])
            offsets.append([0. if abs(dx)<1.e-12 else dx,0. if abs(dy)<1.e-12 else dy])
    result={'origin':origin,'span':span,'spans':spans,'heights':heights,
            'global_knots':{'u':list(ku[4:-4]),'v':list(kv[4:-4])}}
    if any(component for pair in offsets for component in pair):
        result['offsets_uv']=offsets
    try:
        chart=form_chart(result)
    except FormPlaneProjectionError as exc:
        raise BridgeProjectionRisk(str(exc),'bridge',exc.witnesses) from exc
    _certify_combined_projection((first,chart,second),(start,result,end),global_span)
    return result



def _warped_bridge_net(start, end, axis, curvature, *, retain_multiplicity):
    first,second=form_chart(start),form_chart(end)
    along=0 if axis=='u' else 1
    across=1-along
    a,b=start['origin'],end['origin']
    wa,wb=start['span'][along],end['span'][along]
    width=start['span'][across]
    edge=a[along]+wa
    gap=b[along]-edge
    if a[across]!=b[across] or width!=end['span'][across] or not .01<=gap<=10000.:
        raise ValueError('Choose Form Planes with matching transverse spans and a positive bridge gap.')
    fa,fb=(first.u_knots,second.u_knots) if axis=='u' else (first.v_knots,second.v_knots)
    cross_a,cross_b=(first.v_knots,second.v_knots) if axis=='u' else (first.u_knots,second.u_knots)
    cross=_common_knots(cross_a,cross_b,retain_multiplicity=retain_multiplicity)
    cross_spans=len(set(cross))-1
    bridge_spans=3 if curvature else 1
    along_knots=_knots(bridge_spans)
    rows_a=first.native_rows if axis=='u' else tuple(zip(*first.native_rows,strict=True))
    rows_b=second.native_rows if axis=='u' else tuple(zip(*second.native_rows,strict=True))
    # Both sides of the bridge use the same increasing transverse coordinate.
    # Right endpoint controls are solved in its reversed longitudinal
    # coordinate, then reversed into the bridge's control row.
    left=_refine_rows(cross_a,tuple(_bridge_controls(row,fa,wa,gap,along_knots,reverse=True,curvature=curvature)
                                   for row in rows_a),cross)
    right=_refine_rows(cross_b,tuple(_bridge_controls(row,fb,wb,gap,along_knots,curvature=curvature)
                                    for row in rows_b),cross)
    rows=[]
    for a_row,b_row in zip(left,right,strict=True):
        lower=tuple(zip(a_row[::3],a_row[1::3],a_row[2::3]))
        upper=tuple(zip(b_row[::3],b_row[1::3],b_row[2::3]))[::-1]
        rows.append((*lower,*upper))
    origin_z=(a[2]+b[2])/2.
    if axis=='u':
        origin,span,spans=[edge,a[1],origin_z],[gap,width],[bridge_spans,cross_spans]
        ku,kv=along_knots,cross
    else:
        origin,span,spans=[a[0],edge,origin_z],[width,gap],[cross_spans,bridge_spans]
        ku,kv=cross,along_knots
        rows=tuple(zip(*rows,strict=True))
    global_span=(wa+gap+wb,width) if axis=='u' else (width,wa+gap+wb)
    return first, second, tuple(rows), ku, kv, origin, span, spans, global_span
