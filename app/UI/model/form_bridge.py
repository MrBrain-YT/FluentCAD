"""Exact cubic C1 bridge between compatible uncreased Form Plane end rows."""

from bisect import bisect_right
from math import lcm

from UI.model.form_plane import (
    CREASE_FIELDS, FORM_PLANE_KIND, MAX_SPANS, MIN_KNOT_GAP,
    _insert_row, _knots, build_form_plane, form_chart,
)

FORM_BRIDGE_KIND = 'form_bridge'
UNION_TRANSVERSE = 'union_transverse'
from UI.model.form_transverse_crease_bridge import (
    MIXED_DONOR_CREASE, TRANSVERSE_DONOR_CREASE, build_transverse_creased_bridge_face,
)
from UI.model.form_warped_bridge import WARPED_BRIDGE, CURVATURE_BRIDGE, DONOR_CREASE_BRIDGE


def _raise_transverse(knots, controls, target):
    """Express an edge and its adjacent handle on one common exact knot grid."""
    for at in target[4:-4]:
        if any(abs(at - old) <= 1.e-12 for old in knots):
            continue
        controls = _insert_row(knots, controls, at)
        index = bisect_right(knots, at)
        knots = (*knots[:index], at, *knots[index:])
    if len(knots) != len(target) or any(abs(a - b) > 1.e-12 for a, b in zip(knots, target)):
        raise ValueError('Could not establish an exact common transverse Form cage.')
    return controls


def form_bridge_arguments(start, end, *, axis='u', refine=False, union=False, warped=False, curvature=False,
                          longitudinal_crease=False):
    if type(refine) is not bool or type(union) is not bool or refine and union or axis not in ('u', 'v'):
        raise ValueError('Choose the +U or +V bridge direction.')
    if (type(warped) is not bool or type(curvature) is not bool
            or type(longitudinal_crease) is not bool
            or (curvature or longitudinal_crease) and not warped or warped and (refine or union)):
        raise ValueError('Choose one Form Bridge station and continuity mode.')
    if warped:
        from UI.model.form_warped_bridge import warped_form_bridge_arguments

        return warped_form_bridge_arguments(start,end,axis=axis,curvature=curvature,
                                            longitudinal_crease=longitudinal_crease)
    from UI.model.form_plane_row_mesh import FORM_PLANE_ROW_MESH
    unsupported = {'offsets_uv', *CREASE_FIELDS, 'local_row', 'local_column', FORM_PLANE_ROW_MESH, 'extension', 'interior_point', 'interior_pair'}
    if not union:
        unsupported.add('global_knots')
    if any(unsupported & a.keys() for a in (start, end)):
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
    fa, fb = (first.u_knots, second.u_knots) if axis == 'u' else (first.v_knots, second.v_knots)
    cross_a, cross_b = (first.v_knots, second.v_knots) if axis == 'u' else (first.u_knots, second.u_knots)
    if union:
        # Simple internal station union is the minimal exact common cubic
        # basis. Do not shift nearly coincident source knots to fit a grid.
        internal = sorted(set(cross_a[4:-4]) | set(cross_b[4:-4]))
        stations = len(internal) + 1
        bounds = (0., *internal, 1.)
        if stations > MAX_SPANS or any(b - a < MIN_KNOT_GAP for a, b in zip(bounds, bounds[1:])):
            raise ValueError('The combined bridge stations exceed eight spans or are too close.')
        target = (0.,) * 4 + tuple(internal) + (1.,) * 4
    else:
        ma, mb = start['spans'][across], end['spans'][across]
        stations = lcm(ma, mb)
        if ma != mb and (not refine or stations > MAX_SPANS):
            raise ValueError('Bridge needs matching transverse stations or a common grid of at most eight spans.')
        target = _knots(stations)
    rows_a = first.native_rows if axis == 'u' else tuple(zip(*first.native_rows))
    rows_b = second.native_rows if axis == 'u' else tuple(zip(*second.native_rows))
    # Match derivative with respect to world +U/+V, not varying parameter
    # speed. Refine each endpoint and its handle together in the cross axis.
    left = [(row[-1][2], row[-1][2] + gap * (row[-1][2] - row[-2][2]) / (wa * (1. - fa[-5])))
            for row in rows_a]
    right = [(row[0][2] - gap * (row[1][2] - row[0][2]) / (wb * fb[4]), row[0][2])
             for row in rows_b]
    left = _raise_transverse(cross_a, left, target)
    right = _raise_transverse(cross_b, right, target)
    origin_z = (a[2] + b[2]) / 2.
    heights = tuple((*p, *q) for p, q in zip(left, right, strict=True))
    if axis == 'u':
        origin, span, spans = [edge, a[1], origin_z], [gap, width], [1, stations]
    else:
        origin, span, spans = [a[0], edge, origin_z], [width, gap], [stations, 1]
        heights = tuple(zip(*heights))
    out = {'origin': origin, 'span': span, 'spans': spans,
           'heights': [z - origin_z for row in heights for z in row]}
    if union:
        out['global_knots'] = {'u': [] if axis == 'u' else internal, 'v': internal if axis == 'u' else []}
    form_chart(out)
    return out


def _source(features, results, identity):
    step = next((item for item in features if item.id == identity), None)
    if step is None or step.kind != FORM_PLANE_KIND or step.suppressed or identity not in results:
        raise ValueError('Both Form Plane sources must be active and earlier in the Timeline.')
    return step


_CREASE_BRIDGE_MODES = frozenset((DONOR_CREASE_BRIDGE, TRANSVERSE_DONOR_CREASE, MIXED_DONOR_CREASE))


def bridge_options(params):
    if (not isinstance(params, dict) or not {'end'} <= set(params) <= {'end', 'axis', 'refine_transverse', UNION_TRANSVERSE, WARPED_BRIDGE, CURVATURE_BRIDGE} | _CREASE_BRIDGE_MODES
            or not isinstance(params['end'], str) or not params['end']
            or ('axis' in params and params['axis'] != 'v')
            or ('refine_transverse' in params and params['refine_transverse'] is not True)
            or (UNION_TRANSVERSE in params and (params[UNION_TRANSVERSE] is not True or 'refine_transverse' in params))
            or (WARPED_BRIDGE in params and (params[WARPED_BRIDGE] is not True
                                            or 'refine_transverse' in params or UNION_TRANSVERSE in params))
            or any(marker in params and (params[marker] is not True or WARPED_BRIDGE not in params)
                   for marker in _CREASE_BRIDGE_MODES | {CURVATURE_BRIDGE})
            or len(_CREASE_BRIDGE_MODES & params.keys()) > 1):
        raise ValueError('Choose two different Form Planes with valid bridge options.')
    return (params['end'], params.get('axis', 'u'), params.get('refine_transverse', False),
            params.get(UNION_TRANSVERSE, False), params.get(WARPED_BRIDGE, False),
            params.get(CURVATURE_BRIDGE, False))


def build_form_bridge(feature, features, results):
    from UI.model.surface_body import SurfaceBody

    end, *_ = bridge_options(feature.parameters)
    if end == feature.input_id:
        raise ValueError('Choose two different Form Planes for the bridge.')
    a = _source(features, results, feature.input_id)
    b = _source(features, results, end)
    if a.input_id != b.input_id or a.input_id is not None and a.input_id not in results:
        raise ValueError('Both Form Planes must use the same earlier support plane.')
    support = results.get(a.input_id)
    face = derive_form_bridge_face(feature, a, b, support)
    return SurfaceBody(face, FORM_BRIDGE_KIND)


def derive_form_bridge_face(feature, first, last, support):
    _, axis, refine, union, warped, curvature = bridge_options(feature.parameters)
    if {MIXED_DONOR_CREASE, TRANSVERSE_DONOR_CREASE} & feature.parameters.keys():
        return build_transverse_creased_bridge_face(first.parameters, last.parameters, support,
                                                    axis=axis, curvature=curvature,
                                                    mixed=MIXED_DONOR_CREASE in feature.parameters)
    args = form_bridge_arguments(first.parameters, last.parameters, axis=axis, refine=refine, union=union,
                                 warped=warped, curvature=curvature,
                                 longitudinal_crease=DONOR_CREASE_BRIDGE in feature.parameters)
    return build_form_plane(args, support).face
