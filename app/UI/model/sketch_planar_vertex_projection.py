"""Conservative native vertex identity for an earlier single-solid feature."""
import math

from UI.model.geometry_references import make_reference, resolve_reference


PLANAR_VERTEX_CLOSEST = 'closest_planar_solid_vertex'
PLANAR_VERTEX_CLOSEST_ARCHIVE = 698


def valid_projection_vertex(reference, source_id):
    if (not isinstance(reference, dict) or set(reference) != {
            'version', 'feature_id', 'kind', 'body_id', 'body_frame', 'track_survivors', 'local'}
            or reference.get('version') != 3 or reference.get('kind') != 'vertex'
            or reference.get('feature_id') != source_id or not isinstance(source_id, str) or not source_id
            or reference.get('body_frame') is not True or reference.get('track_survivors') is not False
            or not isinstance(reference.get('body_id'), str) or not reference['body_id']):
        return False
    local = reference['local']
    if (not isinstance(local, dict) or set(local) != {'version', 'feature_id', 'kind', 'topology', 'center', 'geometry'}
            or local.get('version') != 2 or local.get('kind') != 'vertex' or local.get('feature_id') != source_id
            or not isinstance(local.get('geometry'), str)):
        return False
    topology, center = local['topology'], local['center']
    return (isinstance(topology, dict) and set(topology) == {'solids', 'faces', 'edges'}
            and all(type(value) is int and value > 0 for value in topology.values()) and topology['solids'] == 1
            and isinstance(center, list) and len(center) == 3
            and all(type(value) in (float, int) and -1.e6 <= value <= 1.e6 for value in center))


def _one_vertex_body(shape, names):
    return (isinstance(names, (list, tuple)) and len(names) == 1 and isinstance(names[0], str) and bool(names[0])
            and callable(getattr(shape, 'solids', None)) and len(shape.solids()) == 1)


def resolve_projection_vertex_index(reference, source_id, shape, names):
    if not valid_projection_vertex(reference, source_id) or not _one_vertex_body(shape, names):
        raise ValueError('Select a stable native vertex on one solid body.')
    return resolve_reference(reference, shape, source_id, tolerance=1.e-6, body_names=names)


def resolve_projection_vertex(reference, source_id, shape, names):
    index = resolve_projection_vertex_index(reference, source_id, shape, names)
    position = list(shape.vertices())[index].center()
    if not all(math.isfinite(value) for value in position):
        raise ValueError('The selected solid vertex does not have a finite position.')
    return position


def pin_projection_vertex(source_id, shape, names, index):
    if not _one_vertex_body(shape, names):
        raise ValueError('Select a stable native vertex on one solid body.')
    reference = make_reference(source_id, shape, 'vertex', index, names, body_frame=True)
    reference['track_survivors'] = False
    position = resolve_projection_vertex(reference, source_id, shape, names)
    if (position - list(shape.vertices())[index].center()).length > 1.e-8:
        raise ValueError('The selected solid vertex cannot be identified uniquely.')
    return reference
