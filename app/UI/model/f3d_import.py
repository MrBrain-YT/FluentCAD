"""Read a single-component binary Fusion design into editable FeatureGraph steps.

cadmpeg supplies CADIR v11, including the original selection records. Only
the input bytes are handed to the codec. No source file or companion is used.
"""

from collections import defaultdict
from io import BytesIO
import json
from math import isfinite, isclose, radians
import os
from pathlib import Path
import re
import struct
import subprocess
from tempfile import TemporaryDirectory
import zipfile
from zipfile import BadZipFile, ZipFile
import zlib

import build123d as cad

from UI.model.f3d_desktop import _PATH
from UI.model.f3d_import_sketch import Sketch, frame, plane_args, require, vector
from UI.model.f3d_timeline import _FEATURES, _Reader, _SEGMENT, _records, _timeline, display_steps
from UI.model.feature_graph import Feature, FeatureGraph, resolve_parameters
from UI.model.fusion_f3d import _check_bodies, _executable
from UI.model.geometry_references import make_reference, resolve_reference


_LIMIT = 64 * 1024 * 1024
_IDENTITY = '90055C05-546C-4EE7-B3C9-3DD922AD0C9C'


def _design_stream(data, archive, key):
    info = archive.getinfo(key)
    if info.compress_type != 93 or hasattr(zipfile, 'ZIP_ZSTANDARD'):
        return archive.read(key)
    # Python 3.12 cannot read Fusion's Zstandard ZIP members. Use only the
    # library bundled with our own CAD kernel, never a path from the archive.
    import ctypes
    import OCP

    folder = Path(OCP.__file__).resolve().parent.parent / 'cadquery_ocp.libs'
    libraries = list(folder.glob('zstd-*.dll' if os.name == 'nt' else 'libzstd-*.so*'))
    if len(libraries) != 1:
        return None
    try:
        decode = ctypes.CDLL(str(libraries[0])).ZSTD_decompress
    except (AttributeError, OSError):
        return None
    decode.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
    decode.restype = ctypes.c_size_t
    offset = info.header_offset + 30 + sum(struct.unpack_from('<HH', data, info.header_offset + 26))
    payload = data[offset:offset+info.compress_size]
    output = ctypes.create_string_buffer(info.file_size)
    require(decode(output, info.file_size, payload, len(payload)) == info.file_size
            and zlib.crc32(output) == info.CRC, 'corrupt compressed design stream')
    return output.raw


def _archive(data):
    require(isinstance(data, bytes) and 22 <= len(data) <= _LIMIT and data.startswith(b'PK\x03\x04'),
            'expected a binary F3D ZIP up to 64 MiB')
    # Bound the central directory before ZipFile constructs one object per entry.
    end = data.rfind(b'PK\x05\x06', max(0, len(data)-65557))
    require(0 <= end <= len(data)-22, 'missing ZIP directory')
    disk, start, count, total, size, offset, comment = struct.unpack_from('<4H2IH', data, end+4)
    require(disk == start == 0 and count == total <= 4096 and size <= 2*1024*1024
            and offset+size == end and end+22+comment == len(data), 'invalid ZIP directory bounds')
    with ZipFile(BytesIO(data)) as archive:
        entries = archive.infolist()
        require(len(entries) == count and sum(e.file_size for e in entries) <= 4*_LIMIT,
                'invalid archive size or count')
        names = set()
        next_offset = offset
        for e in sorted(entries, key=lambda entry: entry.header_offset, reverse=True):
            name = e.filename
            require(name.casefold() not in names and e.orig_filename == name and '\\' not in name
                    and ':' not in name and not {'', '.', '..'}.intersection(name.rstrip('/').split('/')),
                    'duplicate or unsafe archive entry')
            names.add(name.casefold())
            # 93 is Zstandard, supported by cadmpeg even on Python 3.12.
            require(not e.flag_bits & 1 and e.compress_type in (0, 8, 93)
                    and 0 <= e.header_offset < offset and e.header_offset+30+e.compress_size <= offset
                    and e.file_size <= _LIMIT, 'encrypted, oversized or invalid ZIP entry')
            sig, _, flags, method, _, _, _, _, _, length, extra = struct.unpack_from(
                '<4s5H3I2H', data, e.header_offset)
            start = e.header_offset + 30
            require(sig == b'PK\x03\x04' and flags == e.flag_bits and method == e.compress_type
                    and start + length + extra + e.compress_size <= next_offset
                    and data[start:start+length].decode('utf8' if flags & 0x800 else 'cp437') == name,
                    'overlapping or inconsistent local ZIP header')
            next_offset = e.header_offset
        # Older Fusion designs store the same pair under Design1. Keep the
        # single-segment invariant even when both conventions are present.
        asset = _SEGMENT.split('/')[0] + '/'
        segments = {e.filename.rsplit('/', 1)[0] + '/' for e in entries if re.search(
            r'/(?:FusionDesignSegmentType|Design)\d+/(?:Meta|Bulk)Stream\.dat$', e.filename)}
        require(len(segments) == 1 and segments <= {_SEGMENT, asset + 'Design1/'},
                'expected one active Fusion Design segment')
        segment, = segments
        keys = [segment + part + 'Stream.dat' for part in ('Meta', 'Bulk')]
        require({'Manifest.dat', asset + 'Manifest.dat', *keys} <= set(archive.namelist()),
                'missing active Fusion Design streams')
        require(all(0 < archive.getinfo(k).file_size <= _LIMIT for k in keys), 'empty Design stream')
        streams = tuple(_design_stream(data, archive, k) for k in keys)
        return streams if all(streams) else None


def _convert(data, folder, kind):
    codec = _executable()
    require(codec.is_file(), 'the local cadmpeg F3D codec is missing')
    target = folder / ('decoded.' + kind)
    env = os.environ.copy()
    if os.name == 'posix' and 'LD_LIBRARY_PATH_ORIG' in env:
        env['LD_LIBRARY_PATH'] = env['LD_LIBRARY_PATH_ORIG']
    with target.open('xb') as output, (folder / (kind + '.log')).open('w+b') as log:
        result = subprocess.run(
            [codec, 'convert', '-', '--from', 'f3d', '--to', kind, '--full-decode', '--no-salvage',
             '--limits', 'service', '--reject-errors', '--reject-lossy', '--reject-lossy-floor', 'error'],
            cwd=folder, env=env, input=data, stdout=output, stderr=log, timeout=90,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode:
            log.seek(max(0, log.tell()-512))
            raise ValueError(f"F3D {kind} decode failed: {log.read().decode('utf-8', 'replace').strip()}")
        require(0 < output.tell() <= 2*_LIMIT, f'empty or oversized {kind} output')
    return target


def _number(value):
    require(type(value) in (int, float) and isfinite(value) and abs(value) <= 1.e9, 'invalid dimension')
    return value


def _index(entries):
    result = {item['id']: item for item in entries}
    require(len(result) == len(entries), 'duplicate CADIR identity')
    return result


def _negative(value):
    return f'-({value})' if isinstance(value, str) else -value


class _Parameters:
    def __init__(self, records):
        self.items = _index(records)
        self.values = {}
        self.expressions = {}
        linked = set()
        for item in records:
            require(item['value']['kind'] == 'number' or (item['value']['kind'] == 'integer'
                    and item['kind']['kind'] == 'integer' and type(item['value']['value']) is int),
                    'non-numeric parameter')
            value = _number(item['value']['value'])
            definition = item['definition']
            require(definition['kind'] == 'expression' and definition['value']['kind'] == 'neutral',
                    f"parameter definition {item['name']}")
            expr = definition['value']['value']
            require(not expr['measures'] and len(expr['text']) <= 1024, 'measured or oversized expression')
            self.values[item['id']] = value
            for ref in expr['refs']:
                require(ref['target']['kind'] == 'parameter', 'parameter reference')
                linked.add(ref['target']['value'])
            # Fusion can store a directly used named length on the feature
            # itself. Keep its name even if no other expression references it.
            named_length = (item['kind'].get('value', {}).get('length') == 1
                            and not re.fullmatch(r'd\d+', item['name']))
            if expr['refs'] or not item.get('owner') or named_length:
                linked.add(item['id'])
        for key in sorted(linked):
            item = self.items[key]
            name = item['name']
            require(name.isidentifier() and name not in self.expressions, 'invalid or duplicate parameter name')
            expr = item['definition']['value']['value']
            text = expr['text'].replace('[mm]', '').replace('[deg]', f'*{radians(1)}')
            require(re.fullmatch(r'[\d$eE+*/.() \-]+', text), f'unsupported expression for {name}')

            def replace(match):
                ref = expr['refs'][int(match[1])]['target']['value']
                return self.items[ref]['name']

            self.expressions[name] = re.sub(r'\$(\d+)', replace, text) if expr['refs'] else self.values[key]
            self.values[key] = name
        resolved = resolve_parameters(self.expressions)
        for key in linked:
            item = self.items[key]
            require(isclose(resolved[item['name']], item['value']['value'], abs_tol=1.e-7),
                    f"stale parameter {item['name']}")

    def __call__(self, ref):
        kind = ref['kind']
        if kind == 'literal':
            return _number(ref['value'])
        require(kind in ('parameter', 'negated'), f'dimension {kind}')
        value = self.values[ref['value']]
        return _negative(value) if kind == 'negated' else value


def _timeline_steps(design, native, streams):
    require(not native.get('design_intent_failures'), 'codec reported an undecoded design operation')
    require(len(design['scopes']) == len(design['containers']) == 1, 'multiple components or timelines')
    scope, container = design['scopes'][0], design['containers'][0]
    timeline = container['value']
    require(container['kind'] == 'ordered' and timeline['kind'] == 'timeline'
            and scope['roots'] == [timeline['id']] and not scope['occurrences']
            and timeline['rollback']['kind'] == 'end', 'assembly or rolled-back timeline')
    features = _index(design['features'])
    scopes = _index(native['design_parameter_scopes'])
    require(0 < len(features) <= 512 and len(timeline['members']) == len(scopes) == len(features),
            'empty, incomplete or oversized feature timeline')
    rows = []
    for member in timeline['members']:
        require(member['kind'] == 'feature', f"timeline member {member['kind']}")
        feature = features.pop(member['value'])
        record = scopes.pop(feature['native_ref'])
        flags = record['tail_flags']
        require(not (flags['rolled_back'] or flags['unevaluated'] or any(flags['suppression']))
                and feature.get('suppressed', dict(kind='literal', value=False)) == dict(kind='literal', value=False),
                f"suppressed or unevaluated {record['kind']}")
        operation = feature['definition']['operation']
        if operation['kind'] == 'stored':
            raise ValueError('F3D Base Feature contains stored geometry without editable operation history.')
        require(operation['kind'] in ('sketch', 'datum', 'extrude', 'fillet', 'revolve', 'loft', 'pattern'),
                f"feature {record['kind']} ({operation['kind']})")
        if operation['kind'] != 'pattern' and isinstance(operation['value'], dict):
            require(not operation['value'].get('native_options') and not operation['value'].get('source_settings'),
                    f"additional {record['kind']} options")
        rows.append((feature, record, operation))
    # The neutral feature list is a projection. Cross-check every recognized
    # binary feature class even for streams compressed with Zstandard.
    declared = {}
    for item in native['design_types']:
        guid = item['type_guid'].upper()
        if guid in _FEATURES and item['entity_ids']:
            kind, version = _FEATURES[guid]
            require(item['version'] == version, f"{kind} class v{item['version']}")
            for index in item['entity_ids']:
                require(index not in declared, 'duplicate native feature index')
                declared[index] = kind
    require(len(declared) == len(rows) and all(
        declared.get(record['record_index']) == _feature_class(op) for _, record, op in rows),
        'native feature classes and decoded history disagree')
    if streams:
        records, roots = _records(*streams)
        binary = _timeline(records, roots)
        require([(obj, kind) for obj, kind, _ in binary] ==
                [(r['record_index'], _feature_class(op)) for _, r, op in rows],
                'binary timeline and decoded features differ')
    else:
        records = {}
    return rows, records


def _reference(graph, kind, witness):
    shape = graph.latest_solid
    require(shape is not None, f'{kind} selection without a solid')
    if kind == 'edge':
        point = cad.Vertex(*vector(witness['point']))
        ends = [cad.Vertex(*vector(p)) for p in witness['endpoints']]
        require(len(ends) == 2, 'edge endpoints')
        closed = ends[0].distance_to(ends[1]) < 1.e-6
        matches = [i for i, edge in enumerate(shape.edges()) if edge.is_closed == closed
                   and edge.distance_to(point) < 1.e-6 and all(edge.distance_to(p) < 1.e-6 for p in ends)
                   and (closed or all(min(v.distance_to(p) for p in ends) < 1.e-6 for v in edge.vertices()))]
    else:
        surface = witness['surface']
        require(surface['kind'] == 'plane', 'non-planar face support')
        origin, normal = vector(surface['origin']), vector(surface['normal'])
        matches = [i for i, face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.PLANE
                   and face.normal_at().dot(normal) > 1-1.e-8 and abs((face.center()-origin).dot(normal)) < 1.e-6]
    require(len(matches) == 1, f'ambiguous or missing {kind} selection')
    key = graph.latest_solid_id
    return make_reference(key, shape, kind, matches[0], graph.body_names[key])


def _variable_law(graph, reference, witness, size, dimension):
    """Map the native chain direction to the radius editor's own start end."""
    from UI.model.fillet_radius_law import (
        ARC_RADIUS_LAW, MAX_RADIUS_POINTS, radius_point_endpoints, single_edge_contour,
    )
    points = size['points']
    require(set(size) == {'points'} and 2 <= len(points) <= MAX_RADIUS_POINTS + 2, 'variable radius stations')
    law = []
    for point in points:
        at = point['at']
        require(at['kind'] == 'parameter' and at['value']['along'] == dict(kind='chain'),
                'non-chain radius point')
        law.append((dimension(at['value']['fraction']), dimension(point['value'])))
    require(law[0][0] == 0 and law[-1][0] == 1, 'incomplete variable radius law')
    shape, key = graph.latest_solid, graph.latest_solid_id
    index = resolve_reference(reference, shape, key, body_names=graph.body_names[key])
    edge = shape.edges()[index]
    require(not edge.is_closed, 'closed variable fillet')
    arc = edge.geom_type == cad.GeomType.CIRCLE
    if len(law) > 2 or arc:
        start, _ = radius_point_endpoints(shape, index, circular=arc)
    else:
        from OCP.BRep import BRep_Tool
        from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
        builder = BRepFilletAPI_MakeFillet(shape.wrapped)
        contour = single_edge_contour(builder, edge)
        start = BRep_Tool.Pnt_s(builder.FirstVertex(contour)).Coord()
    reverse = (cad.Vector(*start) - vector(witness['endpoints'][0])).length > 1.e-6
    if reverse:
        law.reverse()
    args = dict(radius=law[0][1], end_radius=law[-1][1])
    if arc:
        args[ARC_RADIUS_LAW] = True
    if len(law) > 2:
        stations = []
        for fraction, radius in law[1:-1]:
            if isinstance(fraction, str):
                percent = f'(1-({fraction}))*100' if reverse else f'({fraction})*100'
            else:
                percent = (1-fraction if reverse else fraction)*100
            stations.append(dict(position_percent=percent, radius=radius))
        args['radius_points'] = stations
    return args


def _fillet(graph, name, value, dimension):
    require(not any(value['controls'].values()), 'fillet corner, limit or transition')
    groups = []
    for group in value['sets']:
        require(group['kind'] == 'edges' and not any(group['hold']), 'non-edge or held fillet')
        section = group['section']
        size = section['size']
        require(size['kind'] in ('radius', 'variable') and section['profile']['kind'] == 'circular'
                and dimension(section.get('weight', dict(kind='literal', value=1))) == 1, 'fillet section')
        selection = group['edges']
        picks = selection['picks']
        require(selection['at']['kind'] == 'input' and picks['kind'] == 'rule'
                and not picks['value']['excluded'], 'fillet edge rule')
        witnesses = []
        for term in picks['value']['terms']:
            require(term['rule']['kind'] == 'explicit' and term['propagation']['kind'] == 'off',
                    'propagated fillet')
            witnesses.extend(seed['witness'] for seed in term['seeds'])
        edges = [_reference(graph, 'edge', w) for w in witnesses]
        require(edges, 'empty fillet selection')
        if size['kind'] == 'variable':
            require(len(edges) == 1, 'variable fillet on multiple edges')
            law = _variable_law(graph, edges[0], witnesses[0], size['value'], dimension)
        else:
            law = dict(radius=dimension(size['value']))
        groups.append(dict(edges=edges, reviewed_edges=True, **law))
    require(groups, 'empty fillet set')
    args = groups[0] if len(groups) == 1 and 'end_radius' not in groups[0] else dict(edge_groups=groups)
    return Feature.create(name, 'fillet', args, graph.latest_solid_id)


def _datum(graph, name, value, dimension):
    element = value['element']
    require(element['kind'] == 'plane', f"datum {element['kind']}")
    spec = element['value']
    require(len(spec['inputs']) == 1 and not spec['after'], 'compound work plane')
    relation, = spec['inputs']
    require(relation['role']['relation']['kind'] == 'offset', 'work plane method')
    amount = dimension(relation['value']['value'])
    picks = relation['reference']['value']['picks']
    require(picks['kind'] == 'named' and len(picks['value']) == 1, 'work plane support')
    pick, = picks['value']
    plane = frame(spec['resolved'])
    args = plane_args(plane)
    base = None
    if pick['target']['kind'] == 'native':
        require(amount == 0, 'offset from a body face')
        args['face'] = _reference(graph, 'face', pick['witness'])
        base = graph.latest_solid_id
    else:
        require(pick['target']['kind'] == 'principal', 'work plane reference')
        if isinstance(amount, str):
            axis = next((i for i, v in enumerate(plane.z_dir) if abs(v) > 1-1.e-9), None)
            require(axis is not None, 'non-principal plane parameter')
            args['origin'][axis] = amount if args['normal'][axis] > 0 else _negative(amount)
    return Feature.create(name, 'datum_plane', args, base)


def _extrude(graph, name, value, record, sketches, dimension, bodies):
    native = record['extrude_profile']
    require(native['record_index'] in record['reference_members'], 'unlinked extrusion profile')
    feature, sketch = sketches[native['entity_id']]
    solved = graph.results[feature.id]
    picks = sketch.profiles(solved, native['region_selection'])
    direction, span = value['direction'], value['span']
    require(record['extrude_prologue']['extent'] == 'one_sided_distance'
            and record['extrude_prologue']['solid_operation'], 'unsupported native extrusion extent')
    taper = record.get('fixed_extrude_parameters', {}).get('taper_angle')
    require(not taper or taper['value'] == 0, 'tapered extrusion')
    require(direction['kind'] == 'profile_normal' and direction['reversed']['kind'] == 'literal'
            and value['origin']['kind'] == 'profile_plane' and span['kind'] == 'between'
            and span['start']['kind'] == 'at_origin' and span['end']['kind'] == 'amount',
            'extrusion direction, start or extent')
    require(not (set(value) - {'profile', 'direction', 'origin', 'span', 'output', 'native_options',
                               'source_settings'}), 'additional extrusion options')
    amount = dimension(span['end']['value'])
    if direction['reversed']['value']:
        amount = _negative(amount)
    output = value['output']
    require(output['body']['kind'] == 'solid', 'non-solid extrusion')
    boolean = output['boolean']
    args = dict(distance=amount, along_sketch_normal=True)
    if boolean['kind'] == 'new_body':
        operation = 'new_body'
    else:
        require(boolean['kind'] == 'apply' and graph.latest_solid is not None, 'missing extrusion stock')
        operation = boolean['op']['kind']
        require(operation in ('cut', 'join', 'intersect'), f'extrusion boolean {operation}')
        if len(graph.latest_solid.solids()) > 1:
            from UI.model.extrude_cut_scope import CUT_TARGETS, INTERSECT_TARGETS
            targets = boolean['targets']
            require(operation in ('cut', 'intersect') and targets['kind'] == 'selected'
                    and targets['at']['kind'] == 'input' and targets['picks']['kind'] == 'named',
                    'ambiguous extrusion body scope')
            names = []
            for pick in targets['picks']['value']:
                target, = pick['resolved']
                require(target['kind'] == 'body', 'non-body extrusion target')
                names.append(bodies[target['value']])
            field = CUT_TARGETS if operation == 'cut' else INTERSECT_TARGETS
            args[field] = dict(mode='keep', bodies=names)
    args['operation'] = operation
    if graph.latest_solid_id:
        args['base_id'] = graph.latest_solid_id
    if len(picks) == 1:
        args.update(picks[0])
    else:
        args['profiles'] = picks
    return Feature.create(name, 'extrude', args, feature.id)


def _feature_class(op):
    if op['kind'] == 'pattern':
        layout = op['value']['layout']['kind']
        require(layout in ('linear', 'circular'), 'unsupported pattern layout')
        return 'rectangular_pattern' if layout == 'linear' else 'circular_pattern'
    return {'datum': 'datum_plane', 'sketch': 'planar_sketch'}.get(op['kind'], op['kind'])


def _build(document, streams, *, on_timeline=None):
    require(document['ir_version'] == '11' and document['units']['length'] == 'millimeter'
            and document['units']['angle'] == 'radian', 'CADIR version or units')
    design, native = document['design'], document['native']['f3d']
    rows, records = _timeline_steps(design, native, streams)
    if on_timeline is not None:
        # Capture the validated native members before solving sketches or
        # inserting FluentCAD support planes. Rebuilding may still fail.
        on_timeline(display_steps((f.get('name'), _feature_class(op)) for f, _, op in rows))
    require(len(design['parameters']) <= 8192, 'too many parameters')
    require(not document['model']['occurrences'], 'component occurrences')
    for section in ('spatial_sketches', 'programs', 'spreadsheets', 'configurations', 'arrangements'):
        require(not design[section], section)
    dimension = _Parameters(design['parameters'])
    types = {i: t['type_guid'].upper() for t in native['design_types'] for i in t['entity_ids']}
    identities = _index(native.get('sketch_curve_identities', []))
    pending = _index(design['sketches'])
    entities, relations = defaultdict(list), defaultdict(list)
    for key, arena in (('sketch_entities', entities), ('sketch_constraints', relations)):
        require(len(design[key]) <= 10000, f'too many {key}')
        for item in _index(design[key]).values():
            require(item['sketch'] in pending, f'orphan {key}')
            arena[item['sketch']].append(item)
    curves = [e['native_ref'] for e in design['sketch_entities']
              if e['definition']['value']['kind'] != 'point']
    require(len(curves) == len(identities) and set(curves) == identities.keys(), 'undecoded sketch geometry')
    sketches, steps, planes, features = {}, {}, {}, []
    bodies = {}
    graph = FeatureGraph([], dimension.expressions)
    for source, record, operation in rows:
        kind, value = operation['kind'], operation['value']
        name = source['name']
        try:
            if kind == 'datum':
                step = _datum(graph, name, value, dimension)
                planes[record['work_plane_entity']] = step
            elif kind == 'sketch':
                spec = pending.pop(value)
                require(spec['owner'] == source['id'] and spec['solve']['status'] == 'current',
                        'sketch owner or solve state')
                source_plane = frame(spec['plane']['resolved'])
                support = None
                require(len(entities[value]) <= 2000 and len(relations[value]) <= 1000,
                        'oversized sketch')
                if records:
                    paths = [i for i in record['reference_members'] if types[i] == _PATH]
                    if paths:
                        path, = paths
                        identity = _Reader(records[path, False][1], 6).ref()
                        guid, data = records[identity, False]
                        require(guid == _IDENTITY and len(data) == 14, 'sketch support selection')
                        key = _Reader(data, 6).uint(8)
                        support = planes.get(key)
                        require(support or key in (42, 43, 44), 'unresolved sketch support')
                elif planes:
                    raise ValueError('No decoded sketch-to-work-plane link in the compressed Design stream.')
                if support:
                    plane = graph.results[support.id]
                else:
                    plane = source_plane
                    support = Feature.create(f'{name} · Plane', 'datum_plane', plane_args(plane))
                    features.append(support)
                sketch = Sketch(source_plane, plane, entities[value], relations[value], identities, types, dimension)
                step = Feature.create(name, 'planar_sketch', sketch.arguments(), support.id)
                sketches[record['entity_id']] = step, sketch
            elif kind == 'extrude':
                step = _extrude(graph, name, value, record, sketches, dimension, bodies)
            elif kind in ('loft', 'revolve', 'pattern'):
                from UI.model.fusion_read_pattern import read_pattern
                from UI.model.fusion_read_profiles import read_loft, read_revolve
                reader = {'loft': read_loft, 'revolve': read_revolve, 'pattern': read_pattern}[kind]
                step = reader(graph, name, value, record, sketches, dimension, steps)
            else:
                step = _fillet(graph, name, value, dimension)
            steps[source['id']] = step
            features.append(step)
            graph = FeatureGraph(features, dimension.expressions, previous=graph)
            require(step.id in graph.results, 'blocked feature')
            # Track actual body identities, never the order of the current BREP.
            if kind in ('extrude', 'revolve', 'loft') and value['output']['boolean']['kind'] == 'new_body':
                output = record.get('output_bodies', ())
                body = f'body:{step.id}'
                if len(output) == 1 and graph.body_names[step.id].count(body) == 1:
                    require(output[0] not in bodies, 'duplicate native body identity')
                    bodies[output[0]] = body
        except KeyError as exc:
            raise ValueError(f'F3D {name} ({kind}): missing or unsupported record {exc}.') from exc
        except (IndexError, TypeError, ValueError, RuntimeError) as exc:
            raise ValueError(f'F3D {name} ({kind}): {exc}') from exc
    require(not pending, 'unlinked sketches')
    return graph


def _verify(original, graph):
    actual = graph.latest_solid.solids()
    try:
        _check_bodies(original, actual, False)
        return
    except ValueError:
        pass
    # ASM and OCCT can trim the junction of two intersecting rolling-ball
    # fillets differently. Admit only a small, localized material difference
    # next to a selected edge on the final fillet, never a global tolerance.
    reason = 'rebuilt solid differs from the native body'
    last = graph.features[-1]
    require(len(original) == len(actual) == 1 and last.kind == 'fillet'
            and 'edges' in last.parameters, reason)
    a, b = original[0], actual[0]
    require(a.is_valid and b.is_valid and a.volume > 0 and b.volume > 0, reason)
    radius = last.parameters['radius']
    require(isinstance(radius, (int, float)) and radius > 0, reason)
    stock = graph.results[last.input_id]
    edges = [stock.edges()[resolve_reference(ref, stock, last.input_id, body_names=graph.body_names[last.input_id])]
             for ref in last.parameters['edges']]
    delta = 0.
    for left, right in ((a, b), (b, a)):
        for part in left.cut(right).solids():
            require(part.is_valid and part.volume > 0 and all(
                min(edge.distance_to(v) for edge in edges) <= 2*radius+1.e-6 for v in part.vertices()), reason)
            delta += part.volume
    require(0 < delta < min(a.volume, b.volume)*5.e-5 and
            abs(a.volume-b.volume) <= delta + a.volume*1.e-6, reason)


def read_graph(data: bytes, *, on_timeline=None) -> FeatureGraph:
    """Rebuild the complete supported design, or reject it without returning a partial graph."""
    try:
        streams = _archive(data)
        with TemporaryDirectory(prefix='fluentcad-import-') as temp:
            folder = Path(temp)
            with _convert(data, folder, 'cadir').open('rb') as stream:
                document = json.load(stream)
            graph = _build(document, streams, on_timeline=on_timeline)
            if document['geometry']['bodies']:
                require(graph.latest_solid is not None, 'missing solid history')
                # STEP is an independent check of the stored bodies, never an
                # input to graph construction or a fallback for unknown steps.
                original = cad.import_step(_convert(data, folder, 'step'))
                _verify(original.solids(), graph)
            else:
                require(graph.latest_solid is None, 'missing native body')
            return graph
    except (BadZipFile, OSError, EOFError, RuntimeError, zlib.error, struct.error, subprocess.TimeoutExpired,
            UnicodeError, KeyError, IndexError, AttributeError, TypeError, ArithmeticError, RecursionError) as exc:
        raise ValueError(f'Invalid or unsupported binary F3D: {exc}') from exc
