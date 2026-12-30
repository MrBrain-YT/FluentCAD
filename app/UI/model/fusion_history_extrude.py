"""Translate a rebuilt one-sided sketch extrusion into a Fusion history step."""

from collections import defaultdict
import json
import math

from UI.model.expressions import evaluate_expression
from UI.model.extrude_cut_scope import CUT_TARGETS, INTERSECT_TARGETS


_PROFILE = {'profile_index', 'profile_count', 'profile_key', 'profile_witness'}
_DEFAULTS = {
    'extent': 'distance', 'along_sketch_normal': True, 'reverse': False,
    'symmetric': False, 'distance_measurement': 'half', 'directional_all': False,
    'second_distance': None, 'second_extent': None,
    'target': None, 'start': None, 'second_target': None,
    'target_extend': 'to_target', 'second_target_extend': 'to_target', 'wall': 'symmetric',
}
_ZERO = {'offset', 'taper', 'second_taper', 'target_offset', 'second_target_offset'}
_FIELDS = {'base_id', 'distance', 'operation', 'profiles', 'start_offset_mode', 'affected',
           CUT_TARGETS, INTERSECT_TARGETS, *_PROFILE, *_DEFAULTS, *_ZERO}
_POINT_COUNTS = {'line': 2, 'arc': 3, 'spline': 4}


def _closed_loop(curves):
    """Check one connected cycle of named endpoints in a rebuilt sketch."""
    if len(curves) == 1 and curves[0]['type'] in ('circle', 'ellipse'):
        return True
    neighbours = defaultdict(list)
    splines = set()
    for curve in curves:
        kind = curve['type']
        points = curve.get('points')
        if (not isinstance(points, (list, tuple)) or len(points) != _POINT_COUNTS.get(kind)
                or not all(isinstance(p, str) and p for p in points)):
            return False
        if kind == 'spline':
            a, control1, control2, b = points
            if a == control1 or b == control2 or len(set(points)) < 3:
                return False
            if a == b:
                return len(curves) == 1
            # A retraced cubic also gives degree two at both endpoints.
            key = tuple(points if a < b else points[::-1])
            if key in splines:
                return False
            splines.add(key)
        else:
            # Arc endpoints precede the through point.
            a, b = points[:2]
            if len(set(points)) != len(points):
                return False
        neighbours[a].append(b)
        neighbours[b].append(a)
    if not neighbours or any(len(edges) != 2 for edges in neighbours.values()):
        return False
    pending = [next(iter(neighbours))]
    while pending:
        vertex = pending.pop()
        pending.extend(neighbours.pop(vertex, ()))
    return not neighbours


def _ring(curves, selection, index):
    # profile_identity stores the distinct source boundaries in the key.
    # The inner disk has just one. Index 0 can be either region, depending
    # on which circle was drawn first. The socket uses two named centers.
    key = selection.get('profile_key')
    if key is not None:
        try:
            boundaries, sides = json.loads(key)
            return (not sides and len(boundaries) == len(set(boundaries)) == 2
                    and all(json.loads(token)[0] == 'circle' for token in boundaries))
        except (ValueError, TypeError, IndexError, KeyError):
            return False
    # Legacy index-only picks are unambiguous for a shared center.
    return (curves[0]['center'] == curves[1]['center']
            and curves[index]['radius'][0] > curves[1 - index]['radius'][0])


def _annulus(args, curves):
    selection = args
    if 'profiles' in args:
        picks = args['profiles']
        if (args.keys() & _PROFILE or not isinstance(picks, list) or len(picks) != 1
                or not isinstance(picks[0], dict) or picks[0].keys() - _PROFILE):
            raise ValueError('Select one profile of a single sketch.')
        selection = picks[0]
    pair = len(curves) == 2 and all(c['type'] == 'circle' for c in curves)
    expected = 2 if pair else 1
    count = selection.get('profile_count', expected)
    index = selection.get('profile_index', 0)
    if type(count) is not int or count != expected or type(index) is not int or not 0 <= index < expected:
        raise ValueError('Expected a single closed profile or a circular ring.')
    if pair:
        if not _ring(curves, selection, index):
            raise ValueError('Select the ring between two nested circles.')
    elif not _closed_loop(curves):
        raise ValueError('Expected a single closed sketch outline.')
    return pair


def _check_scope(feature, operation):
    # The graph already resolved body identities. Replay has no body selector,
    # so a reviewed scope is safe only when it covers all the input bodies.
    args = feature.parameters
    for field, mode in ((CUT_TARGETS, 'cut'), (INTERSECT_TARGETS, 'intersect')):
        if field not in args:
            continue
        scope = args[field]
        bodies = scope.get('bodies') if isinstance(scope, dict) else None
        if (operation != mode or args.get('affected') is not None
                or not isinstance(bodies, list) or not bodies or scope.get('mode') not in ('auto', 'keep')
                or not all(isinstance(item, str) and item for item in bodies)
                or len(set(bodies)) != len(bodies) or len(bodies) != len(feature.previous_solids)):
            raise ValueError(f'Cannot preserve the selected bodies in {field}.')
    affected = args.get('affected')
    if affected is not None and (operation == 'new_body' or len(feature.previous_solids) != 1
                                 or not isinstance(affected, list) or not affected):
        raise ValueError('Cannot preserve the selected affected bodies.')


def _selected_regions(sketch, args):
    """Match the graph's effective regions, even if a key moved to another index."""
    from UI.model.feature_graph import sketch_profile_index

    picks = args.get('profiles', [args])
    if not picks or ('profiles' in args and (args.keys() & _PROFILE or
                                             any(set(pick) - _PROFILE for pick in picks))):
        raise ValueError('Expected selections from a single sketch.')
    indices = [sketch_profile_index(sketch, pick) for pick in picks]
    if len(set(indices)) != len(indices):
        raise ValueError('Duplicate sketch region.')
    result = []
    for index in indices:
        profile = sketch.profiles[index]
        result.append(dict(area=profile.area, center=list(profile.center()), loops=len(profile.wires())))
    return result


def extrusion_step(feature, previous, sketches, length, *, solved=None) -> dict:
    """Return signed travel along the source plane's normal and the loop choice.

    The editor stores the sign in distance for one-sided Distance. The caller
    owns the plane frame, including any reversal of its normal in Fusion.
    """
    args = feature.parameters
    try:
        if feature.input_id not in sketches:
            raise ValueError('Extrude requires a preceding supported sketch.')
        operation = args.get('operation', 'new_body')
        if operation not in ('new_body', 'cut', 'join', 'intersect'):
            raise ValueError('Unsupported extrusion operation.')
        if args.get('base_id') != previous or (previous is None and operation != 'new_body'):
            raise ValueError('Extrude requires the preceding solid as its base.')
        for field, default in _DEFAULTS.items():
            value = args.get(field, default)
            if type(value) is not type(default) or value != default:
                raise ValueError(f'One-sided distance extrusion requires {field}={default}.')
        if unknown := args.keys() - _FIELDS:
            raise ValueError(f'Unsupported extrusion settings: {", ".join(sorted(unknown))}.')
        for field in sorted(_ZERO & args.keys()):
            # A named parameter currently evaluating to zero can change later.
            unit = 'angle' if 'taper' in field else 'length'
            try:
                zero = evaluate_expression(str(args[field]), expected=unit) == 0
            except ValueError:
                zero = False
            if not zero:
                raise ValueError(f'Extrude requires a constant zero {field}.')
        _check_scope(feature, operation)
        curves = sketches[feature.input_id]
        if len(getattr(solved, 'profiles', ())) > 1:
            regions = _selected_regions(solved, args)
            annulus = (len(regions) == 1 and regions[0]['loops'] == 2 and len(curves) == 2
                       and all(c['type'] == 'circle' for c in curves))
            selection = dict(regions=regions, annulus=annulus)
        else:
            selection = dict(annulus=_annulus(args, curves))
        distance = length(args.get('distance', 0))
        if not math.isfinite(distance[0]) or abs(distance[0]) < 1e-9:
            raise ValueError('Extrude distance must be finite and non-zero.')
        return dict(distance=distance, **selection)
    except ValueError as exc:
        raise ValueError(f'{feature.name} (extrude): {exc}') from exc
