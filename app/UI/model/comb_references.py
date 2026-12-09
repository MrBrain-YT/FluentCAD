"""Conservative persisted edge keys for a document-only curvature comb."""
from copy import deepcopy
from math import isfinite

from UI.model.geometry_references import make_reference, resolve_reference

_NAMESPACE = 'fluentcad-curvature-comb'
_TEXT_MAX = 4096


def _text(value):
    return isinstance(value, str) and 0 < len(value) <= _TEXT_MAX and value.isprintable()


def _vector(value):
    return (isinstance(value, list) and len(value) == 3 and
            all(type(item) in (float, int) and abs(item) <= 1.e15 for item in value))


def _edge_descriptor(value, *, local=False):
    if (not isinstance(value, dict) or value.get('kind') != 'edge'
            or value.get('feature_id') != _NAMESPACE):
        raise ValueError('Invalid saved curvature edge reference.')
    if value.get('version') == 3 and not local:
        keys = {'version', 'kind', 'feature_id', 'body_id', 'local', 'track_survivors', 'body_frame'}
        if (set(value) != keys or not _text(value['body_id'])
                or value['track_survivors'] is not False or value['body_frame'] is not True):
            raise ValueError('Invalid saved body-local edge reference.')
        _edge_descriptor(value['local'], local=True)
        return
    keys = {'version', 'kind', 'feature_id', 'topology', 'geometry', 'center', 'vertices'}
    if value.get('version') != 2 or set(value) != keys or not _text(value['geometry']):
        raise ValueError('Invalid saved curvature geometry descriptor.')
    topology = value['topology']
    if (not isinstance(topology, dict) or set(topology) != {'solids', 'faces', 'edges'}
            or not all(type(count) is int and 0 <= count <= 10000000 for count in topology.values())
            or not _vector(value['center']) or not isinstance(value['vertices'], list)
            or len(value['vertices']) > 8 or not all(map(_vector, value['vertices']))):
        raise ValueError('Invalid saved curvature geometry descriptor.')


def _legacy_signature(part, edge_id):
    edge = part.edges()[edge_id]
    return {'length': float(edge.length), 'samples': [list(edge.position_at(t)) for t in (0., .25, .5, .75, 1.)]}


def validate_comb_reference(data):
    if not isinstance(data, dict) or set(data) != {'edge', 'legacy'}:
        raise ValueError('Invalid saved curvature edge.')
    _edge_descriptor(data['edge'])
    legacy = data['legacy']
    if data['edge']['version'] == 3:
        if legacy is not None:
            raise ValueError('Unexpected legacy edge reference.')
    elif (not isinstance(legacy, dict) or set(legacy) != {'length', 'samples'}
          or type(legacy['length']) not in (int, float) or not isfinite(legacy['length']) or legacy['length'] <= 0
          or not isinstance(legacy['samples'], list) or len(legacy['samples']) != 5
          or not all(map(_vector, legacy['samples']))):
        raise ValueError('Invalid legacy edge signature.')
    return deepcopy(data)


def make_comb_reference(part, edge_id, lineage):
    ref = make_reference(_NAMESPACE, part, 'edge', edge_id, body_names=lineage, body_frame=True)
    descriptor = ref['local'] if ref['version'] == 3 else ref
    descriptor.pop('witnesses', None)
    descriptor['vertices'] = [list(map(float, vertex)) for vertex in descriptor['vertices']]
    if ref['version'] == 3:
        ref['track_survivors'] = False
    legacy = _legacy_signature(part, edge_id) if ref['version'] == 2 else None
    data = validate_comb_reference({'edge': ref, 'legacy': legacy})
    if resolve_comb_reference(data, part, lineage) != edge_id:
        raise ValueError('Unable to reference that edge.')
    return data


def resolve_comb_reference(data, part, lineage):
    ref, legacy = data['edge'], data['legacy']
    index = resolve_reference(ref, part, _NAMESPACE, tolerance=.00005, body_names=lineage)
    if legacy is not None:
        actual = _legacy_signature(part, index)
        dist = lambda x, y: max(abs(a - b) for a, b in zip(x, y))
        length = max(1., actual['length'], legacy['length'])
        old, points = legacy['samples'], actual['samples']
        if (abs(actual['length'] - legacy['length']) > 1.e-7 * length
                or min(max(dist(a, b) for a, b in zip(old, points)),
                       max(dist(a, b) for a, b in zip(old, points[::-1]))) > 1.e-7 * length):
            raise ValueError('The selected legacy edge changed. Reselect that edge.')
    return index
