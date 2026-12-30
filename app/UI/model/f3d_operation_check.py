"""Audit quantities, geometry inputs and selected results after native decoding."""

from math import isclose, radians

from build123d import Vector


def _amount(spec, params):
    if spec['kind'] == 'literal':
        return spec['value']
    value = params[spec['value']][1]
    return -value if spec['kind'] == 'negated' else value


def _near(value, expected):
    return isclose(value, expected, abs_tol=1.e-8)


def _law(spec, size, params):
    if 'end_radius' not in spec:
        return size['kind'] == 'radius' and _near(_amount(size['value'], params), spec['radius'][0])
    if size['kind'] != 'variable':
        return False
    points = size['value']['points']
    expected = [(0., spec['radius'][0])]
    expected.extend((p['position'], p['radius'][0]) for p in spec.get('radius_points', ()))
    expected.append((1., spec['end_radius'][0]))
    if len(points) != len(expected):
        return False
    for point, (position, radius) in zip(points, expected, strict=True):
        location = point['at']['value']
        if (location['along']['kind'] != 'chain' or not _near(_amount(location['fraction'], params), position)
                or point['value']['kind'] != 'parameter' or not _near(_amount(point['value'], params), radius)):
            return False
    return True


def fillets_match(step, data, params):
    from UI.model.f3d_variable import sets_for

    for group, spec in zip(data['sets'], sets_for(step), strict=True):
        terms = group['edges']['picks']['value']['terms']
        seeds = [s for term in terms for s in term['seeds']]
        if (len(seeds) != spec['count'] or not _law(spec, group['section']['size'], params)
                or any([v['kind'] for v in s.get('resolved', ())] != ['edge'] for s in seeds)):
            return False
    return True


def _xyz(point):
    return Vector(point['x'], point['y'], point['z'])


def rotation_matches(step, data, params):
    axis = data['axis']['resolved']
    origin, direction = _xyz(axis['origin']), _xyz(axis['direction'])
    expected = Vector(step['axis_direction']).normalized()
    if (origin-Vector(step['axis_origin'])).cross(expected).length > 1.e-6:
        return False
    extent = data['span']
    angle = _amount(extent['end']['value'], params)
    signed = radians(step['angle'][0])
    dot = direction.dot(expected)
    if extent['start']['kind'] != 'at_origin' or not _near(abs(dot), 1.):
        return False
    return _near(abs(angle), abs(signed)) if abs(step['angle'][0]) == 360. else _near(angle*dot, signed)


def pattern_matches(step, data, params, seed):
    from UI.model.f3d_pattern_plan import layout

    seeds = data['seeds']
    kind = step.get('seed_kind', 'bodies')
    if seeds['kind'] != kind or data['instances'] != {'kind': 'implicit', 'value': []}:
        return False
    pick, = seeds[kind]['picks']['value']
    if kind == 'features':
        if seeds['method']['kind'] != 'identical' or pick['target'] != dict(kind='feature_result', value=seed):
            return False
    elif pick.get('resolved') != [dict(kind='body', value=seed)]:
        return False
    spec = layout(step)
    n = len(spec.axes)
    if data['layout']['kind'] != ('circular' if spec.circular else 'linear'):
        return False
    operands = data['layout']['value']
    for i, axis in enumerate(spec.axes):
        count = spec.settings[i][2]
        distance = spec.settings[i+n][2]
        if spec.circular:
            run = operands['angular']
            line = operands['axis']['resolved']
            direction = line['direction']
            if _xyz(line['origin']).cross(_xyz(direction)).length > 1.e-6:
                return False
            distance = radians(distance)
        else:
            operand = operands[('first', 'second')[i]]
            run = operand['run']
            direction = operand['direction'].get('resolved')
        mode = 'span' if spec.extent else 'pitch'
        side = 'symmetric' if spec.symmetric[i] else 'one'
        if run['spacing']['kind'] != mode or run['sides']['kind'] != side or run['increments']:
            return False
        if side == 'symmetric' and mode == 'span' and run['sides']['value']['extent'] != 'per_side':
            return False
        values = run['spacing']['value']
        if _amount(values['count'], params) != count:
            return False
        # A dormant second direction has no resolved vector in some archives.
        if direction is None:
            if count != 1:
                return False
            continue
        sign = direction[axis.lower()]
        if not _near(abs(sign), 1.) or not _near(_amount(values[mode], params)*sign, distance):
            return False
    return True


def sketch_source(form):
    choice, = form['picks']['value']
    pick = choice['target']
    if pick['kind'] == 'native':
        return pick['value']['within']['value']
    return pick['value']['sketch']
