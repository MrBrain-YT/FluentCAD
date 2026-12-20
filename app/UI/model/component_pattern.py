"""One- and two-axis rectangular arrays of exact local component instances."""

import math
from uuid import uuid4

from UI.model.component_graph import LINKED_KIND, component_occurrence_projection
from UI.model.linked_occurrence import MAX_OFFSET, _source_members, linked_record_offset, same_linked_pose

AXES = 'XYZ'
MAX_INSTANCES = 24
MAX_NEW_SOLIDS = 128


def rectangular_offsets(primary, secondary=None):
    """Expand (world axis, total count, distance, distribution, symmetric).

    Symmetric counts include the original at the center and must be odd.
    Extent is the full distance across the array, including both ends.
    """
    axes = set()
    directions = []
    for spec in (primary,) if secondary is None else (primary, secondary):
        if not isinstance(spec, (tuple, list)) or len(spec) != 5:
            raise ValueError('Enter an axis, count and distance for each direction.')
        axis, count, distance, distribution, symmetric = spec
        if not isinstance(axis, str) or axis not in tuple(AXES) or axis in axes:
            raise ValueError('Choose distinct world axes for the component pattern.')
        axes.add(axis)
        if (type(count) is not int or not 2 <= count <= MAX_INSTANCES or type(symmetric) is not bool
                or (symmetric and count % 2 == 0)):
            raise ValueError('Use 2 to 24 positions per axis, with an odd count for Symmetric.')
        if (type(distance) not in (int, float) or not -MAX_OFFSET <= distance <= MAX_OFFSET
                or abs(distance) <= 1.e-6 or distribution not in ('spacing', 'extent')):
            raise ValueError('Enter a non-zero component pattern distance.')
        step = distance / (count - 1) if distribution == 'extent' else distance
        if abs(step) <= 1.e-6:
            raise ValueError('Component pattern positions are too close together.')
        start = -(count // 2) if symmetric else 0
        directions.append((AXES.index(axis), [step * i for i in range(start, start + count)]))
    if math.prod(len(values) for _, values in directions) > MAX_INSTANCES:
        raise ValueError('A component pattern supports up to 24 positions, including the original.')

    result = []
    for one in directions[0][1]:
        for two in directions[1][1] if len(directions) == 2 else (0.,):
            offset = [0., 0., 0.]
            offset[directions[0][0]] = one or 0.
            if len(directions) == 2:
                offset[directions[1][0]] = two or 0.
            if any(abs(value) > MAX_OFFSET for value in offset):
                raise ValueError('A component pattern position exceeds the allowed offset.')
            if any(offset):
                result.append(tuple(offset))
    return tuple(result)


def circular_angles(axis, count, angle, mode):
    if not isinstance(axis, str) or axis not in tuple(AXES) or type(count) is not int or not 2 <= count <= MAX_INSTANCES:
        raise ValueError('Choose a world axis and 2 to 24 circular pattern positions.')
    if mode == 'symmetric' and count % 2 == 0:
        raise ValueError('Use an odd count for a symmetric circular pattern.')
    if mode == 'full':
        start, step = 0, 360. / count
    elif (mode in ('partial', 'symmetric') and type(angle) in (float, int)
          and 1.e-5 < abs(angle) < 360. - 1.e-5 and abs(angle / (count - 1)) > 1.e-7):
        start = -(count // 2) if mode == 'symmetric' else 0
        step = angle / (count - 1)
    else:
        raise ValueError('Enter a non-zero angular extent smaller than 360°.')
    return tuple((axis, step * i) for i in range(start, start + count) if i)


def prepare_rectangular_component_pattern(graph, occurrence, primary, secondary=None):
    return _prepare_pattern(graph, occurrence, tuple((offset, None) for offset in rectangular_offsets(primary, secondary)))


def prepare_circular_component_pattern(graph, occurrence, axis, count, angle, mode):
    if graph is not None and isinstance(axis, dict) and set(axis) == {'datum'}:
        from UI.model.component_axis_pattern import COMPONENT_AXIS_PATTERN, component_axis_locations

        spec = {'axis': axis['datum'], 'count': count, 'angle': angle, 'mode': mode}
        if not any(step.id == spec['axis'] and step.kind == 'datum_axis' for step in graph.features):
            raise ValueError('Select an earlier construction axis.')
        return _prepare_associative_pattern(graph, occurrence, COMPONENT_AXIS_PATTERN, spec,
                                            component_axis_locations(spec, graph.results), 'Circular Component Pattern')
    return _prepare_pattern(graph, occurrence, tuple(((0., 0., 0.), rotation)
                                                     for rotation in circular_angles(axis, count, angle, mode)))


def _pattern_source(graph, occurrence):
    if graph is None or graph.latest_solid is None:
        raise ValueError('Open a solid component before creating a pattern.')
    records, _, owners = component_occurrence_projection(graph)
    source = next(((key, record) for key, record in records.items()
                   if record.occurrence.identity == occurrence and record.occurrence.owner_definition_id is None
                   and graph.feature_step(key).kind == 'component_create'), None)
    if source is None:
        raise ValueError('Select one original local root component in the Browser.')
    key, record = source
    source_id = graph.latest_solid_id
    members = tuple(_source_members(record, owners, graph.body_names[source_id], graph.latest_solid.solids(), records=records))
    return records, key, record, source_id, members


def _prepare_pattern(graph, occurrence, placements):
    from UI.model.feature_graph import Feature

    records, key, record, source_id, members = _pattern_source(graph, occurrence)
    if len(members) * len(placements) > MAX_NEW_SOLIDS:
        raise ValueError('A component pattern can add up to 128 solid bodies.')
    occupied = [entry.occurrence.pose for entry in records.values()
                if entry.definition.identity == record.definition.identity]
    planned = [linked_record_offset(offset, rotation) for offset, rotation in placements]
    if any(same_linked_pose(pose, old) for pose in planned for old in occupied):
        raise ValueError('A linked occurrence already occupies a component pattern position.')

    additions = []
    for ordinal, (offset, rotation) in enumerate(placements, start=1):
        settings = {'component': key, 'original': occurrence, 'occurrence': uuid4().hex,
                    'members': list(members), 'offset': list(offset)}
        if rotation is not None:
            settings['rotation'] = list(rotation)
        feature = Feature.create(f'Component Pattern · {ordinal}', LINKED_KIND, settings, source_id)
        additions.append(feature)
        source_id = feature.id
    candidate = graph.inserting(len(graph.features), additions)
    for feature in additions:
        if feature.id not in candidate.results:
            raise ValueError(candidate.blocked.get(feature.id, 'Could not build the component pattern.'))
    return candidate, tuple(feature.id for feature in additions)



def prepare_path_component_pattern(graph, occurrence, spec):
    from UI.model.component_path_pattern import COMPONENT_PATH, component_path_locations

    if graph is None:
        raise ValueError('Open a solid component before creating a pattern.')
    return _prepare_associative_pattern(graph, occurrence, COMPONENT_PATH, spec,
                                        component_path_locations(spec, graph.results), 'Path Component Pattern')


def _prepare_associative_pattern(graph, occurrence, option, spec, placements, title, *, suppressed_slots=()):
    from dataclasses import replace
    from UI.model.component_path_pattern import pose_values
    from UI.model.feature_graph import Feature

    records, key, record, source_id, members = _pattern_source(graph, occurrence)
    if len(members) * len(placements) > MAX_NEW_SOLIDS:
        raise ValueError('A component pattern can add up to 128 solid bodies.')
    occupied = [entry.occurrence.pose for entry in records.values()
                if entry.definition.identity == record.definition.identity]
    for index, location in enumerate(placements, 1):
        if index in suppressed_slots:
            continue
        pose = pose_values(location)
        if any(same_linked_pose(pose, old) for old in occupied):
            raise ValueError('A linked occurrence already occupies a component pattern position.')
        occupied.append(pose)
    additions = []
    group = uuid4().hex
    for index in range(1, len(placements) + 1):
        row = {'component': key, 'original': occurrence, 'occurrence': uuid4().hex,
               'members': list(members), 'offset': [0., 0., 0.], option: {**spec, 'index': index, 'group': group}}
        feature = Feature.create(f'{title} · {index}', LINKED_KIND, row, source_id)
        additions.append(replace(feature, suppressed=True) if index in suppressed_slots else feature)
        source_id = feature.id
    candidate = graph.inserting(len(graph.features), additions)
    for feature in additions:
        if not feature.suppressed and feature.id not in candidate.results:
            raise ValueError(candidate.blocked.get(feature.id, 'Could not build the linked component pattern.'))
    return candidate, tuple(feature.id for feature in additions)



def _associative_group(graph, identity, option, validate, title):
    feature = graph.feature_step(identity)
    options = feature.parameters.get(option) if feature is not None and feature.kind == LINKED_KIND else None
    if options is None:
        raise ValueError(f'Choose a linked member of {title}.')
    validate(options)
    group = options['group']
    steps = tuple(step for step in graph.features if step.kind == LINKED_KIND
                  and isinstance(row := step.parameters.get(option), dict) and row.get('group') == group)
    initial = {key: value for key, value in options.items() if key not in ('index', 'group')}
    for index, step in enumerate(steps, 1):
        validate(step.parameters[option])
        args = step.parameters
        row = args[option]
        if (row['index'] != index
                or (index > 1 and step.input_id != steps[index - 2].id)
                or (step.id not in graph.results and not step.suppressed)
                or any(args[key] != feature.parameters[key] for key in ('component', 'original', 'members'))
                or {key: value for key, value in row.items() if key not in ('index', 'group')} != initial):
            raise ValueError('The original component pattern is incomplete; restore its members before editing.')
    if len(steps) != options['count'] - 1:
        raise ValueError('The original component pattern is incomplete; restore its members before editing.')
    return steps, initial


def component_path_group(graph, identity):
    from UI.model.component_path_pattern import COMPONENT_PATH, component_path_settings

    return _associative_group(graph, identity, COMPONENT_PATH, component_path_settings, 'a Component Pattern on Path')


def component_axis_group(graph, identity):
    from UI.model.component_axis_pattern import COMPONENT_AXIS_PATTERN, component_axis_settings

    return _associative_group(graph, identity, COMPONENT_AXIS_PATTERN, component_axis_settings,
                              'a Circular Component Pattern on a construction axis')


def _edit_associative_pattern(graph, steps, old, spec, option, locations, reference_error, *, using_body_names=False, suppressed_slots=None):
    from dataclasses import replace
    from UI.model.feature_graph import feature_dependencies

    if spec.get('count') != old['count']:
        raise ValueError('Editing preserves the original number of linked occurrences.')
    original_flags = {index for index, step in enumerate(steps, 1) if step.suppressed}
    flags = original_flags if suppressed_slots is None else _review_suppression_slots(suppressed_slots, len(steps))
    if spec == old and original_flags == flags:
        return graph
    prefix = graph.before(steps[0].id)
    if using_body_names:
        locations(spec, prefix.results, prefix.body_names)
    else:
        locations(spec, prefix.results)
    previous = {step.id for step in prefix.features}
    replacements = {}
    for index, step in enumerate(steps, 1):
        current = step.parameters[option]
        args = {**step.parameters, option: {**spec, 'group': current['group'], 'index': current['index']}}
        amended = replace(step, parameters=args, suppressed=index in flags)
        if not feature_dependencies(amended) <= previous:
            raise ValueError(reference_error)
        replacements[step.id] = amended
        previous.add(step.id)
    candidate = graph.replacing_many(replacements)
    deliberate = {identity for identity, step in replacements.items() if step.suppressed}
    newly_blocked = candidate.blocked.keys() - graph.blocked.keys() - deliberate
    if newly_blocked or any(step.id not in candidate.results and not replacements[step.id].suppressed for step in steps):
        raise ValueError('The edited pattern would leave an occurrence or later operation unresolved.')
    return candidate


def edit_path_component_pattern(graph, identity, spec):
    from UI.model.component_path_pattern import COMPONENT_PATH, component_path_locations

    steps, old = component_path_group(graph, identity)
    return _edit_associative_pattern(graph, steps, old, spec, COMPONENT_PATH, component_path_locations,
                                     'Choose a sketch path earlier than the pattern.')


def edit_axis_component_pattern(graph, identity, spec):
    from UI.model.component_axis_pattern import COMPONENT_AXIS_PATTERN, component_axis_locations

    steps, old = component_axis_group(graph, identity)
    return _edit_associative_pattern(graph, steps, old, spec, COMPONENT_AXIS_PATTERN, component_axis_locations,
                                     'Choose a construction axis earlier than the pattern.')


def _review_suppression_slots(value, size):
    if (not isinstance(value, (tuple, list, set, frozenset))
            or any(type(slot) is not int or not 1 <= slot <= size for slot in value)
            or len(set(value)) != len(value)):
        raise ValueError('Pattern suppression requires distinct saved copy positions.')
    if len(value) == size:
        raise ValueError('Keep at least one linked copy active.')
    return set(value)


def prepare_spatial_component_pattern(graph, occurrence, spec, *, suppressed_slots=()):
    from UI.model.component_spatial_pattern import SPATIAL_PATTERN, spatial_pattern_locations

    if graph is None:
        raise ValueError('Open a solid component before creating a pattern.')
    poses = spatial_pattern_locations(spec, graph.results, graph.body_names)
    flags = _review_suppression_slots(suppressed_slots, len(poses))
    return _prepare_associative_pattern(graph, occurrence, SPATIAL_PATTERN, spec, poses, 'Component Pattern',
                                        suppressed_slots=flags)


def spatial_component_pattern_group(graph, identity):
    from UI.model.component_spatial_pattern import SPATIAL_PATTERN, spatial_pattern_dependencies

    return _associative_group(graph, identity, SPATIAL_PATTERN, spatial_pattern_dependencies, 'a Component Pattern')


def edit_spatial_component_pattern(graph, identity, spec, *, suppressed_slots=None):
    from UI.model.component_spatial_pattern import SPATIAL_PATTERN, spatial_pattern_locations

    steps, old = spatial_component_pattern_group(graph, identity)
    return _edit_associative_pattern(graph, steps, old, spec, SPATIAL_PATTERN, spatial_pattern_locations,
                                     'Choose geometry earlier than the component pattern.', using_body_names=True,
                                     suppressed_slots=suppressed_slots)
