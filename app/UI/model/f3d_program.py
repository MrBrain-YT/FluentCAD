"""Projection of native solid features onto the desktop document allocator.

The allocator supplies references, parameter scopes and distinct body records.
An operation owns one state, regardless of how many bodies it creates.
"""

from dataclasses import replace

from UI.model.feature_graph import Feature
from UI.model.loft_section_sources import loft_section_source


PATTERNS = ('rectangular_pattern', 'circular_pattern')
PROFILE_SOLIDS = ('extrude', 'revolve', 'loft')
SOLID_STEPS = (*PROFILE_SOLIDS, *PATTERNS, 'fillet')


def output_count(step):
    """A feature pattern edits its participant. A body pattern adds separate copies."""
    return step['copies'] if step['kind'] in PATTERNS and step['op'] == 'new_body' else 1


def solid_step(graph, feature, step, previous, length):
    kind = feature.kind
    args = feature.parameters
    if kind in (*PATTERNS, 'feature_pattern'):
        from UI.model.f3d_pattern import plan_step

        if feature.input_id != previous:
            raise ValueError(f'Expected a pattern of the current stock: {feature.name}')
        return plan_step(graph, feature, step, length)
    if args.get('base_id') != previous:
        raise ValueError(f'Expected the current stock for {feature.name}.')
    if kind == 'revolve':
        from UI.model.f3d_revolve import plan_step

        return plan_step(graph, feature)
    if kind == 'loft':
        from UI.model.f3d_loft import plan_step

        sections = [loft_section_source(pick) for pick in args['sections']]
        result = plan_step(graph, feature)
        result['profile_ids'] = sections
        result['source'] = sections[0]
        return result
    raise ValueError(f'Unsupported desktop operation: {kind}')


def allocate(features, feature, step, name, previous):
    """Use one temporary extrusion per output without adding duplicate sketches."""
    if step['kind'] in PATTERNS:
        count = output_count(step)
        source = next((f.id for f in reversed(features) if f.kind in ('planar_sketch', 'rectangle_sketch')), None)
    else:
        count, source = 1, step['source']
    if not source or not count:
        raise ValueError(f'Missing source sketch or empty result: {name}')
    for i in range(count):
        spec = dict(distance=1., base_id=previous)
        if i:
            row = Feature.create(f'Instance {feature.id} {i}', 'extrude', spec, source)
        else:
            row = replace(feature, kind='extrude', name=name, parameters=spec, input_id=source)
        features.append(row)
        previous = row.id
    return previous


def bindings(timeline, steps):
    """Associate each user operation with its allocated native feature IDs."""
    labels, copies, unused = {}, {}, set()
    sequence = iter(timeline)
    for step in steps:
        kind, key = step['kind'], step['id']
        if kind == 'fillet':
            continue
        placeholder = kind in PATTERNS or kind in PROFILE_SOLIDS
        keys = []
        for i in range(output_count(step)):
            node, actual, _ = next(sequence, (None, None, None))
            if actual != ('extrude' if placeholder else kind):
                raise ValueError(f'Missing Fusion scope for {step["name"]}.')
            keys.append(node)
            if kind in PATTERNS:
                labels[key, i] = node
                unused.add(node)
        labels[key] = keys[0]
        if kind in PATTERNS:
            copies[key] = keys
    if next(sequence, None):
        raise ValueError('Unbound Fusion history scope.')
    return labels, copies, unused
