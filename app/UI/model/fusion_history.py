"""Translate supported FluentCAD features into data for one local Fusion replay."""

import ast
import json
from pathlib import Path
import re
import sys
from uuid import uuid4

from UI.model.expressions import evaluate_expression
from UI.model.f3d_steps import design_steps


def _length(value, variables):
    """Keep unit-safe length expressions. Other valid input is resolved in mm."""
    mm = evaluate_expression(str(value), variables, expected='length')
    if not isinstance(value, str):
        return [mm, '']

    def render(node, dimensional=True):
        if isinstance(node, ast.Name) and node.id in variables and dimensional:
            return node.id
        if isinstance(node, ast.Constant) and type(node.value) in (float, int):
            return str(node.value) + (' mm' if dimensional else '')
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            return ('-' if isinstance(node.op, ast.USub) else '') + '(' + render(node.operand, dimensional) + ')'
        if isinstance(node, ast.BinOp) and type(node.op) in (ast.Add, ast.Sub, ast.Div, ast.Mult):
            op = {ast.Add: '+', ast.Sub: '-', ast.Div: '/', ast.Mult: '*'}[type(node.op)]
            left = render(node.left, dimensional)
            right = render(node.right, dimensional and op in ('+', '-'))
            return f'({left} {op} {right})'
        raise ValueError('unsupported expression')

    try:
        expr = render(ast.parse(value.strip(), mode='eval').body)
    except (ValueError, SyntaxError):
        expr = ''
    return [mm, expr]


def _signature(solid):
    box = solid.bounding_box()
    return [solid.volume, *box.min, *box.max]


def _edge_vertices(ref, body):
    # Stored local references use the enclosing body's normalized coordinates.
    box = body.bounding_box()
    vertices = ref['local']['vertices']
    if len(vertices) != 2:
        raise ValueError('Fillet needs two distinct edge endpoints.')
    return [[a + t * b for a, b, t in zip(box.min, box.size, p, strict=True)] for p in vertices]


def _sketch_curves(spec, length):
    """Expand FluentCAD polyline runs and retain named sketch points."""
    points = {k: [length(v) for v in pair] for k, pair in spec.get('points', {}).items()}
    corners = {}

    def point(raw):
        if isinstance(raw, str):
            if raw not in points or len(points[raw]) != 2:
                raise ValueError('Missing sketch point.')
            return raw
        if not isinstance(raw, (tuple, list)) or len(raw) != 2:
            raise ValueError('Expected a two-dimensional sketch point.')
        key = tuple(raw)
        if key not in corners:
            name = f'@vertex:{len(corners)}'
            if name in points:
                raise ValueError('Ambiguous sketch vertex.')
            points[name] = [length(v) for v in raw]
            corners[key] = name
        return corners[key]

    curves = []
    for entity in spec['entities']:
        shape = entity['type']
        if entity.get('construction') or entity.get('centerline'):
            raise ValueError('Construction geometry is unsupported in this profile.')
        if shape == 'line':
            run = [point(v) for v in entity['points']]
            curves.extend({'type': shape, 'points': [a, b]} for a, b in zip(run, run[1:]))
        elif shape == 'arc' and len(entity['points']) == 3:
            curves.append({'type': shape, 'points': [point(v) for v in entity['points']]})
        elif shape == 'circle':
            curves.append({'type': shape, 'center': point(entity['center']), 'radius': length(entity['radius'])})
        else:
            raise ValueError('Unsupported profile geometry.')
    return points, curves


def history_plan(graph):
    if graph is None or graph.blocked:
        raise ValueError('The design needs a complete, rebuilt feature history.')
    variables = graph.values_for()
    parameters = {k: variables[k] for k in graph.parameters if re.fullmatch('[a-zA-Z_][a-zA-Z_0-9]*', k)}
    if set(parameters) != set(variables):
        raise ValueError('The design needs simple named parameters.')
    steps = []
    previous = None
    planes = set()
    sketches = {}

    def length(x):
        return _length(x, variables)

    def coordinates(values):
        return [length(v)[0] for v in values]

    active = design_steps(graph)
    if len(active) != sum(not feature.suppressed for feature in graph.features):
        raise ValueError('Rebuild all operations before exporting.')
    for feature in active:
        p = feature.parameters
        kind = feature.kind
        step = dict(kind=kind, id=feature.id, name=feature.name, source=feature.input_id)
        unsupported = ValueError(f'Unsupported history step: {feature.name} ({kind})')
        if kind == 'datum_plane':
            origin = p.get('origin', [0, 0, 0])
            if set(p) - {'origin'} or len(origin) != 3 or coordinates(origin[:2]) != [0, 0]:
                raise unsupported
            step['height'] = length(origin[2])
            planes.add(feature.id)
        elif kind == 'planar_sketch':
            if feature.input_id not in planes or set(p) - {'points', 'entities'}:
                raise unsupported
            points, curves = _sketch_curves(p, length)
            step.update(points=points, curves=curves)
            sketches[feature.id] = curves
        elif kind in ('extrude', 'primitive', 'fillet'):
            solids = feature.solids
            if not solids:
                raise unsupported
            step['expected'] = [_signature(s) for s in solids]
            if kind == 'fillet':
                if feature.input_id != previous or len(solids) != 1 or set(p) - {'radius', 'edges'}:
                    raise unsupported
                body = feature.previous_solids[0]
                step.update(radius=length(p['radius']), edges=[_edge_vertices(e, body) for e in p['edges']])
            else:
                op = p.get('operation', 'new_body')
                if op not in ('new_body', 'cut', 'join', 'intersect'):
                    raise unsupported
                step['op'] = op
                if kind == 'primitive':
                    if (feature.input_id != previous or p['type'] not in ('box', 'cylinder')
                            or set(p) - {'type', 'dimensions', 'position', 'operation'}):
                        raise unsupported
                    dims = [length(d) for d in p['dimensions']]
                    center = [length(c) for c in p.get('position', [0, 0, 0])]
                    step.update(shape=p['type'], dims=dims, center=center, distance=dims[-1])
                else:
                    if (feature.input_id not in sketches or p.get('base_id') != previous
                            or not p.get('along_sketch_normal', True)
                            or set(p) - {'base_id', 'distance', 'along_sketch_normal', 'profiles', 'operation'}):
                        raise unsupported
                    curves = sketches[feature.input_id]
                    annulus = len(curves) == 2 and all(c['type'] == 'circle' for c in curves)
                    if p.get('profiles') and (not annulus or len(p['profiles']) != 1
                                              or p['profiles'][0].get('profile_index') != 0):
                        raise unsupported
                    step.update(distance=length(p['distance']), annulus=annulus)
            previous = feature.id
        else:
            raise unsupported
        steps.append(step)
    if not steps or previous is None or graph.latest_solid_id != previous:
        raise ValueError('No complete solid timeline to replay.')
    return {'version': 1, 'parameters': parameters, 'steps': steps}


def prepare_history(graph, target, directory, *, verify_source=None):
    """Prepare a script for an explicit, one-time run. No startup hook or network."""
    target = Path(target).absolute()
    if target.suffix.lower() != '.f3d' or target.exists() or target.is_symlink() or not target.parent.is_dir():
        raise ValueError('Choose an unused .f3d file name.')
    try:
        plan = history_plan(graph)
    except (IndexError, TypeError, KeyError) as exc:
        raise ValueError('Unsupported feature parameters for local Fusion history.') from exc
    plan['target'] = str(target)
    root = Path(sys._MEIPASS) if hasattr(sys, '_MEIPASS') else Path(__file__).resolve().parents[3]
    script = (root / 'integrations/fusion_archive/FluentCADHistory.py').read_bytes()
    name = 'FluentCAD_' + uuid4().hex[:8]
    manifest = {'autodeskProduct': 'Fusion360', 'type': 'script', 'author': 'FluentCAD',
                'description': {'': 'Rebuild the local FluentCAD history and export a single F3D.'},
                'version': '1.0.0', 'supportedOS': 'windows|mac', 'runOnStartup': False}
    content = json.dumps(plan, ensure_ascii=False, allow_nan=False)
    if verify_source:
        verify_source()
    folder = Path(directory) / name
    folder.mkdir(parents=True)
    try:
        (folder / 'history.json').write_text(content, encoding='utf-8')
        (folder / (name + '.py')).write_bytes(script)
        (folder / (name + '.manifest')).write_text(json.dumps(manifest), encoding='utf-8')
    except OSError:
        for filename in ('history.json', name + '.py', name + '.manifest'):
            (folder / filename).unlink(missing_ok=True)
        folder.rmdir()
        raise
    return folder
