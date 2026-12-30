"""Diagnose actual T-spline charts and repair authored edits before installation."""
from copy import deepcopy
from dataclasses import dataclass
from itertools import chain
from math import cos, radians, sin
from sys import float_info

from UI.model.feature_graph import FeatureGraph
from UI.model.form_plane import FORM_PLANE_KIND, FormChart, FormPlaneProjectionError, build_form_plane, form_chart
from UI.model.form_plane_t_mesh import FORM_PLANE_T_MESH as MESH, T_MESH_HOLES, edit_t_mesh_segments, t_mesh_transform
from UI.model.form_t_repair_lines import EndpointCorrection, line_key, longer_intervals, reconcile_lines
from UI.model.form_t_repair_output import WallDistanceError, checked_t_mesh, check_tube, wall_distance


@dataclass(frozen=True)
class TMeshReview:
    code: str
    message: str
    chart: FormChart | None = None
    bound: float | None = None
    witnesses: tuple = ()
    anchors: tuple = ()
    tube_distance: float | None = None
    endpoint_corrections: tuple[EndpointCorrection, ...] = ()

    @property
    def passed(self):
        return self.code == 'ok'


@dataclass(frozen=True)
class TMeshRepair:
    proposal: dict
    graph: FeatureGraph
    fraction: float | None = None
    anchors: tuple = ()


def _base(args):
    return {key: value for key, value in args.items() if key not in (MESH, T_MESH_HOLES)}


def _vector(value):
    return (isinstance(value, (tuple, list)) and len(value) == 3
            and all(type(x) in (int, float) and abs(x) <= float_info.max for x in value))


def _offsets(args):
    if not isinstance(args[MESH]['offsets_xyz'], list):
        raise ValueError('Enter a list of T-mesh anchor offsets.')
    offsets = {}
    for edit in args[MESH]['offsets_xyz']:
        if (not isinstance(edit, dict) or set(edit) != {'anchor', 'delta'}
                or not isinstance(edit['anchor'], list) or len(edit['anchor']) != 2
                or any(type(i) is not int for i in edit['anchor'])
                or not isinstance(edit['delta'], list) or not _vector(edit['delta'])):
            raise ValueError('Choose distinct original T-mesh anchors and finite XYZ offsets.')
        if tuple(edit['anchor']) in offsets:
            raise ValueError(f'Duplicate offsets for T-mesh anchor {tuple(edit["anchor"])}. Keep one XYZ vector.')
        offsets[tuple(edit['anchor'])] = edit['delta']
    return offsets


def _with_offsets(args, offsets):
    result = deepcopy(args)
    result[MESH]['offsets_xyz'] = [
        {'anchor': list(key), 'delta': list(delta)}
        for key, delta in sorted(offsets.items()) if any(delta)
    ]
    return result


def move_draft(args, keys, delta, *, axis='z', degrees=0., factor=1.):
    """Keep the requested target even when it fails the regular editor's no-fold test."""
    mesh = form_chart(args).t_mesh
    if (not isinstance(keys, (list, tuple)) or not keys or any(
            not isinstance(key, (list, tuple)) or len(key) != 2 or any(type(i) is not int for i in key)
            for key in keys)):
        raise ValueError('Choose distinct original T-mesh anchors and finite XYZ offsets.')
    keys = tuple(map(tuple, keys))
    if (mesh is None or len(set(keys)) != len(keys)
            or not set(keys) <= {anchor.index for anchor in mesh.anchors} or not _vector(delta)
            or axis not in ('x', 'y', 'z') or type(degrees) not in (int, float) or not -360. <= degrees <= 360.
            or type(factor) not in (int, float) or not .1 <= factor <= 4.):
        raise ValueError('Choose distinct original T-mesh anchors and finite XYZ offsets.')
    offsets = _offsets(args)
    points = {anchor.index: anchor.point for anchor in mesh.anchors}
    center = tuple(sum(values) / len(keys) for values in zip(*(points[key] for key in keys)))
    a, b = {'x': (1, 2), 'y': (2, 0), 'z': (0, 1)}[axis]
    c, s = cos(radians(degrees)), sin(radians(degrees))
    for key in keys:
        change = delta
        if degrees or factor != 1.:
            local = [x - mid for x, mid in zip(points[key], center)]
            turned = local.copy()
            turned[a], turned[b] = c * local[a] - s * local[b], s * local[a] + c * local[b]
            change = [factor * y - x + d for x, y, d in zip(local, turned, delta)]
            change = [d if abs(d) > 1.e-12 else 0. for d in change]
        offsets[key] = [x + d for x, d in zip(offsets.get(key, (0., 0., 0.)), change, strict=True)]
    return _with_offsets(args, offsets)


def line_draft(args, axis, at, start, end):
    result = deepcopy(args)
    spec = result.setdefault(MESH, {'segments': [], 'offsets_xyz': []})
    spec['segments'].append({'axis': axis, 'at': at, 'from': start, 'to': end})
    spec['segments'].sort(key=line_key)
    return result


def _fold_anchors(args, witnesses):
    """Pull derivative witnesses back through the same exact extraction matrix."""
    base = form_chart(_base(args))
    topo, matrix, *_ = t_mesh_transform(args[MESH]['segments'], base.u_knots, base.v_knots, certified=True)
    width = len(topo.u) - 4
    edits = _offsets(args)
    affected = set()
    for witness in witnesses:
        axis = 'UV'.index(witness.coordinate)
        for edge in (witness.u, witness.v):
            a, b = (j * width + i for j, i in edge.poles)
            for (key, _, _), difference in zip(topo.anchors, matrix[b] - matrix[a], strict=True):
                if key in edits and abs(difference * edits[key][axis]) > 1.e-12:
                    affected.add(key)
    return tuple(sorted(affected))


def _topology_issue(args, error):
    message = str(error)
    corrections = ()
    if isinstance(args, dict) and isinstance(args.get(MESH), dict) and 'segments' in args[MESH]:
        try:
            _, corrections = reconcile_lines(form_chart(_base(args)), args[MESH]['segments'])
            if corrections:
                first = corrections[0]
                message = (f'{first.axis.upper()} @ {first.station:.10g} has a rounded endpoint '
                           f'{first.requested:.16g}. The intersecting knot is {first.knot:.16g}.')
        except ValueError as issue:
            message = str(issue)
    return TMeshReview('topology', message, endpoint_corrections=corrections)


def _invalid_mesh(args, error):
    # Certify the basis independently before blaming a malformed displacement
    # table. Otherwise a bad crossing on an edited chart can look like a move.
    spec = args.get(MESH) if isinstance(args, dict) else None
    if isinstance(spec, dict) and 'offsets_xyz' in spec and spec['offsets_xyz'] != []:
        try:
            clean = form_chart({**args, MESH: {**spec, 'offsets_xyz': []}})
        except ValueError as issue:
            return _topology_issue(args, issue)
        try:
            offsets = _offsets(args)
        except ValueError as issue:
            return TMeshReview('offset', str(issue))
        keys = {anchor.index for anchor in clean.t_mesh.anchors}
        invalid = tuple(key for key, (x, y, z) in offsets.items()
                        if key not in keys or max(abs(x), abs(y)) > 100000. or abs(z) > 10 * min(args['span']))
        return TMeshReview('offset', str(error), anchors=invalid)
    return _topology_issue(args, error)


def diagnose_t_mesh(graph, identity, proposal=None, *, thickness=None, symmetric=False):
    """Review a saved Form, unsaved verified edits, or a rejected draft without mutation."""
    step = graph.feature_step(identity)
    if step is None or step.kind != FORM_PLANE_KIND or step.suppressed:
        return TMeshReview('source', 'Choose an active editable Form Plane.')
    args = step.parameters if proposal is None else proposal
    original = step.parameters.get(MESH)
    # A proposed line insertion still carries the old anchor IDs. Never
    # interpret those indices in the replacement basis.
    if (original and original['offsets_xyz'] and isinstance(args, dict)
            and isinstance(args.get(MESH), dict) and set(args[MESH]) == {'segments', 'offsets_xyz'}
            and args[MESH]['segments'] != original['segments']
            and args[MESH]['offsets_xyz'] == original['offsets_xyz']
            and _base(args) == _base(step.parameters) and args.get(T_MESH_HOLES) == step.parameters.get(T_MESH_HOLES)):
        try:
            args = edit_t_mesh_segments(step.parameters, args[MESH]['segments'])
        except ValueError as error:
            return _topology_issue(args, error)
    try:
        chart = form_chart(args)
    except FormPlaneProjectionError as error:
        try:
            keys = _fold_anchors(args, error.witnesses) if MESH in args else ()
        except ValueError:
            keys = ()
        return TMeshReview('fold', str(error), bound=max(w.bound for w in error.witnesses),
                           witnesses=error.witnesses, anchors=keys)
    except ValueError as error:
        return _invalid_mesh(args, error)
    if chart.t_mesh is None:
        return TMeshReview('source', 'Insert a partial T-mesh line first.')
    try:
        candidate = checked_t_mesh(graph, identity, args)
    except (ValueError, RuntimeError) as error:
        return TMeshReview('rebuild', str(error), chart, chart.projection_bound)
    limit = None
    if thickness is not None:
        try:
            limit = check_tube(candidate.results[identity].face, thickness, symmetric)
        except WallDistanceError as error:
            return TMeshReview('thickness', str(error), chart, chart.projection_bound, tube_distance=error.limit)
        except ValueError as error:
            return TMeshReview('thickness', str(error), chart, chart.projection_bound, tube_distance=limit)
    return TMeshReview('ok', '', chart, chart.projection_bound, tube_distance=limit)


def repair_segment_table(start, lines):
    """Repair all rows together and certify the basis and the old XYZ surface."""
    corrected, _ = reconcile_lines(form_chart(_base(start)), lines)
    return edit_t_mesh_segments(start, corrected)[MESH]['segments']


def _line_repairs(start, args):
    """Reconcile the complete draft before trying longer single-line edits."""
    previous = start.get(MESH, {'segments': [], 'offsets_xyz': []})
    if previous['offsets_xyz'] != args[MESH]['offsets_xyz']:
        raise ValueError('Repair knot lines separately from anchor movements.')
    lines = args[MESH]['segments']
    base = form_chart(_base(start))
    corrected, rounding = reconcile_lines(base, lines)
    old = previous['segments']
    if corrected == old:
        raise ValueError('This knot interval is already covered.')
    # A rejected insert or replacement must not silently delete other lines.
    # A complete table replacement has its own explicit command above.
    missing = [line for line in old if not any(
        row['axis'] == line['axis'] and row['at'] == line['at']
        and row['from'] <= line['from'] and row['to'] >= line['to']
        for row in corrected)]
    if missing and (len(missing) != 1 or len(lines) != len(old)):
        raise ValueError('Keep all original T-mesh lines.')

    changed = [line for line in corrected if line not in old]
    if rounding or len(changed) != 1:
        # A near miss has a known destination. Never jump to a different
        # crossing if the exact transfer cannot preserve a displaced detail.
        yield edit_t_mesh_segments(start, corrected)
        return
    failure = None
    attempted = False
    for recipe in chain((corrected,), longer_intervals(base, corrected, changed[0])):
        if recipe == old:
            continue
        try:
            proposal = edit_t_mesh_segments(start, recipe)
        except ValueError as error:
            failure = failure or error
            continue
        attempted = True
        yield proposal
    if failure and not attempted:
        raise failure


def _movement_repairs(start, args, plane, thickness, symmetric):
    before, after = _offsets(start), _offsets(args)
    if before == after and thickness is not None:
        # An already saved mesh may be too sharply bent for the requested wall.
        # Vary only the original T-anchor edits, retaining the entire base cage.
        before = {}
    keys = tuple(sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k)))
    if not keys or not set(keys) <= {a.index for a in form_chart(start).t_mesh.anchors}:
        raise ValueError('No original anchor movement can be repaired.')
    if list(after) != sorted(after):
        # Ordering alone must never attenuate a requested displacement.
        proposal = _with_offsets(args, after)
        if proposal != start:
            yield proposal, 1., keys

    def interpolate(fraction):
        offsets = before.copy()
        for key in keys:
            a, b = before.get(key, (0., 0., 0.)), after.get(key, (0., 0., 0.))
            offsets[key] = [x + fraction * (y - x) for x, y in zip(a, b, strict=True)]
        return _with_offsets(args, offsets)

    def acceptable(fraction):
        proposal = interpolate(fraction)
        try:
            if thickness is None:
                form_chart(proposal)
            else:
                face = build_form_plane(proposal, plane).face
                check_tube(face, thickness, symmetric)
        except (ValueError, RuntimeError):
            return False
        return True

    # The no-fold bound is convex on this affine path. Tube bounds and
    # downstream features need their own checks at every accepted position.
    if not acceptable(0.):
        raise ValueError('The base cage cannot support this thickness. Reduce the thickness.')
    low, high = .5, 1.
    while not acceptable(low):
        high, low = low, low * .5
        if low < 1.e-12:
            return
    for _ in range(16):
        mid = (low + high) / 2
        if acceptable(mid):
            low = mid
        else:
            high = mid
    fraction = low * .99
    while fraction > 1.e-12:
        proposal = interpolate(fraction)
        if proposal != start and proposal != args and acceptable(fraction):
            yield proposal, fraction, keys
        fraction *= .5


def repair_t_mesh(graph, identity, proposal=None, *, thickness=None, symmetric=False):
    """Return a fully replayed, nonzero repair against the last verified graph."""
    step = graph.feature_step(identity)
    if step is None or step.kind != FORM_PLANE_KIND or step.suppressed or identity not in graph.results:
        raise ValueError('Choose an active editable Form Plane.')
    if thickness is not None:
        wall_distance(thickness, symmetric)
    start = step.parameters
    args = start if proposal is None else proposal
    if (not isinstance(args, dict) or not isinstance(args.get(MESH), dict)
            or set(args[MESH]) != {'segments', 'offsets_xyz'}
            or not isinstance(args[MESH]['offsets_xyz'], list) or _base(args) != _base(start)):
        raise ValueError('Keep the original Form Plane and its support.')
    if args.get(T_MESH_HOLES) != start.get(T_MESH_HOLES) or (T_MESH_HOLES in args) != (T_MESH_HOLES in start):
        raise ValueError('Keep the original T-mesh cutouts during repair.')
    review = diagnose_t_mesh(graph, identity, args, thickness=thickness, symmetric=symmetric)
    if review.passed:
        raise ValueError('The requested T-mesh already passes these checks.')
    if review.code == 'rebuild' and args == start:
        raise ValueError(review.message)
    if MESH not in start or args[MESH]['segments'] != start[MESH]['segments']:
        trials = ((item, None, ()) for item in _line_repairs(start, args))
    else:
        trials = _movement_repairs(start, args, graph.results.get(step.input_id), thickness, symmetric)
    for item, fraction, keys in trials:
        try:
            candidate = checked_t_mesh(graph, identity, item)
            if thickness is not None:
                check_tube(candidate.results[identity].face, thickness, symmetric)
        except (ValueError, RuntimeError):
            continue
        return TMeshRepair(item, candidate, fraction, keys)
    raise ValueError('No nonzero repair preserves the T-mesh and its dependent features.')
