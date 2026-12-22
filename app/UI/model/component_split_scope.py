"""One exact plane Split Body whose two pieces remain in the active component."""
import math
from types import SimpleNamespace

import build123d as cad

from UI.model.component_extrude_scope import reviewed_owned_body_index, validate_component_extrude_target
from UI.model.component_datum_scope import read_datum_scope
from UI.model.split_body import splitting_plane
from UI.model.split_body_planes import partition_by_planes

COMPONENT_SPLIT_SCOPE = 'component_split_scope'
COMPONENT_SPLIT_ARCHIVE = 409


def _positive_id(feature_id):
    return f'body:{feature_id}:cell:p'


def validate_component_split(args):
    record = args.get(COMPONENT_SPLIT_SCOPE)
    try:
        validate_component_extrude_target(record)
    except ValueError as error:
        raise ValueError('Invalid reviewed component Split Body scope.') from error
    plane = args.get('plane')
    normal = args.get('reviewed_normal')
    if (set(args) != {COMPONENT_SPLIT_SCOPE, 'plane', 'target', 'offset', 'reviewed_normal'}
            or args['target'] != record['body'] or not isinstance(plane, dict)
            or plane.get('kind') != 'plane' or set(plane) not in (
                {'kind', 'feature_id'}, {'kind', 'origin', 'normal'})
            or type(args['offset']) not in (int, float, str)
            or not isinstance(normal, list) or len(normal) != 3
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in normal)
            or abs(math.hypot(*normal) - 1.) > 1.e-8):
        raise ValueError('Component Split Body requires an owned target and one reviewed plane.')
    if ('feature_id' in plane and (not isinstance(plane['feature_id'], str) or not plane['feature_id'])):
        raise ValueError('Choose an owned construction plane.')
    return record


def component_split_archive_used(manifest):
    from UI.model.snapshot import _feature_records

    found = False
    for args in _feature_records(manifest, 'split_body'):
        if COMPONENT_SPLIT_SCOPE in args:
            validate_component_split(args)
            found = True
    return found


def owned_component_split_plane(step, record):
    return (step is not None and step.kind == 'datum_plane'
            and read_datum_scope(step.parameters) == (record['component'], record['occurrence']))


def component_split_arguments(record, plane, offset, normal):
    args = {
        COMPONENT_SPLIT_SCOPE: record, 'target': record['body'], 'plane': plane,
        'offset': offset, 'reviewed_normal': list(normal),
    }
    validate_component_split(args)
    return args


def rebuild_component_split(feature, args, features, results, stock, names, number):
    record = validate_component_split(args)
    steps = {step.id: step for step in features}
    prefix = SimpleNamespace(features=features, results=results, feature_step=steps.get)
    index = reviewed_owned_body_index(prefix, record, names, stock, label='Split Body')
    tool = args['plane']
    if 'feature_id' in tool and not owned_component_split_plane(steps.get(tool['feature_id']), record):
        raise ValueError('Choose a construction plane owned by the active component.')
    plane = splitting_plane(tool, number(args['offset']), stock, feature.input_id, names, results)
    if plane.z_dir.dot(cad.Vector(args['reviewed_normal'])) <= 1.e-7:
        raise ValueError('The splitting plane reversed its reviewed side. Review the split again.')
    partition = partition_by_planes(stock, index, (plane,), minimum=1)
    if partition.signatures != ('n', 'p'):
        raise ValueError('Component Split Body must leave exactly one solid on either side.')
    old, new = tuple(stock.solids()), tuple(partition.shape.solids())
    untouched = tuple(range(index)) + tuple(range(index+1, len(old)))
    if any(not old[i].is_same(new[i if i < index else i+1]) for i in untouched):
        raise ValueError('Component Split Body did not preserve all unrelated bodies.')
    out_names = (*names[:index], record['body'], _positive_id(feature.id), *names[index+1:])
    if len(set(out_names)) != len(out_names):
        raise ValueError('A reviewed Split Body piece identity collided with another body.')
    return partition.shape, out_names, (record['body'],)


def install_component_split(graph, feature, record, *, additional_names=None):
    from UI.model.feature_graph import Feature

    names = [_positive_id(feature.id)] if additional_names is None else list(additional_names)
    assignment = Feature.create('Assign split body', 'component_assign', {
        'body_ids': names, 'destination': record['component'],
    }, feature.id)
    candidate = graph.inserting(len(graph.features), [feature, assignment])
    if assignment.id not in candidate.results:
        raise ValueError('The split body could not be assigned to the same component.')
    old_names = graph.body_names[graph.latest_solid_id]
    material = graph.body_material(old_names.index(record['body']))
    if material is not None:
        output = candidate.body_names[feature.id]
        candidate = candidate.edit_body_material([output.index(name) for name in names], material)
    return candidate
