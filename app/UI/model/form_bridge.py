"""Exact cubic C1 bridge between compatible uncreased Form Plane end rows."""

from bisect import bisect_right
from math import lcm

from UI.model.form_plane import FORM_PLANE_KIND, MAX_SPANS, _insert_row, _knots, build_form_plane, form_chart

FORM_BRIDGE_KIND = 'form_bridge'


def _raise_transverse(knots, controls, spans):
    """Express an edge and its adjacent handle on one common exact knot grid."""
    target = _knots(spans)
    for at in target[4:-4]:
        if any(abs(at - old) <= 1.e-12 for old in knots):
            continue
        controls = _insert_row(knots, controls, at)
        index = bisect_right(knots, at)
        knots = (*knots[:index], at, *knots[index:])
    if len(knots) != len(target) or any(abs(a - b) > 1.e-12 for a, b in zip(knots, target)):
        raise ValueError('Could not establish an exact common transverse Form cage.')
    return controls


def form_bridge_arguments(start, end, *, axis='u', refine=False):
    if type(refine) is not bool or axis not in ('u', 'v'):
        raise ValueError('Choose the +U or +V bridge direction.')
    if any({'offsets_uv', 'crease', 'local_row', 'extension', 'interior_point', 'global_knots'} & a.keys() for a in (start, end)):
        raise ValueError('Bridge needs two uncreased Form Planes without local knots or in-plane cage edits.')
    first, second = form_chart(start), form_chart(end)
    along = 0 if axis == 'u' else 1
    across = 1 - along
    a, b = start['origin'], end['origin']
    wa, wb = start['span'][along], end['span'][along]
    width = start['span'][across]
    edge = a[along] + wa
    gap = b[along] - edge
    if a[across] != b[across] or width != end['span'][across] or not .01 <= gap <= 10000.:
        raise ValueError(f'Choose parallel Form Planes with matching {"V" if across else "U"} stations '
                         f'and a positive gap along +{axis.upper()}.')
    ma, mb = start['spans'][across], end['spans'][across]
    stations = lcm(ma, mb)
    if ma != mb and (not refine or stations > MAX_SPANS):
        raise ValueError('Bridge needs matching transverse stations or a common grid of at most eight spans.')
    fa, fb = (first.u_knots, second.u_knots) if axis == 'u' else (first.v_knots, second.v_knots)
    cross_a, cross_b = (first.v_knots, second.v_knots) if axis == 'u' else (first.u_knots, second.u_knots)
    rows_a = first.native_rows if axis == 'u' else tuple(zip(*first.native_rows))
    rows_b = second.native_rows if axis == 'u' else tuple(zip(*second.native_rows))
    # Match derivative with respect to world +U/+V, not varying parameter
    # speed. Refine each endpoint and its handle together in the cross axis.
    left = [(row[-1][2], row[-1][2] + gap * (row[-1][2] - row[-2][2]) / (wa * (1. - fa[-5])))
            for row in rows_a]
    right = [(row[0][2] - gap * (row[1][2] - row[0][2]) / (wb * fb[4]), row[0][2])
             for row in rows_b]
    left = _raise_transverse(cross_a, left, stations)
    right = _raise_transverse(cross_b, right, stations)
    origin_z = (a[2] + b[2]) / 2.
    heights = tuple((*p, *q) for p, q in zip(left, right, strict=True))
    if axis == 'u':
        origin, span, spans = [edge, a[1], origin_z], [gap, width], [1, stations]
    else:
        origin, span, spans = [a[0], edge, origin_z], [width, gap], [stations, 1]
        heights = tuple(zip(*heights))
    out = {'origin': origin, 'span': span, 'spans': spans,
           'heights': [z - origin_z for row in heights for z in row]}
    form_chart(out)
    return out


def _source(features, results, identity):
    step = next((item for item in features if item.id == identity), None)
    if step is None or step.kind != FORM_PLANE_KIND or step.suppressed or identity not in results:
        raise ValueError('Both Form Plane sources must be active and earlier in the Timeline.')
    return step


def bridge_options(params):
    if (not isinstance(params, dict) or not {'end'} <= set(params) <= {'end', 'axis', 'refine_transverse'}
            or not isinstance(params['end'], str) or not params['end']
            or ('axis' in params and params['axis'] != 'v')
            or ('refine_transverse' in params and params['refine_transverse'] is not True)):
        raise ValueError('Choose two different Form Planes with valid bridge options.')
    return params['end'], params.get('axis', 'u'), params.get('refine_transverse', False)


def build_form_bridge(feature, features, results):
    from UI.model.surface_body import SurfaceBody

    end, axis, refine = bridge_options(feature.parameters)
    if end == feature.input_id:
        raise ValueError('Choose two different Form Planes for the bridge.')
    a = _source(features, results, feature.input_id)
    b = _source(features, results, end)
    if a.input_id != b.input_id or a.input_id is not None and a.input_id not in results:
        raise ValueError('Both Form Planes must use the same earlier support plane.')
    args = form_bridge_arguments(a.parameters, b.parameters, axis=axis, refine=refine)
    support = results.get(a.input_id)
    return SurfaceBody(build_form_plane(args, support).face, FORM_BRIDGE_KIND)
