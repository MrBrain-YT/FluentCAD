"""Source-less CADIR v11 histories for the local cadmpeg 0.7.19 F3D writer.

The timeline holds one Sketch per source sketch and one Extrude per
new solid. Principal planes are referenced from each sketch's placement.
The geometry arena contains only the graph's evaluated world-space bodies.
"""

import json
from math import isclose
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy

from UI.model.expressions import expression_dependencies
from UI.model.f3d_cadir_parameters import Parameters, identifier, options, tag
from UI.model.f3d_cadir_sketch import Sketch, selection
from UI.model.feature_graph import resolve_parameters, sketch_profile_index
from UI.model.fusion_f3d import _convert, _executable


def _geometry(folder, solids, russian):
    # Independent copies prevent a shared topological edge crossing body owners.
    copies = [cad.Solid.cast(BRepBuilderAPI_Copy(s.wrapped, True, False).Shape()) for s in solids]
    if not cad.export_brep(cad.Compound(copies), folder / 'geometry.brep'):
        raise ValueError('Could not write solid geometry.')
    _convert(folder, 'geometry.brep', 'geometry.cadir', russian)
    with (folder / 'geometry.cadir').open(encoding='utf-8') as stream:
        document = json.load(stream)
    document.pop('source', None)
    document['native'] = {}
    # The BREP reader returns one body with a region per solid. Keep each
    # region's shells together and give every extrusion its own body.
    geometry = document['geometry']
    product, = document['model']['product_definitions']
    body, = geometry['bodies']
    regions = geometry['regions']
    if (document['ir_version'] != '11' or document['units']['length'] != 'millimeter'
            or product['bodies'] != [body['id']] or body['kind'] != 'solid'
            or len(regions) != len(solids) or any(r['body'] != body['id'] for r in regions)):
        raise ValueError('Expected one CADIR v11 millimeter solid region per body.')
    for i, region in enumerate(regions[1:], 2):
        key = f'fcad:model:body#{i:09d}'
        geometry['bodies'].append(dict(id=key, kind='solid'))
        product['bodies'].append(key)
        region['body'] = key
    return document


def _primitive(step, spec):
    """Expand a box or cylinder whose cap lies on a principal plane."""
    dims = [d[0] for d in step['dims']]
    center = [d[0] for d in step['center']]
    if any(expression_dependencies(str(x)) for x in spec.get('position', ())):
        raise ValueError('A parameterized primitive position needs a construction plane.')
    axes = (2, 0, 1) if step['shape'] == 'box' else (2,)
    for axis in axes:
        depth = dims[axis] if step['shape'] == 'box' else dims[1]
        if isclose(abs(center[axis]), depth/2, abs_tol=1.e-9, rel_tol=0):
            break
    else:
        raise ValueError('A primitive requires a cap on XY, XZ or YZ for an editable extrusion.')
    u, v = (axis + 1) % 3, (axis + 2) % 3
    basis = ((1, 0, 0), (0, 1, 0), (0, 0, 1))
    frame = dict(axis=axis, origin=(0, 0, 0), normal=basis[axis], u=basis[u], v=basis[v])
    raw = spec['dimensions']
    if step['shape'] == 'box':
        corners = [(center[u] + x*dims[u]/2, center[v] + y*dims[v]/2)
                   for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        points = {k: [[x, ''], [y, '']] for k, (x, y) in zip('ABCD', corners, strict=True)}
        curves = [dict(type='line', points=list(pair)) for pair in ('AB', 'BC', 'CD', 'DA')]
        rectangle = raw[u], raw[v], (center[u], center[v])
        profile = {}
        length = raw[axis]
    else:
        points = {'C': [step['center'][0], step['center'][1]]}
        curves = [dict(type='circle', center='C', radius=step['dims'][0])]
        profile = dict(points={'C': center[:2]}, entities=[dict(type='circle', center='C', radius=str(raw[0]))],
                       constraints=[dict(kind='fixed', entities=['C'], value=center[:2])])
        rectangle = None
        length = raw[1]
    return (dict(points=points, curves=curves), frame, profile, rectangle,
            length, depth, center[axis] < 0)


class _History:
    def __init__(self, graph, plan, names):
        self.graph = graph
        self.names = {n.casefold() for n in names}
        self.design = dict(features=[], sketches=[], sketch_entities=[], sketch_constraints=[])
        self.parameters = Parameters(graph.parameters, plan['parameters'])
        self.planes = {}
        self.sketches = {}
        self.count = 0

    def feature(self, name, kind, value):
        features = self.design['features']
        key = identifier('feature', len(features))
        features.append(dict(id=key, name=name, definition=dict(operation=tag(kind, value))))
        return key

    def extra_name(self, name):
        i = 2
        candidate = name
        while candidate.casefold() in self.names:
            candidate = f'{name} ({i})'
            i += 1
        self.names.add(candidate.casefold())
        return candidate

    def sketch(self, name, step, frame, spec, rectangle):
        owner = self.feature(name, 'sketch', identifier('sketch', len(self.design['sketches'])))
        return Sketch(self.design, owner, step, frame, spec, self.parameters, rectangle=rectangle)

    def extrusion(self, name, profile, distance, reversed_direction):
        direction = tag('profile_normal')
        if reversed_direction:
            direction['reversed'] = tag('literal', True)
        operation = dict(profile=profile, direction=direction, origin=tag('profile_plane'),
                         span=tag('between', start=tag('at_origin'), end=tag('amount', distance)),
                         output=dict(body=tag('solid'), boolean=tag('new_body')), **options())
        self.feature(name, 'extrude', operation)
        self.count += 1

    def add(self, step, name, feature):
        spec = feature.parameters
        kind = step['kind']
        if kind == 'datum_plane':
            frame = step['frame']
            if 'axis' not in frame or 'face' in frame:
                raise ValueError('cadmpeg requires a plane parallel to XY, XZ or YZ without face references.')
            if any(expression_dependencies(str(x)) for key in ('origin', 'normal', 'x_dir')
                   for x in spec.get(key, ())):
                raise ValueError('cadmpeg cannot preserve a parameterized sketch support.')
            self.planes[step['id']] = frame
        elif kind == 'planar_sketch':
            frame = self.planes[step['source']]
            rectangle = None
            if feature.kind == 'rectangle_sketch':
                rectangle = spec['width'], spec['height'], (0, 0)
            self.sketches[step['id']] = self.sketch(name, step, frame, spec, rectangle)
        elif kind in ('extrude', 'primitive'):
            if step['op'] != 'new_body':
                raise ValueError(f'cadmpeg cannot preserve {step["op"]} on an existing body.')
            if kind == 'primitive':
                profile, frame, data, rectangle, raw, value, reverse = _primitive(step, spec)
                sketch = self.sketch(self.extra_name(name + ' (Sketch)'), profile, frame, data, rectangle)
                self.extrusion(name, selection(tag('sketch', sketch.id)),
                               self.parameters.dimension(raw, value), reverse)
            else:
                self.extrude(step, name, spec)
            if self.count != len(step['expected']):
                raise ValueError('Expected one independent new body per selected region.')
        else:
            raise ValueError(f'cadmpeg cannot write an editable {kind} operation.')

    def extrude(self, step, name, spec):
        sketch = self.sketches[step['source']]
        if sketch.offset:
            raise ValueError('cadmpeg can extrude only on an origin plane. An offset would freeze the history.')
        solved = self.graph.results[step['source']]
        if hasattr(solved, 'profiles'):
            picks = spec.get('profiles', [spec])
            profiles = [sketch.region(solved.profiles[sketch_profile_index(solved, pick)]) for pick in picks]
        else:
            profiles = [selection(tag('sketch', sketch.id))]
        value = step['distance'][0]
        shared = step['id'] if len(profiles) > 1 else False
        length = self.parameters.dimension(spec['distance'], value, shared=shared)
        for i, profile in enumerate(profiles, 1):
            title = name if i == 1 else self.extra_name(f'{name} ({i})')
            self.extrusion(title, profile, length, value * sketch.sense < 0)

    def populate(self, document):
        design = document['design']
        design.update(self.design, parameters=self.parameters.records)
        product, = document['model']['product_definitions']
        for parameter in design['parameters']:
            parameter['scope'] = product['id']
        members = [tag('feature', f['id']) for f in design['features']]
        root = identifier('container', 0)
        timeline = dict(id=root, kind='timeline', members=members, folders=[], rollback=tag('end'))
        design['containers'] = [tag('ordered', timeline)]
        state = dict(at=tag('after', members[-1]), bodies=product['bodies'], poses=[], status='current')
        design['scopes'] = [dict(definition=product['id'], roots=[root], active_arrangements=[],
                                 occurrences={}, current=[state], unproduced=[])]


def synthesize(folder, document):
    """The CLI can turn a valid CADIR into a frozen Base Feature and return success."""
    design = document['design']
    with (folder / 'history.cadir').open('w', encoding='utf-8') as stream:
        json.dump(document, stream, allow_nan=False, ensure_ascii=False, separators=(',', ':'))
    env = os.environ.copy()
    if hasattr(sys, '_MEIPASS') and sys.platform == 'linux':
        env['LD_LIBRARY_PATH'] = env.get('LD_LIBRARY_PATH_ORIG', '')
    args = [_executable(), 'convert', 'history.cadir', '-o', 'preview.f3d',
            '--no-salvage', '--report', 'report.json']
    try:
        result = subprocess.run(args, cwd=folder, env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=180,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError('CADIR verification timed out.') from exc
    if result.returncode:
        raise ValueError('cadmpeg rejected the history. ' + result.stderr.decode('utf-8', 'replace')[-600:])
    report = json.loads((folder / 'report.json').read_text(encoding='utf-8'))
    export = report['export']
    if (report['status'] != 'ok' or report['check_report']['findings']
            or (report.get('decode_report') or {}).get('losses')):
        raise ValueError('cadmpeg failed to read the complete CADIR history.')
    # The neutral writer supplies its own record stamps and display defaults,
    # and uses the model tolerance in place of BREP's per-face tolerances.
    # Nothing else (in particular, a flattened formula) may disappear.
    for loss in export['losses']:
        code = loss['code']['value']['code']
        message = loss['message']
        if code in ('writer.source-association-omitted', 'record.residual-unavailable'):
            continue
        if code == 'writer.geometry-omitted' and 'face tolerance or coedge use curve' in message:
            continue
        if code == 'value.unwritable' and 'source did not record their visibility' in message:
            continue
        if code == 'writer.sketch-support-substituted' and 'on construction plane' in message:
            # Only literal offset supports are emitted. The generated offset
            # plane precedes its sketch and has the same signed elevation.
            continue
        raise ValueError(f'{code} — {message}')
    lowered = export['lowering']
    if (lowered['freeze_boundaries']
            or {f['source_feature'] for f in lowered['features'] if f['outcome'] == 'editable'}
            != {f['id'] for f in design['features']}):
        raise ValueError('cadmpeg could not preserve every operation as editable.')
    return folder / 'preview.f3d'


def build_document(graph, plan, names, folder, *, russian=False):
    """Build the neutral design before binding desktop work planes."""
    try:
        steps = plan['steps']
        features = [f for f in graph.features if not f.suppressed]
        if (plan['version'] != 1 or len(names) != len(steps)
                or getattr(graph, 'blocked', None) or resolve_parameters(graph.parameters) != plan['parameters']
                or any(not isinstance(n, str) or not n.strip() for n in names)
                or len({n.casefold() for n in names}) != len(names)
                or [(s['id'], s['source']) for s in steps] != [(f.id, f.input_id) for f in features]):
            raise ValueError('Expected matching rebuilt features, history plan and unique names.')
        history = _History(graph, plan, names)
        for step, feature, name in zip(steps, features, names, strict=True):
            try:
                expected = 'planar_sketch' if feature.kind == 'rectangle_sketch' else feature.kind
                if step['kind'] != expected:
                    raise ValueError(f'Expected a rebuilt {expected} operation.')
                history.add(step, name, feature)
            except (ValueError, KeyError, TypeError, IndexError) as exc:
                raise ValueError(f'{name} ({step["kind"]}) — {exc}') from exc
        unused = set(history.planes) - {s['source'] for s in steps if s['kind'] == 'planar_sketch'}
        if unused:
            raise ValueError('An unused construction plane has no editable item in cadmpeg.')
        if not history.count:
            raise ValueError('cadmpeg 0.7.19 omits sketches in a design without solid bodies.')
        solids = list(graph.latest_solid.solids())
        if len(solids) != history.count:
            raise ValueError('The rebuilt body count does not match the extrusion history.')
        document = _geometry(folder, solids, russian)
        history.populate(document)
        return document
    except (KeyError, TypeError, IndexError, ValueError) as exc:
        message = 'Не удалось сохранить историю CADIR' if russian else 'Cannot write CADIR history'
        raise ValueError(f'{message}. {exc}') from exc


def write_cadir(graph, plan, names, folder, *, russian=False) -> Path:
    """Write one self-contained .cadir under folder, rejecting lossy histories."""
    folder = Path(folder)
    with TemporaryDirectory(dir=folder) as temp:
        work = Path(temp)
        document = build_document(graph, plan, names, work, russian=russian)
        synthesize(work, document)
        return (work / 'history.cadir').rename(folder / f'history-{uuid4().hex}.cadir')
