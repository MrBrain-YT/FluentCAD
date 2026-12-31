"""Import single-seed CADIR linear and circular patterns on principal axes."""

from math import degrees, isclose, tau

from UI.model.body_pattern import BODY_PATTERN_OPTIONS
from UI.model.expressions import evaluate_expression
from UI.model.f3d_import_sketch import require
from UI.model.feature_graph import Feature
from UI.model.transforms import MAX_PATTERN_BODIES


def _pick(selection):
    picks = selection['picks']
    require(set(selection) == {'at', 'picks'} and selection['at'] == {'kind': 'input'}
            and set(picks) == {'kind', 'value'} and picks['kind'] == 'named'
            and len(picks['value']) == 1, 'pattern needs one named input')
    return picks['value'][0]


def _seed(graph, seeds, steps, outputs):
    kind = seeds['kind']
    require(kind in ('bodies', 'features') and graph.latest_solid is not None, 'pattern seed kind or input')
    pick = _pick(seeds[kind])
    target = pick['target']
    current = graph.latest_solid_id
    if kind == 'features':
        require(set(seeds) == {'kind', 'method', 'features'} and seeds['method'] == {'kind': 'identical'}
                and target['kind'] == 'feature_result',
                'pattern computation method or operation reference')
        seed = steps[target['value']]
        before = seed.parameters.get('base_id')
        require(seed.id == current and seed.kind == 'extrude' and seed.parameters.get('operation') in ('cut', 'join')
                and before in graph.results and len(graph.results[before].solids()) == 1
                and len(graph.latest_solid.solids()) == len(outputs) == 1, 'ambiguous feature pattern baseline')
        return dict(seed_id=seed.id, before_id=before)

    require(set(seeds) == {'kind', 'bodies'} and target['kind'] == 'native' and set(target['value']) == {'within'}
            and target['value']['within']['kind'] == 'feature', 'pattern body creator')
    resolved, = pick['resolved']
    require(resolved['kind'] == 'body' and isinstance(resolved['value'], str)
            and resolved['value'] and resolved['value'] not in outputs,
            'unresolved pattern body')
    creator = steps[target['value']['within']['value']]
    # A subsequent fillet can have changed the body. Select its surviving
    # identity in the current state, never a BREP ordinal or the entire part.
    body = f'body:{creator.id}'
    require(graph.body_names[creator.id].count(body) == graph.body_names[current].count(body) == 1,
            'missing or ambiguous pattern body')
    return {'body_targets': [body], BODY_PATTERN_OPTIONS: {}}


def _principal(spec, *, circular=False, inactive=False):
    item, = spec['inputs']
    ref = item['reference']
    require(not spec['after'] and not spec['resolved_in'] and ref['kind'] == 'picks'
            and not set(spec) - {'inputs', 'after', 'resolved', 'resolved_in'}
            and set(item) == ({'role', 'reference', 'reversed'} if circular else {'reference'}),
            'dependent pattern direction')
    selection = ref['value']
    # Fusion leaves the unused direction of a one-dimensional row unread.
    # A linked count could activate it later, so only accept a constant one.
    if inactive and 'resolved' not in spec and selection == {'at': {'kind': 'input'}, 'picks': {'kind': 'unread'}}:
        return None
    target = _pick(selection)['target']
    require(target['kind'] == 'principal' and set(target['value']) == {'entity'}, 'non-principal pattern axis')
    axis = target['value']['entity']
    require(axis in ('x_axis', 'y_axis', 'z_axis'), 'unknown pattern axis')
    direction = spec['resolved']
    if circular:
        require(item['role'] == {'subject': 'whole', 'relation': {'kind': 'coincident'}}
                and item['reversed'] is False, 'circular pattern axis relation')
        origin = direction['origin']
        require(all(abs(origin[k]) < 1.e-8 for k in 'xyz' if k != axis[0]), 'offset pattern axis')
        direction = direction['direction']
    require(all(abs(direction[k] - int(k == axis[0])) < 1.e-8 for k in 'xyz'),
            'pattern direction disagrees with principal axis')
    return axis[0].upper()


def _run(run, dimension, graph, native_count, native_amount):
    spacing = run['spacing']
    require(set(run) == {'spacing', 'sides', 'increments'} and run['sides'] == {'kind': 'one'} and not run['increments']
            and spacing['kind'] in ('pitch', 'span'), 'pattern distribution')
    values = spacing['value']
    require(set(values) == {'count', spacing['kind']}, 'pattern spacing parameters')
    count = dimension(values['count'])
    n = evaluate_expression(count, graph.values_for()) if isinstance(count, str) else count
    require(type(native_count) is int and 1 <= native_count <= MAX_PATTERN_BODIES and n == native_count,
            'invalid or inconsistent pattern count')
    distance = dimension(values[spacing['kind']])
    amount = evaluate_expression(distance, graph.values_for()) if isinstance(distance, str) else distance
    require(isclose(amount, native_amount, abs_tol=1.e-8) and (n == 1 or abs(amount) > 1.e-10),
            'invalid or stale pattern distance or angle')
    return count, distance


def _linear(args, spec, native, dimension, graph, features):
    require(set(spec) == {'first', 'second', 'seed_only'}
            and spec['seed_only'] == {'kind': 'literal', 'value': False}, 'pattern of seed only')
    distribution = native['distribution']
    require(not distribution['symmetric_two']['value'] and not distribution['untyped_body_references'],
            'symmetric or unresolved second pattern direction')
    mode = 'span' if distribution['total_extent']['value'] else 'pitch'
    require(not features or mode == 'pitch', 'feature pattern with total extent')
    axes = []
    for label, side, key in (('x', 'first', 'u'), ('y', 'second', 'v')):
        row = spec[side]
        require(set(row) == {'run', 'direction'} and row['run']['spacing']['kind'] == mode,
                'inconsistent linear pattern spacing')
        # The native Design stream stores centimetres, CADIR uses millimetres.
        count, distance = _run(row['run'], dimension, graph, native[key + '_count'], 10 * native[key + '_extent'])
        axis = _principal(row['direction'], inactive=count == 1)
        if axis:
            axes.append(axis)
            if features:
                require(axis == label.upper(), 'feature pattern outside its XY directions')
            else:
                args['direction_' + label] = axis
        args['count_' + label] = count
        args[('spacing_' if mode == 'pitch' else 'extent_') + label] = distance
    require(len(set(axes)) == len(axes) == len(native['directions']), 'ambiguous linear pattern directions')
    return native['u_count'] * native['v_count']


def read_pattern(graph, name, value, record, sketches, dimension, steps) -> Feature:
    """Restore one editable body pattern or a repeat of an identical cut/join."""
    try:
        require(not set(value) - {'seeds', 'layout', 'instances', 'native_options', 'source_settings'}
                and value['instances'] == {'kind': 'implicit', 'value': []} and not value.get('native_options'),
                'explicit, suppressed or overridden pattern instances')
        layout = value['layout']
        require(layout['kind'] in ('linear', 'circular'), 'pattern layout')
        circular = layout['kind'] == 'circular'
        kind = 'circular_pattern' if circular else 'rectangular_pattern'
        require(record['kind'] == ('C-Pattern' if circular else 'R-Pattern'), 'inconsistent pattern type')
        native = record[kind + '_construction']
        distribution = native if circular else native['distribution']
        features = value['seeds']['kind'] == 'features'
        option = distribution['compute_option']['value']
        require(distribution['seed_kind']['value'] == option == (1 if features else 2)
                and not distribution['suppressed']['value'] and not distribution['symmetric']['value'],
                'unsupported native pattern distribution')
        require(value.get('source_settings', {}) in ({}, {'f3d:compute_option': {
            'kind': 'integer', 'value': {'kind': 'literal', 'value': option}}}), 'unknown pattern settings')
        outputs = record['output_bodies']
        args = _seed(graph, value['seeds'], steps, outputs)
        spec = layout['value']
        if circular:
            require(set(spec) == {'angular', 'axis'} and spec['angular']['spacing']['kind'] == 'span'
                    and 0 < abs(native['angle']) <= tau, 'circular pattern angular spacing')
            total = native['count']
            count, angle = _run(spec['angular'], dimension, graph, total, native['angle'])
            args.update(axis=_principal(spec['axis'], circular=True), count=count,
                        angle=f'({angle}) * 1 rad' if isinstance(angle, str) else degrees(angle))
        else:
            total = _linear(args, spec, native, dimension, graph, features)
        require(2 <= total <= MAX_PATTERN_BODIES, 'invalid pattern size')
        if features:
            args['layout'] = 'circular' if circular else 'rectangular'
            kind = 'feature_pattern'
        else:
            require(len(set(outputs)) == len(outputs) == total - 1, 'inconsistent pattern output bodies')
        return Feature.create(name, kind, args, graph.latest_solid_id)
    except (KeyError, TypeError, IndexError, AttributeError, ArithmeticError) as exc:
        raise ValueError(f'Invalid F3D pattern reference or dimension: {exc}') from exc
