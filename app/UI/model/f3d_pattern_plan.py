"""Translate a one-seed FluentCAD pattern into native dimensions and slot keys."""

from math import isclose, isfinite
from typing import NamedTuple

from UI.model.expressions import evaluate_expression, expression_dependencies


class Layout(NamedTuple):
    circular: bool
    axes: tuple[str, ...]
    settings: tuple
    keys: tuple[int, ...]
    ordered_keys: tuple[int, ...]
    extent: bool
    symmetric: tuple[bool, ...]


def _dimension(value):
    if isinstance(value, (tuple, list)):
        value, expr = value
    else:
        expr = ''
    if type(value) not in (float, int) or not isfinite(value) or not isinstance(expr, str):
        raise ValueError('Invalid pattern dimension.')
    return value, expr


def _count(step, key):
    value, expr = _dimension(step[key])
    if not 1 <= value <= 100 or int(value) != value:
        raise ValueError('Pattern counts must be whole numbers from 1 to 100.')
    return int(value), expr or step.get(key+'_expression', '')


def _axis(axis):
    if axis not in ('X', 'Y', 'Z'):
        raise ValueError('The desktop pattern requires a principal axis.')
    return axis


def _positions(n, symmetric):
    if type(symmetric) is not bool or symmetric and n % 2 == 0:
        raise ValueError('A symmetric pattern needs an odd number of positions.')
    if symmetric:
        return [0, *(i for k in range(1, n//2 + 1) for i in (k, -k))]
    return range(n)


def _key(i, j):
    # Fusion sorts by diagonals. The first row is 1,3,6,10 and first column 1,2,4,7.
    return (i+j)*(i+j+1)//2 + i + 1


def layout(step):
    options = step.get('body_pattern_options', {})
    if (step.get('axis_selection') is not None or options.get('suppressed_slots')
            or options.get('circular_distribution') is not None):
        raise ValueError('Resolve pattern positions and distribution with plan_step before writing.')
    if step['kind'] == 'circular_pattern':
        axis = _axis(step.get('axis', 'Z'))
        center = step.get('center', (0., 0., 0.))
        if (len(center) != 3 or any(not isfinite(x) or x and a != axis
                                   for a, x in zip('XYZ', center, strict=True))):
            raise ValueError('A circular pattern needs an axis through the origin.')
        count, expr = _count(step, 'count')
        angle, formula = _dimension(step['angle'])
        if count < 2 or not 1.e-9 <= abs(angle) <= 360.:
            raise ValueError('Invalid circular pattern count or angle.')
        # Legacy circular_pattern uses numpy.isclose at 360 degrees, but
        # partial F3D spans divide by count-1 and do not close this gap.
        if abs(angle) < 360. and isclose(abs(angle), 360., abs_tol=360.e-5+1.e-8, rel_tol=0.):
            raise ValueError('Ambiguous partial turn near 360 degrees.')
        settings = (('countU', '', count, expr), ('TotalAngle', 'deg', angle, formula))
        keys = tuple(range(1, count+1))
        return Layout(True, (axis,), settings, keys, keys, True, (False,))
    if step['kind'] != 'rectangular_pattern':
        raise ValueError('Unsupported pattern layout.')
    axes = tuple(_axis(step.get('direction_'+a, a.upper())) for a in 'xy')
    (nx, ex), (ny, ey) = (_count(step, 'count_'+a) for a in 'xy')
    if not 2 <= nx*ny <= 100 or min(nx, ny) > 1 and axes[0] == axes[1]:
        raise ValueError('Invalid rectangular pattern count or parallel directions.')
    symmetric = tuple(step.get('symmetric_'+a, False) for a in 'xy')
    u, v = _positions(nx, symmetric[0]), _positions(ny, symmetric[1])

    def index(i, both):
        return (2*abs(i)-int(i > 0)) if both else i

    def key_at(i, j):
        return _key(index(i, symmetric[0]), index(j, symmetric[1]))

    # FluentCAD visits U in the outer loop, Fusion stores each row together.
    # The key, not the array position, identifies the same instance in both.
    keys = tuple(key_at(i, j) for i in u for j in v)
    ordered_keys = tuple(key_at(i, j) for j in sorted(v) for i in sorted(u))
    distances = []
    kinds = set()
    for a, n, centered in zip('xy', (nx, ny), symmetric, strict=True):
        choices = [k for k in ('spacing_'+a, 'extent_'+a) if k in step]
        if len(choices) > 1:
            raise ValueError('Ambiguous spacing and extent on the same pattern direction.')
        key = choices[0] if choices else 'distance_'+a
        extent = key.startswith('extent_') or step.get('extent', False)
        value, expr = _dimension(step.get(key, 0.))
        # FluentCAD stores the distance from the first to the last copy.
        # A symmetric Fusion span is measured from the seed to one end.
        if centered and extent:
            value *= .5
            if expr:
                expr = f'({expr}) / 2'
        if n > 1:
            if abs(value) < 1.e-9:
                raise ValueError('A repeated pattern direction needs a nonzero distance.')
            kinds.add(extent)
        distances.append((value, expr))
    if len(kinds) != 1:
        raise ValueError('Both active directions must use spacing or both use extent.')
    settings = (('countU', '', nx, ex), ('CountV', '', ny, ey),
                ('uSpaceDistance', 'mm', *distances[0]), ('vSpaceDistance', 'mm', *distances[1]))
    return Layout(False, axes, settings, keys, ordered_keys, kinds.pop(), symmetric)


def plan_step(graph, feature, step=None, length=None):
    """Return a full step. Lengths are [mm, expression], angles [deg, expression].

    A count is an integer with an optional count_expression (count_x_expression
    or count_y_expression). The source is the preceding model state. seed_index
    is the input solid to copy. No model-specific geometry is inferred.
    """
    from UI.model.body_pattern import BODY_PATTERN_OPTIONS, pattern_target_indices, validate_options
    from UI.model.fusion_history import _length
    from UI.model.geometry_references import resolve_reference
    from UI.model.transforms import body_index_for_face

    if callable(step) and length is None:
        length, step = step, None
    values = graph.values_for()
    args = feature.parameters
    pattern = feature.kind == 'feature_pattern'
    kind = feature.kind
    if pattern:
        mode = args.get('layout', 'rectangular')
        if mode not in ('rectangular', 'circular') or 'seed_id' not in args:
            raise ValueError('Expected a simple rectangular or circular feature pattern.')
        kind = mode+'_pattern'
        seed = graph.feature_step(args['seed_id'])
        if (seed.id != feature.input_id or seed.kind != 'extrude'
                or seed.parameters.get('operation') not in ('join', 'cut')
                or seed.parameters.get('base_id') != args.get('before_id')):
            raise ValueError('Feature pattern requires its immediately preceding Join or Cut.')
    result = dict(step or {}, kind=kind, source=feature.input_id, id=feature.id,
                  name=feature.name, op='new_body')
    source = graph.results[feature.input_id]
    solids = tuple(source.solids())
    names = graph.body_names.get(feature.input_id)
    selected = pattern_target_indices(feature.kind, args, solids, names)
    if 'body_face' in args:
        index = resolve_reference(args['body_face'], source, feature.input_id, body_names=names)
        selected = [body_index_for_face(source, index)]
    if len(selected) != 1 or selected[0] is None:
        raise ValueError('Select a single seed body for this F3D pattern.')
    result['seed_index'] = selected[0]
    distribution = None
    if BODY_PATTERN_OPTIONS in args:
        disabled, distribution = validate_options(args, feature.kind)
        if disabled or distribution == 'symmetric':
            raise ValueError('Unsupported suppressed or symmetric circular pattern.')
    allowed = {BODY_PATTERN_OPTIONS, 'body_targets', 'body_face'}
    if pattern:
        allowed = {'seed_id', 'before_id', 'layout'}
        result.update(seed_id=seed.id, seed_kind='features', op=seed.parameters['operation'])

    def dimension(raw, unit):
        value = evaluate_expression(str(raw), values)
        if not isinstance(raw, str) or not expression_dependencies(raw):
            return [value, '']
        # The B80 document declares all external driving parameters in mm.
        mm, formula = length(raw) if length else _length(raw, values)
        if mm != value or not formula:
            raise ValueError('Cannot preserve this driving pattern dimension.')
        if unit != 'mm':
            formula = f'({formula} / 1 mm)' + (' * 1 deg' if unit == 'deg' else '')
        return [value, formula]

    def count(key):
        value, expr = dimension(args[key], '')
        if value != int(value):
            raise ValueError('Invalid pattern count.')
        result[key] = int(value)
        if expr:
            result[key+'_expression'] = expr

    if kind == 'circular_pattern':
        allowed.update(('axis', 'count', 'angle', 'center'))
        count('count')
        angle = dimension(args['angle'], 'deg')
        if distribution == 'full' and abs(angle[0]) != 360.:
            if angle[1]:
                raise ValueError('Cannot preserve a varying full-circle angle.')
            angle = [360. if angle[0] >= 0 else -360., '']
        center = [dimension(x, 'mm') for x in args.get('center', (0, 0, 0))]
        if any(expr for _, expr in center):
            raise ValueError('Cannot bind the center to a principal axis.')
        result.update(axis=args.get('axis', 'Z'), angle=angle, center=[x for x, _ in center])
    elif kind == 'rectangular_pattern':
        fields = ('spacing_',) if pattern else ('spacing_', 'extent_', 'symmetric_', 'direction_')
        for a in 'xy':
            count('count_'+a)
            allowed.add('count_'+a)
            for item in fields:
                key = item+a
                allowed.add(key)
                if key in args:
                    result[key] = dimension(args[key], 'mm') if item in ('spacing_', 'extent_') else args[key]
    if set(args) - allowed:
        raise ValueError('Unsupported linked direction or extra pattern settings.')
    result['copies'] = len(layout(result).keys)-1
    if len(graph.results[feature.id].solids()) != len(solids) + (0 if pattern else result['copies']):
        raise ValueError('Pattern result body count does not match the layout.')
    return result
