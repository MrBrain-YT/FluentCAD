"""Compile an evaluated design into editable Fusion records and audit the result."""

from collections import Counter
from copy import deepcopy
import json
from math import isclose
from zipfile import ZipFile

import build123d as cad

from UI.model.f3d_cadir import build_document, synthesize
from UI.model.f3d_container import _entry
from UI.model.f3d_coordinates import local_coordinates
from UI.model.f3d_desktop import package_history
from UI.model.f3d_records import Design, wide
from UI.model.f3d_supports import prepare_supports, bind_supports
from UI.model.f3d_timeline import _SEGMENT, _timeline, _feature_name
from UI.model.fusion_f3d import _check_bodies, _convert


def _timeline_features(design):
    timeline, = [c['value'] for c in design['containers'] if c['value']['kind'] == 'timeline']
    by_id = {f['id']: f for f in design['features']}
    features = [by_id.pop(entry['value']) for entry in timeline['members']]
    if by_id or not features:
        raise ValueError('Incomplete F3D feature timeline.')
    return features


def _operation(feature):
    return feature['definition']['operation']


def _label_features(source, target, features, supports):
    """cadmpeg generates a family and serial number but leaves the user label empty."""
    meta, bulk = (_SEGMENT + part + 'Stream.dat' for part in ('Meta', 'Bulk'))
    with ZipFile(source) as archive:
        doc = Design(archive.read(meta), archive.read(bulk))
        order = bind_supports(doc, supports)
        actual = _timeline(doc.rows, doc.roots)
        expected = [{'sketch': 'planar_sketch', 'extrude': 'extrude'}[_operation(f)['kind']] for f in features]
        if [kind for kind, _ in order if kind != 'datum_plane'] != expected:
            raise ValueError('Unexpected native feature in the F3D timeline.')
        labels = iter(f['name'] for f in features)
        names = [name if name else next(labels) for _, name in order]
        for step, name in zip(actual, names, strict=True):
            obj, kind, _ = step
            if _feature_name(doc.rows, *step) == name:
                continue
            row = doc.get(obj)
            if kind != 'extrude' or row[-70:-66] != bytes(4):
                raise ValueError('Unexpected F3D feature name field.')
            doc.set(obj, row[:-70] + wide(name) + row[-66:])
        records = dict(zip((meta, bulk), doc.serialize(), strict=True))
        with ZipFile(target, 'x') as out:
            for info in archive.infolist():
                key = info.filename
                out.writestr(_entry(key, directory=info.is_dir()),
                             records[key] if key in records else archive.read(info))
    return [kind for kind, _ in order], names


def _sketch_contents(design, sketch):
    counts = Counter()
    for entity in design['sketch_entities']:
        if entity['sketch'] == sketch:
            kind = entity['definition']['value']['kind']
            if kind != 'point':
                counts[kind, bool(entity.get('construction'))] += 1
    relations = Counter(c['relation']['kind'] for c in design['sketch_constraints'] if c['sketch'] == sketch)
    return counts, relations


def _parameters(design):
    return {p['id']: (p['name'], p['value']['value']) for p in design['parameters']}


def _dependencies(design, parameters):
    """Resolve document-local parameter IDs, including generated depth aliases."""
    links = {}
    for parameter in design['parameters']:
        definition = parameter['definition']
        if definition['kind'] != 'expression' or definition['value']['kind'] != 'neutral':
            continue
        expr = definition['value']['value']
        links[parameter['name']] = tuple(parameters[ref['target']['value']][0] for ref in expr['refs'])
    return links


def _depth(operation, parameters):
    amount = operation['span']['end']['value']
    value = amount['value'] if amount['kind'] == 'literal' else parameters[amount['value']][1]
    if amount['kind'] == 'negated':
        value = -value
    if operation['direction'].get('reversed', {}).get('value', False):
        value = -value
    return value


def _verify_design(source, result):
    original, restored = _parameters(source), _parameters(result)
    by_name = dict(restored.values())
    links = _dependencies(result, restored)
    for name, dependencies in _dependencies(source, original).items():
        if dependencies and links.get(name) != dependencies:
            raise ValueError(f'F3D changed the expression dependencies of {name}.')
    for name, value in original.values():
        if name not in by_name or not isclose(value, by_name[name], abs_tol=1e-8):
            raise ValueError(f'F3D changed the parameter {name}.')
    features = [f for f in _timeline_features(result) if _operation(f)['kind'] != 'datum']
    for before, after in zip(_timeline_features(source), features, strict=True):
        a, b = _operation(before), _operation(after)
        if a['kind'] != b['kind']:
            raise ValueError(f'F3D lost the editable operation {before["name"]}.')
        if a['kind'] == 'sketch':
            if _sketch_contents(source, a['value']) != _sketch_contents(result, b['value']):
                raise ValueError(f'F3D changed the curves or constraints of {before["name"]}.')
        elif a['kind'] == 'extrude':
            source_depth = a['value']['span']['end']['value']
            if source_depth['kind'] != 'literal':
                driver = original[source_depth['value']][0]
                result_depth = b['value']['span']['end']['value']
                bound = restored.get(result_depth['value'], (None,))[0]
                # When a parameter is used more than once, Fusion creates a
                # separate distance parameter referencing the original one.
                if bound != driver and links.get(bound) != (driver,):
                    raise ValueError(f'F3D detached {before["name"]} from {driver}.')
            if (a['value']['output']['boolean']['kind'] != b['value']['output']['boolean']['kind']
                    or not isclose(_depth(a['value'], original), _depth(b['value'], restored), abs_tol=1e-8)):
                raise ValueError(f'F3D changed the extent of {before["name"]}.')


def compile_history(graph, plan, names, solids, target, russian):
    """Convert without using a reference model and reject any lossy translation."""
    folder = target.parent
    graph, local, elevations, shifts = local_coordinates(graph, plan, names)
    document = build_document(graph, local, names, folder, russian=russian)
    source = deepcopy(document['design'])
    supports = prepare_supports(document['design'], plan['steps'], names, elevations)
    raw = synthesize(folder, document)
    package_history(raw, folder / 'desktop.f3d', shifts=shifts)
    result = _label_features(folder / 'desktop.f3d', target, _timeline_features(source), supports)
    _convert(folder, target.name, 'readback.cadir', russian)
    decoded = json.loads((folder / 'readback.cadir').read_text(encoding='utf-8'))
    _verify_design(source, decoded['design'])
    _convert(folder, target.name, 'readback.step', russian)
    _check_bodies(solids, cad.import_step(folder / 'readback.step').solids(), russian)
    return result
