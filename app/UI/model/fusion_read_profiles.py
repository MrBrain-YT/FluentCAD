"""Restore solid Revolve and Loft history from CADIR sketch selections."""

from math import degrees, isclose

import build123d as cad

from UI.model.expressions import evaluate_expression
from UI.model.f3d_import_sketch import require, vector
from UI.model.feature_graph import Feature
from UI.model.operation_geometry import revolution_axis
from UI.model.sketch_projection_curves import sketch_curve_name


def _pick(selection, record=None):
    picks = selection['picks']
    require(selection['at'] == dict(kind='input') and picks['kind'] == 'named'
            and set(picks) == {'kind', 'value'} and len(picks['value']) == 1,
            'expected one named input selection')
    pick = picks['value'][0]
    if record is not None and 'native' in pick:
        native = pick['native']
        member, = native['value']['value']
        require(native['codec'] == 'f3d' and native['value']['kind'] == 'integers'
                and member in record['reference_members'], 'unresolved native selection')
    return pick


def _owner(graph, sketches, steps, entity):
    # CADIR curve identities are global. Resolve the actual owner without
    # parsing opaque CADIR ids or relying on sketch order or display names.
    matches = [(feature, sketch) for feature, sketch in sketches.values() if entity in sketch.kind]
    require(len(matches) == 1, 'unknown or ambiguous sketch entity')
    feature, sketch = matches[0]
    require(feature.kind == 'planar_sketch' and feature in steps.values() and feature.id in graph.results,
            'missing or inactive sketch step')
    return feature, sketch


def _profile(graph, sketches, steps, selection, native):
    target = _pick(selection)['target']
    require(target['kind'] == 'sketch_region', 'expected a sketch region')
    source = target['value']
    region = source['region']
    expected = dict(sketch=source['sketch'], regions=[region])
    require(isinstance(source['sketch'], str) and source['sketch']
            and set(source) == {'sketch', 'region'} and native == dict(kind='regions', value=expected),
            'inconsistent native profile selection')
    feature, sketch = _owner(graph, sketches, steps, region['outer'][0]['entity'])
    choice = sketch.profiles(graph.results[feature.id], region=region)
    return dict(sketch_id=feature.id, **choice)


def _output(graph, value, record, kind, fields):
    spec = record['path_feature_construction']
    require(record['kind'] == kind.title() and spec['kind'] == kind
            and not value.get('native_options') and not value.get('source_settings')
            and not set(value) - fields - {'output', 'native_options', 'source_settings'},
            f'additional {kind} options')
    output = value['output']
    require(set(output) == {'body', 'boolean'} and output['body'] == dict(kind='solid'), f'non-solid {kind}')
    boolean = output['boolean']
    operation = spec['operation']
    if operation == 'new_body':
        require(boolean == dict(kind='new_body'), f'inconsistent {kind} output')
    else:
        require(operation in ('join', 'cut', 'intersect') and boolean['kind'] == 'apply'
                and boolean['op'] == dict(kind=operation) and graph.latest_solid is not None
                and len(graph.latest_solid.solids()) == 1, f'ambiguous {kind} body scope')
        targets = boolean['targets']
        pick = _pick(targets, record)
        body, = record['output_bodies']
        require(targets['kind'] == 'selected' and pick['target'] == dict(kind='native', value={})
                and pick['resolved'] == [dict(kind='body', value=body)], f'unresolved {kind} body')
    args = dict(operation=operation)
    if graph.latest_solid_id:
        args['base_id'] = graph.latest_solid_id
    return args


def _axis(graph, sketches, steps, axis, record, args):
    native = record['swept_selection']['axis']
    operand, = axis['inputs']
    ref = operand['reference']
    reverse = operand.get('reversed', False)
    require(not axis['after'] and not axis['resolved_in'] and type(reverse) is bool
            and not set(operand) - {'role', 'reference', 'reversed'}
            and operand['role'] == dict(subject='whole', relation=dict(kind='coincident'))
            and ref['kind'] == 'picks' and axis['resolved'] == native, 'unsupported revolution axis')
    target = _pick(ref['value'], record)['target']
    if target['kind'] == 'principal':
        principal = {'x_axis': (1, 0, 0), 'y_axis': (0, 1, 0), 'z_axis': (0, 0, 1)}
        require(set(target['value']) == {'entity'}, 'non-root principal axis')
        direction = principal[target['value']['entity']]
        origin = (0, 0, 0)
        args.update(axis_origin=list(origin), axis_direction=list(direction))
    else:
        require(target['kind'] == 'sketch_entity', 'unresolved revolution axis')
        entity = target['value']
        feature, sketch = _owner(graph, sketches, steps, entity)
        require(sketch.kind[entity] == 'line', 'nonlinear revolution axis')
        curve = sketch_curve_name(dict(type='line', points=sketch.refs[entity]), 0)
        selection = dict(kind='sketch_curve', feature_id=feature.id, curve=curve)
        origin, direction = revolution_axis(selection, results=graph.results)
        args['axis_selection'] = selection
    # The graph follows the directed line even after edits. Account for an
    # opposite CADIR selection in the angle instead of freezing the axis.
    unit = cad.Vector(direction).normalized()
    sign = -1 if reverse else 1
    require((vector(native['origin']) - cad.Vector(origin)).cross(unit).length < 1.e-6
            and (vector(native['direction']) - unit * sign).length < 1.e-8, 'stale revolution axis')
    return sign


def _angle(graph, dimension, extent, expected, sign):
    require(extent['kind'] == 'amount' and set(extent) == {'kind', 'value'}, 'revolution limit')
    amount = dimension(extent['value'])
    if isinstance(amount, str):
        angle = f'({amount}) * {sign} rad'
        current = evaluate_expression(angle, graph.values_for(typed=True), expected='angle')
    else:
        current = angle = degrees(amount) * sign
    require(0 < abs(current) <= 360 and isclose(current, sign * degrees(expected), abs_tol=1.e-8),
            'invalid or stale revolution angle')
    return angle


def read_revolve(graph, name, value, record, sketches, dimension, steps) -> Feature:
    """Preserve the selected region, directed axis and angular extents."""
    try:
        args = _output(graph, value, record, 'revolve', {'profile', 'axis', 'span'})
        native = record['swept_selection']
        spec = record['path_feature_construction']
        require(spec['solid'] and not native.get('inferred'), 'non-solid or inferred revolution')
        profile = _profile(graph, sketches, steps, value['profile'], native['profile'])
        source = profile.pop('sketch_id')
        args.update(profile)
        sign = _axis(graph, sketches, steps, value['axis'], record, args)
        span = value['span']
        require(span['kind'] == 'between' and set(span) == {'kind', 'start', 'end'}, 'revolution span')
        if 'second_side' in spec:
            side = spec['second_side']
            require(side['symmetric'] is False and spec['angle'] > 0 > side['angle']
                    and degrees(spec['angle'] - side['angle']) <= 360, 'two-sided revolution span')
            angle = _angle(graph, dimension, span['end'], spec['angle'], 1)
            opposite = _angle(graph, dimension, span['start'], side['angle'], -1)
            if sign < 0:
                angle, opposite = opposite, angle
            args['second_angle'] = opposite
        else:
            require(span['start'] == dict(kind='at_origin'), 'revolution start')
            angle = _angle(graph, dimension, span['end'], spec['angle'], sign)
        args['angle'] = angle
        return Feature.create(name, 'revolve', args, source)
    except (KeyError, TypeError, IndexError, AttributeError, ArithmeticError) as exc:
        raise ValueError(f'Invalid F3D revolution reference: {exc}') from exc


def read_loft(graph, name, value, record, sketches, dimension, steps) -> Feature:
    """Build an open, free-ended solid loft in the authored section order."""
    try:
        args = _output(graph, value, record, 'loft', {'sections', 'guides', 'cross', 'shape'})
        spec = record['path_feature_construction']
        shape = value['shape']
        merge = shape['merge_tangent_faces']
        require(set(shape) == {'closed', 'merge_tangent_faces'}
                and not value['guides'] and not value['cross'] and not spec['rail_groups']
                and shape['closed'] == dict(kind='literal', value=False)
                and spec['closed_flag']['value'] == 0 and spec['solid_flag']['value'] == 1,
                'guided, closed or non-solid loft')
        require(merge['kind'] == 'literal' and type(merge['value']) is bool
                and merge['value'] == spec['merge_flag']['value'], 'loft tangent faces')
        args['loft_tangent_edges'] = 'merge' if merge['value'] else 'keep'
        sections = []
        groups = record['group_profiles']
        require(len(groups) == len(set(spec['section_records'])) == len(spec['section_records']) >= 2,
                'invalid or duplicate loft section')
        for index, (section, group) in enumerate(zip(value['sections'], groups, strict=True)):
            form = section['form']
            # CADIR only writes a continuity condition at the two ends.
            end = index in (0, len(groups)-1)
            require(form['kind'] == 'profile' and not set(section) - {'form', 'condition'}
                    and (section.get('condition') == dict(kind='free', value={})
                         or (not end and 'condition' not in section)),
                    'loft section or continuity')
            sections.append(_profile(graph, sketches, steps, form, group['selected']))
        require(len({s['sketch_id'] for s in sections}) == len(sections),
                'expected distinct loft sketches')
        return Feature.create(name, 'loft', dict(sections=sections, **args))
    except (KeyError, TypeError, IndexError, AttributeError) as exc:
        raise ValueError(f'Invalid F3D loft reference: {exc}') from exc
