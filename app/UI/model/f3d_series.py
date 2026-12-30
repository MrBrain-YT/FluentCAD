"""Author editable operations on a persistent body without any input F3D."""

from collections import Counter
from dataclasses import replace
import json
from math import isclose
from types import SimpleNamespace
from zipfile import ZipFile

import build123d as cad

from UI.model.expressions import evaluate_expression, expression_dependencies
from UI.model.f3d_chain import assemble
from UI.model.f3d_compile import (_dependencies, _depth, _operation, _parameters, _timeline_features,
                                  compile_history)
from UI.model.f3d_container import _DESIGN, _entry
from UI.model.f3d_kernel import encode
from UI.model.f3d_operation_check import fillets_match, pattern_matches, rotation_matches, sketch_source
from UI.model.f3d_program import allocate, output_count, PATTERNS, PROFILE_SOLIDS
from UI.model.f3d_records import Design
from UI.model.f3d_states import history
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fusion_f3d import _check_bodies, _convert
from UI.model.fusion_history import history_plan


def _driven(value, variables):
    if not variables:
        return False
    if isinstance(value, dict):
        return any(_driven(x, variables) for x in value.values())
    if isinstance(value, (tuple, list)):
        return any(_driven(x, variables) for x in value)
    if isinstance(value, str):
        try:
            return bool(expression_dependencies(value) & variables.keys())
        except ValueError:
            return False
    return False


def expand_primitives(graph, plan):
    """Lower boxes and cylinders to a workplane, profile and pad.

    Keep original result IDs and actual topology for subsequent face/edge
    references. An equivalent second OCCT boolean can reorder the edges.
    """
    if not any(s['kind'] == 'primitive' for s in plan['steps']):
        return graph, plan
    steps, features, results = [], [], graph.results.copy()
    for feature, step in zip(graph.features, plan['steps'], strict=True):
        if step['kind'] == 'primitive':
            spec = feature.parameters
            cx, cy, cz = spec.get('position', [0, 0, 0])
            dims = spec['dimensions']

            def shift(c, d, sign=-1):
                expr = f'({c})+({d})*{sign/2}'
                return expr if _driven([c, d], graph.parameters) else evaluate_expression(expr, expected='length')

            support = Feature.create(feature.name+' (Plane)', 'datum_plane',
                                     dict(origin=[0., 0., shift(cz, dims[-1])], normal=[0, 0, 1]))
            if step['shape'] == 'box':
                corners = [[shift(cx, dims[0], i), shift(cy, dims[1], j)]
                           for i, j in ((-1, -1), (1, -1), (1, 1), (-1, 1), (-1, -1))]
                shape = dict(type='line', points=corners)
            else:
                shape = dict(type='circle', center=[cx, cy], radius=dims[0])
            profile = Feature.create(feature.name+' (Sketch)', 'planar_sketch',
                                     dict(entities=[shape]), support.id)
            sketch_graph = FeatureGraph([support, profile], graph.parameters)
            features.extend(sketch_graph.features)
            steps.extend(history_plan(sketch_graph)['steps'])
            results.update(sketch_graph.results)
            feature = replace(feature, kind='extrude', input_id=profile.id,
                              parameters=dict(base_id=feature.input_id, operation=step['op'],
                                              distance=spec['dimensions'][-1]))
            step = dict(step, kind='extrude', source=profile.id, annulus=False)
        features.append(feature)
        steps.append(step)
    projected = SimpleNamespace(features=features, parameters=graph.parameters, results=results,
                                latest_solid=graph.latest_solid, body_names=graph.body_names,
                                feature_step=graph.feature_step)
    return projected, dict(plan, steps=steps)


def _layout(graph, plan, names):
    """Allocate desktop scopes, parameters and placements with simple closed loops.

    All curves, profile selections, tracking records, body data and undo
    states are subsequently generated from the original evaluated graph.
    """
    features = []
    previous = None
    dimensioned = set()
    for feature, step, name in zip(graph.features, plan['steps'], names, strict=True):
        kind = step['kind']
        spec, src = feature.parameters, feature.input_id
        if kind == 'fillet':
            if not step['radius'][1] and _driven(spec.get('radius'), graph.parameters):
                raise ValueError(f'Unsupported driving fillet expression: {name}')
            continue
        if kind == 'datum_plane':
            frame = step['frame']
            axis = frame.get('axis')
            other = [v for i, v in enumerate(spec.get('origin', ())) if i != axis]
            if (_driven([other, spec.get('normal'), spec.get('x_dir')], graph.parameters)
                    or (not step['height'][1] and _driven(spec.get('origin'), graph.parameters))):
                raise ValueError(f'Unsupported driving plane expression: {name}')
            src = None
            spec = dict(origin=frame['origin'], normal=frame['normal'], x_dir=frame['u'])
        elif kind == 'planar_sketch':
            if (feature.kind == 'rectangle_sketch' or _driven(spec, graph.parameters)
                    or any('value' in c for c in spec.get('constraints', ()))):
                kind = feature.kind
                dimensioned.add(feature.id)
            else:
                x = 20 * (len(features)+1)
                spec = dict(entities=[dict(type='line', points=[[x, 0], [x+2, 0], [x+2, 1], [x, 1], [x, 0]])])
        elif kind in ('revolve', 'loft', *PATTERNS):
            previous = allocate(features, feature, step, name, previous)
            continue
        elif kind == 'extrude':
            keep = {key: value for key, value in spec.items() if src in dimensioned
                    and (key == 'profiles' or key.startswith('profile_'))}
            spec = dict(distance=spec['distance'], base_id=previous, **keep)
            previous = feature.id
        else:
            raise ValueError(f'Unsupported solid operation: {name} ({kind})')
        features.append(replace(feature, kind=kind, name=name, parameters=spec, input_id=src))
    return FeatureGraph(features, graph.parameters), dimensioned


def _picked(picks, kind):
    return len(picks) == 1 and [p['kind'] for p in picks[0].get('resolved', ())] == [kind]


def _matches(step, operation, parameters, frames):
    kind, data = operation['kind'], operation['value']
    if kind == 'datum':
        if 'face' not in step['frame']:
            return True
        operand, = data['element']['value']['inputs']
        return _picked(operand['reference']['value']['picks']['value'], 'face')
    if kind in PROFILE_SOLIDS:
        if kind == 'extrude':
            normal = frames[step['source']]['normal']
            sense = max(normal, key=abs)
            if not isclose(_depth(data, parameters), step['distance'][0]*sense, abs_tol=1.e-8):
                return False
        if kind == 'revolve' and not rotation_matches(step, data, parameters):
            return False
        mode = data['output']['boolean']
        if step['op'] == 'new_body':
            return mode['kind'] == 'new_body'
        return (mode['kind'] == 'apply' and mode['op']['kind'] == step['op']
                and _picked(mode['targets']['picks']['value'], 'body'))
    if kind == 'fillet':
        return fillets_match(step, data, parameters)
    return kind == 'sketch'


def _verify(plan, decoded, before, radii, states, seeds):
    native = decoded['native']['f3d']
    design = decoded['design']
    bodies = {b['asm_body_key']: b['body'] for b in native['body_native_keys']}
    chain = {node['node_index']: node for node in native['asm_delta_states']}
    if (len(bodies) != len(native['body_native_keys']) or len(chain) != len(states)+1
            or set(bodies) != {slot for group in states for slot, _ in group}):
        raise ValueError('Missing F3D solid or rollback state.')
    index = 0
    for ordinal in range(len(states)+2, 1, -1):
        node = chain.pop(index)
        if node['state_id'] != ordinal:
            raise ValueError('Invalid F3D rollback chain.')
        index = node.get('next_ref')
    if chain or index is not None:
        raise ValueError('Unexpected F3D rollback state.')
    outputs = iter(tuple(bodies[slot] for slot, _ in group) for group in states)
    sketches = {}
    params, old = _parameters(design), _parameters(before)
    values = dict(params.values())
    deps = _dependencies(design, params)
    for name, sources in _dependencies(before, old).items():
        if sources and deps.get(name) != sources:
            raise ValueError(f'Changed expression in solid history: {name}')
    for name, value in (plan['parameters'] | radii).items():
        if not isclose(values[name], value, abs_tol=1.e-8):
            raise ValueError(f'Changed dimension in solid history: {name}')
    frames = {}
    kinds = {'datum_plane': 'datum', 'planar_sketch': 'sketch'}
    axes = Counter(s['source'] for s in plan['steps'] if s.get('axis_construction'))
    features = {}
    for step, feature in zip(plan['steps'], _timeline_features(design), strict=True):
        kind = step['kind']
        features[step['id']] = feature['id']
        op = _operation(feature)
        if kind in PATTERNS:
            copies = next(outputs, ())
            seed = bodies[seeds[step['id']]]
            body_pattern = step['op'] == 'new_body'
            target = seed if body_pattern else features[step['seed_id']]
            if (op['kind'] != 'pattern' or len(copies) != output_count(step) or (seed in copies) == body_pattern
                    or not pattern_matches(step, op['value'], params, target)):
                raise ValueError(f'Changed pattern or unresolved seed body: {step["name"]}')
            continue
        if kind in (*PROFILE_SOLIDS, 'fillet'):
            result, = next(outputs, ())
        if kind in PROFILE_SOLIDS and op['kind'] == kind:
            if kind == 'loft':
                profiles = [sketch_source(section['form']) for section in op['value']['sections']]
                expected = [sketches[key] for key in step['profile_ids']]
            else:
                profiles = [sketch_source(op['value']['profile'])]
                expected = [sketches[step['source']]]
            if profiles != expected:
                raise ValueError(f'Changed source sketch: {step["name"]}')
            if step['op'] != 'new_body':
                selection = op['value']['output']['boolean']['targets']['picks']['value']
                if not _picked(selection, 'body') or selection[0]['resolved'][0]['value'] != result:
                    raise ValueError(f'Incorrect participant body: {step["name"]}')
        if kind == 'datum_plane':
            frames[step['id']] = step['frame']
        elif kind == 'planar_sketch':
            frames[step['id']] = frames[step['source']]
            sketches[step['id']] = op['value']
            entities = [e for e in design['sketch_entities'] if e['sketch'] == op['value']]
            counts = Counter(e['definition']['value']['kind'] for e in entities)
            construction = sum(e.get('construction', False) for e in entities
                               if e['definition']['value']['kind'] == 'line')
            if construction < axes[step['id']]:
                raise ValueError(f'Missing construction axis: {step["name"]}')
            expected = Counter(c['type'] for c in step['curves'])
            # Cubic control polygons and ellipse axes are native sketch lines too.
            expected['line'] += 3*expected['spline'] + 2*expected['ellipse'] + axes[step['id']]
            expected['nurbs'] = expected.pop('spline', 0)
            counts.pop('point', None)
            if counts != expected:
                raise ValueError(f'Changed profile geometry: {step["name"]}')
        if op['kind'] != kinds.get(kind, kind) or not _matches(step, op, params, frames):
            raise ValueError(f'Changed operation or unresolved reference: {step["name"]}')


def compile_series(graph, plan, names, solids, target, russian):
    folder = target.parent
    layout, dimensioned = _layout(graph, plan, names)
    scopes = folder / 'scopes.f3d'
    compile_history(layout, history_plan(layout), [f.name for f in layout.features],
                    tuple(layout.latest_solid.solids()), scopes, russian)
    meta, bulk = (_DESIGN + part + 'Stream.dat' for part in ('Meta', 'Bulk'))
    with ZipFile(scopes) as archive:
        doc = Design(archive.read(meta), archive.read(bulk))
        states, radii, seeds = assemble(doc, graph, plan, names, dimensioned)
        snapshot, = [k for k in archive.namelist() if k.endswith('.smb')]
        rollback, = [k for k in archive.namelist() if k.endswith('.smbh')]
        updates = {snapshot: encode(solids), rollback: history(states)}
        updates[meta], updates[bulk] = doc.serialize()
        with ZipFile(target, 'x') as out:
            for info in archive.infolist():
                key = info.filename
                out.writestr(_entry(key, directory=info.is_dir()),
                             updates[key] if key in updates else archive.read(info))
    _convert(folder, target.name, 'checked.cadir', russian)
    before = json.loads((folder / 'readback.cadir').read_text(encoding='utf-8'))['design']
    after = json.loads((folder / 'checked.cadir').read_text(encoding='utf-8'))
    _verify(plan, after, before, radii, states, seeds)
    _convert(folder, target.name, 'checked.step', russian)
    _check_bodies(solids, cad.import_step(folder / 'checked.step').solids(), russian)
    return [s['kind'] for s in plan['steps']], names
