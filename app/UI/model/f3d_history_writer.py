"""Direct desktop F3D authoring for supported local feature histories.

The layout resources contain record types, links and empty numeric fields.
No installed modeller or external script participates in the export.
"""

from base64 import b64decode
from bisect import bisect_left
import json
from math import hypot, isfinite
from pathlib import Path
import re
from struct import pack, pack_into, unpack_from
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile
from zlib import decompress

import build123d as cad

from UI.model.f3d_container import _ASSET, _DESIGN, _entry, _material
from UI.model.fusion_f3d import _check_bodies
from UI.model.fusion_history import history_plan


def _relocate(meta, changes):
    """Update primary and secondary row addresses after variable-size edits."""
    data = bytearray(meta)
    cursor = meta.index(pack('<II', 1234, 8)) + 16

    def count():
        nonlocal cursor
        size, = unpack_from('<I', meta, cursor)
        cursor += 4
        return size

    def skip(width=1):
        nonlocal cursor
        n = count()
        cursor += n * width

    skip()
    skip()
    cursor += 8
    for _ in range(count()):
        skip()
        skip()
        cursor += 4
        skip()
        skip(8)
    skip(8)
    offsets = sorted(changes)
    shifts = [0]
    for key in offsets:
        shifts.append(shifts[-1] + changes[key])
    for _ in range(2):
        for _ in range(count()):
            row, address = unpack_from('<QQ', meta, cursor)
            pack_into('<Q', data, cursor + 8, address + shifts[bisect_left(offsets, address)])
            cursor += 16
    return bytes(data)


def _fill(layout, values):
    data = bytearray(b64decode(layout['layout'], validate=True))
    for key, positions in layout.get('fields', {}).items():
        numbers = values[key]
        for offset in positions:
            pack_into('<' + 'd'*len(numbers), data, offset, *numbers)
    changes = {}
    for pos, (size, key) in sorted(layout.get('text', {}).items(), key=lambda p: -int(p[0])):
        pos = int(pos)
        raw = values[key].encode('utf-16le')
        data[pos:pos+size] = pack('<I', len(raw)//2) + raw
        changes[pos] = len(raw) + 4 - size
    return bytes(data), changes


def _resource(layout):
    root = Path(sys._MEIPASS) if hasattr(sys, '_MEIPASS') else Path(__file__).resolve().parents[3]
    return root / 'integrations/fusion_archive' / (layout + '.layout')


def _write(layout, values, target, parts=None, relations=()):
    if parts is None:
        parts = json.loads(decompress(_resource(layout).read_bytes()))
    filled = {}
    for path, part in parts.items():
        filled[path], edits = _fill(part, values)
        if path == _DESIGN + 'BulkStream.dat':
            changes = edits
    meta, bulk = _DESIGN + 'MetaStream.dat', _DESIGN + 'BulkStream.dat'
    filled[meta] = _relocate(filled[meta], changes)
    if relations:
        from UI.model.f3d_relations import add_relations
        filled[meta], filled[bulk] = add_relations(filled[meta], filled[bulk], relations)
    filled[bulk], material, package = _material(filled[bulk], sketch_only=layout == 'Sketch')
    ids = set()
    for path in ('Manifest.dat', _ASSET + 'Manifest.dat'):
        ids.update(re.findall(rb'(?:[\da-f-]\0){36}', filled[path]))
    if len(ids) != 5:
        raise ValueError('Invalid Fusion document layout.')
    for previous in ids:
        new = str(uuid4()).encode('utf-16le')
        for path, blob in filled.items():
            filled[path] = blob.replace(previous, new)
    folders = (_ASSET, *(_ASSET + name + '/' for name in (
        'ProteinAssets.BlobParts', 'Images.BlobParts', 'Breps.BlobParts', 'DesignConfigurationTable.BlobParts',
        'OGS.BlobFolder', 'FusionDesignSegmentType1', 'FusionACTSegmentType1', 'Previews')))
    with ZipFile(target, 'x') as out:
        for folder in folders:
            out.writestr(_entry(folder, directory=True), b'')
        out.writestr(_entry(material), package.read_bytes())
        for path, data in filled.items():
            out.writestr(_entry(path), data)


def _mm(cm):
    return (format(cm * 10, '.12f').rstrip('0').rstrip('.') or '0') + ' mm'


def _outline(shape):
    """Recover the oriented boundary, independent of editor drawing order."""
    face = shape.profiles[0] if hasattr(shape, 'profiles') else shape
    edges = face.outer_wire().order_edges()
    if (len(edges) != 4 or any(e.geom_type != cad.GeomType.LINE for e in edges)
            or len(face.wires()) != 1):
        raise ValueError('Expected a quadrilateral sketch.')
    return [(e.position_at(0).X / 10, e.position_at(0).Y / 10) for e in edges]


def _prism(points, offset, travel, body):
    """Emit the sketch, the extrusion history and the current B-rep in cm."""
    values = {}
    sign = -1 if travel < 0 else 1
    turns = []
    for i, current in enumerate(points):
        b, c = points[(i+1) % 4], points[(i+2) % 4]
        turns.append((b[0]-current[0])*(c[1]-b[1]) - (c[0]-b[0])*(b[1]-current[1]))
    if all(turn * sign < 0 for turn in turns):
        points = list(reversed(points))
    elif not all(turn * sign > 0 for turn in turns):
        raise ValueError('Expected four distinct corners in a convex loop.')
    for i, (x, y) in enumerate(points):
        a, b = points[(i+1) % 4]
        dx, dy = a - x, b - y
        length = hypot(dx, dy)
        values[f'delta{i}'] = (dx, dy, 0)
        values[f'dir{i}'] = (dx/length, dy/length, 0)
        values[f'normal{i}'] = (sign*dy/length, -sign*dx/length, 0)
        values[f'length{i}'] = (length,)
    avg = tuple(sum(axis) / 4 for axis in zip(*points))
    for i, (x, y) in enumerate([*points, avg]):
        for layer, z in enumerate((0, offset, offset + travel)):
            values[f'v{i}_{layer}'] = (x, y, z)
    values.update(offset=(offset,), distance=(travel,), lengthvertical=(abs(travel),),
                  dirvertical=(0, 0, sign), h_mm=_mm(abs(travel)), z_mm=_mm(offset))
    if body is not None:
        values.update(_properties(body))
    return values


def _properties(body):
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(body.wrapped, props)
    box = body.bounding_box()
    tensor = props.MatrixOfInertia()
    x, y, z = body.center()
    mass = body.volume
    about = (y*y+z*z, x*x+z*z, x*x+y*y, -x*y, -x*z, -y*z)
    indices = ((1, 1), (2, 2), (3, 3), (1, 2), (1, 3), (2, 3))
    inertia = tuple((tensor.Value(*ij) + mass*r)/1e5 for ij, r in zip(indices, about))
    return dict(surface=(body.area/100,), center=(x/10, y/10, z/10), volume=(mass/1000,),
                bounds=tuple(v/10 for v in (*box.max, *box.min)), inertia=inertia)


def _names(steps):
    result = []
    used = set()
    for step in steps:
        label = step['name']
        if not label or any(ord(char) < 32 for char in label):
            raise ValueError('Invalid Fusion operation name.')
        name = label
        number = 0
        while name.casefold() in used:
            number += 1
            name = f'{label} ({number})'
        used.add(name.casefold())
        result.append(name)
    return result


def _side_cut(steps, names, body, graph, russian):
    from UI.model.f3d_side_cut import operands, check_domain, sketch_relations

    schema = _resource('local/SideCut')
    if not schema.is_file():
        raise ValueError('Для этой формы нужна локальная схема пересечений F3D.' if russian else
                         'This shape needs a local F3D intersection layout.')
    parts = json.loads(decompress(schema.read_bytes()))
    try:
        values = operands(steps)
        check_domain(values, parts['fixed'])
        relations = sketch_relations(graph)
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        raise ValueError('Эта геометрия выходит за пределы локальной схемы F3D.' if russian else
                         'Geometry is outside the supported F3D layout.') from exc
    for key, vector in list(values.items()):
        if len(vector) != 3:
            continue
        x, y, z = vector
        for label, point in [(key, vector), (key+'_top', (x, y, values['height'][0])),
                             (key+'_world', (x, values['outer0'][1], -y))]:
            for i, value in enumerate(point):
                values[f'{label}.{i}'] = (value,)
    values.update({f'name{i}': name for i, name in enumerate(names)})
    for key in ('height', 'cut', 'fillet', 'rim', 'arc_radius', 'circle_radius'):
        value, = values[key]
        values[key + '_mm'] = _mm(value) if value >= 0 else f'-( {_mm(-value)} )'
    values.update(_properties(body))
    return 'SideCut', values, parts['parts'], relations


def _assemble(plan, graph, body, russian):
    from UI.model.f3d_side_cut import KINDS

    steps = plan['steps']
    kinds = [s['kind'] for s in steps]
    names = _names(steps)
    if kinds == KINDS:
        if plan['parameters']:
            raise ValueError('Named parameters require a different Fusion layout.')
        return _side_cut(steps, names, body, graph, russian)
    unsupported = ValueError('Такая последовательность операций пока не поддерживается в автономном F3D.' if russian
                             else 'This sequence is not supported by the offline F3D writer yet.')
    if kinds not in (['datum_plane', 'planar_sketch'], ['datum_plane', 'planar_sketch', 'extrude']):
        raise unsupported
    plane, profile = steps[:2]
    frame = plane['frame']
    if (frame.get('axis') != 2 or frame['normal'][2] < 0 or len(profile['curves']) != 4
            or any(c['type'] != 'line' for c in profile['curves'])):
        raise unsupported
    shape = graph.results[profile['id']]
    if hasattr(shape, 'profiles') and len(shape.profiles) != 1:
        raise unsupported
    offset = frame['origin'][2] / 10
    travel = 0.
    if len(steps) == 3:
        pad = steps[2]
        travel = pad['distance'][0] / 10
        if (body is None or pad['op'] != 'new_body' or abs(travel) < 1e-8 or
                (plan['parameters'] and (set(plan['parameters']) != {'depth'} or
                 pad['distance'][1] not in ('depth', '-(depth)') or plan['parameters']['depth'] <= 0))):
            raise unsupported
    elif abs(offset) > 1e-10 or body is not None or plan['parameters']:
        raise unsupported
    values = _prism(_outline(shape), offset, travel, body)
    values.update(support_name=names[0], sketch_name=names[1], pad_name=names[-1])
    return ('Sketch' if body is None else 'Reverse' if travel < 0 else 'Rotated'), values, None, ()


def export_history_f3d(part, file_path, *, graph, russian=False, verify_source=None):
    """Write one native archive and verify its links before atomic publication."""
    from UI.model.f3d_timeline import verify_timeline

    target = Path(file_path).absolute()
    if target.suffix.lower() != '.f3d' or target.is_symlink() or (target.exists() and not target.is_file()):
        raise ValueError('Выберите файл .f3d.' if russian else 'Choose an .f3d file.')
    plan = history_plan(graph)
    source = graph.latest_solid
    solids = tuple(source.solids()) if source is not None else ()
    if len(solids) > 1:
        raise ValueError('История F3D поддерживает одно тело.' if russian else
                         'F3D history supports a single body.')
    if part is not source:
        _check_bodies(solids, tuple(part.solids()) if part is not None else (), russian)
    layout, values, parts, relations = _assemble(plan, graph, solids[0] if solids else None, russian)
    if any(not isfinite(x) for v in values.values() if not isinstance(v, str) for x in v):
        raise ValueError('Invalid Fusion geometry.')
    with TemporaryDirectory(prefix='.fluentcad-history-', dir=target.parent) as temp:
        staged = Path(temp) / 'design.f3d'
        _write(layout, values, staged, parts, relations)
        names = verify_timeline(staged, [s['kind'] for s in plan['steps']])
        if names != _names(plan['steps']):
            raise ValueError('F3D feature names changed during export.')
        if layout == 'SideCut':
            from UI.model.f3d_side_cut import verify_side_cut
            verify_side_cut(staged, solids[0], values, relations, russian)
        if verify_source is not None:
            verify_source()
        return staged.replace(target)
