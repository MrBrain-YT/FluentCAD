"""Translate supported FluentCAD features into data for one local Fusion replay."""

import ast
import json
from pathlib import Path
import re
import sys
from uuid import uuid4

from UI.model.expressions import evaluate_expression
from UI.model.f3d_steps import design_steps
from UI.model.fusion_history_extrude import extrusion_step
from UI.model.fusion_history_profiles import sketch_curves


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


def _fillet_edges(graph, feature):
    """Use the resolved edge, including circular rims whose seam can move."""
    from math import isclose, tau
    from build123d import GeomType
    from UI.model.geometry_references import resolve_reference

    source = graph.results[feature.input_id]
    edges = source.edges()
    result = []
    for ref in feature.parameters['edges']:
        idx = resolve_reference(ref, source, feature.input_id,
                                body_names=graph.body_names.get(feature.input_id))
        edge = edges[idx]
        if edge.geom_type == GeomType.CIRCLE and isclose(edge.length, tau * edge.radius, rel_tol=1e-8):
            result.append(dict(circle=list(edge.arc_center), radius=edge.radius, length=edge.length,
                               normal=list(edge.normal())))
        else:
            vertices = [list(v) for v in edge.vertices()]
            if len(vertices) != 2:
                raise ValueError(f'Cannot identify this fillet edge: {feature.name}')
            result.append(dict(vertices=vertices, length=edge.length))
    return result


def _support(graph, feature, length):
    """Retain the evaluated right-handed frame, including an editor's U axis."""
    from UI.model.geometry_references import resolve_reference

    spec = feature.parameters
    if set(spec) - {'origin', 'normal', 'x_dir', 'face'}:
        raise ValueError(f'Unsupported construction plane: {feature.name}')
    plane = graph.results[feature.id]
    origin = list(plane.origin)
    normal = list(plane.z_dir)
    support = {'origin': origin, 'u': list(plane.x_dir), 'v': list(plane.y_dir), 'normal': normal}
    if 'face' in spec:
        source = graph.results[feature.input_id]
        index = resolve_reference(spec['face'], source, feature.input_id,
                                  body_names=graph.body_names.get(feature.input_id))
        face = source.faces()[index]
        support['face'] = {'area': face.area, 'center': list(face.center())}
        return {'frame': support, 'height': [0., '']}
    axis = max(range(3), key=lambda i: abs(normal[i]))
    if any(abs(normal[i]) > 1e-9 for i in range(3) if i != axis):
        return {'frame': support, 'height': [0., '']}
    support['axis'] = axis
    height = length(spec.get('origin', [0, 0, 0])[axis])
    return {'frame': support, 'height': height}


def _rectangle(spec):
    w, h = spec['width'], spec['height']
    corners = {k: [f'({w})*{x}', f'({h})*{y}'] for k, x, y in (
        ('A', -.5, -.5), ('B', .5, -.5), ('C', .5, .5), ('D', -.5, .5))}
    return {'points': corners, 'entities': [{'type': 'line', 'points': list('ABCDA')}]}


def history_plan(graph, *, multiple_bodies=False):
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

    active = design_steps(graph)
    if len(active) != sum(not feature.suppressed for feature in graph.features):
        raise ValueError('Rebuild all operations before exporting.')
    for feature in active:
        p = feature.parameters
        kind = feature.kind
        step = dict(kind=kind, id=feature.id, name=feature.name, source=feature.input_id)
        unsupported = ValueError(f'Unsupported history step: {feature.name} ({kind})')
        if kind == 'datum_plane':
            step.update(_support(graph, feature, length))
            planes.add(feature.id)
        elif kind in ('planar_sketch', 'rectangle_sketch'):
            if kind == 'rectangle_sketch':
                p = _rectangle(p)
                step['kind'] = 'planar_sketch'
            if feature.input_id not in planes or set(p) - {'points', 'entities', 'constraints'}:
                raise unsupported
            points, curves = sketch_curves(p, graph.results[feature.id], length)
            if not curves:
                raise ValueError(f'Empty sketch: {feature.name}')
            step.update(points=points, curves=curves)
            sketches[feature.id] = curves
        elif multiple_bodies and kind in ('revolve', 'loft', 'rectangular_pattern', 'circular_pattern', 'feature_pattern'):
            from UI.model.f3d_program import solid_step

            if not feature.solids:
                raise unsupported
            step['expected'] = [_signature(s) for s in feature.solids]
            step.update(solid_step(graph, feature, step, previous, length))
            previous = feature.id
        elif kind in ('extrude', 'primitive', 'fillet'):
            solids = feature.solids
            if not solids:
                raise unsupported
            step['expected'] = [_signature(s) for s in solids]
            if (kind == 'fillet' and multiple_bodies
                    and set(p) - {'radius', 'edges', 'reviewed_edges'}):
                from UI.model.f3d_variable import plan_step

                if feature.input_id != previous:
                    raise unsupported
                step.update(plan_step(graph, feature, step, length))
            elif kind == 'fillet':
                if (feature.input_id != previous or (not multiple_bodies and len(solids) != 1)
                        or set(p) - {'radius', 'edges', 'reviewed_edges'}):
                    raise unsupported
                step.update(radius=length(p['radius']), edges=_fillet_edges(graph, feature))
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
                    step.update(extrusion_step(feature, previous, sketches, length,
                                               solved=graph.results[feature.input_id]))
            previous = feature.id
        else:
            raise unsupported
        steps.append(step)
    if graph.latest_solid_id != previous or (previous is None and not sketches):
        raise ValueError('No complete sketch or solid timeline to replay.')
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
