"""Reviewed exact multi-plane split with component-local tools and stable cells."""
from types import SimpleNamespace

from UI.model.component_extrude_scope import reviewed_owned_body_index, validate_component_extrude_target
from UI.model.component_split_scope import install_component_split, owned_component_split_plane
from UI.model.split_body_planes import MULTI_PLANE_SPLIT, rebuild_plane_partition

COMPONENT_SPLIT_PLANES = 'component_split_planes_scope'
COMPONENT_SPLIT_PLANES_ARCHIVE = 410


def validate_component_split_planes(args):
    record = args.get(COMPONENT_SPLIT_PLANES)
    try:
        validate_component_extrude_target(record)
    except ValueError as error:
        raise ValueError('Invalid reviewed component multi-plane split scope.') from error
    recipe = args.get(MULTI_PLANE_SPLIT)
    tools = recipe.get('tools') if isinstance(recipe, dict) else None
    if (set(args) != {COMPONENT_SPLIT_PLANES, 'target', MULTI_PLANE_SPLIT}
            or args['target'] != record['body'] or not isinstance(tools, list)
            or any(not isinstance(tool, dict) or not isinstance(tool.get('plane'), dict)
                   or tool['plane'].get('kind') != 'plane' for tool in tools)):
        raise ValueError('Component multi-plane split requires owned construction or origin planes.')
    return record


def component_split_planes_archive_used(manifest):
    from UI.model.snapshot import _feature_records

    found = False
    for args in _feature_records(manifest, 'split_body'):
        if COMPONENT_SPLIT_PLANES in args:
            validate_component_split_planes(args)
            found = True
    return found


def component_split_planes_args(record, target, recipe):
    args = {COMPONENT_SPLIT_PLANES: record, 'target': target, MULTI_PLANE_SPLIT: recipe}
    validate_component_split_planes(args)
    return args


def stable_component_split_planes_edit(old, new):
    """Existing cell IDs must not silently change which tool/region they name."""
    old_scope, new_scope = validate_component_split_planes(old), validate_component_split_planes(new)
    before, after = old[MULTI_PLANE_SPLIT], new[MULTI_PLANE_SPLIT]
    if (old_scope != new_scope or before['cells'] != after['cells']
            or [row['plane'] for row in before['tools']] != [row['plane'] for row in after['tools']]):
        raise ValueError('A reviewed component partition can only change offsets without changing its cells.')
    return {**new, MULTI_PLANE_SPLIT: {**after, 'normals': before['normals']}}


def rebuild_component_split_planes(feature, args, features, results, stock, names, number):
    record = validate_component_split_planes(args)
    steps = {step.id: step for step in features}
    prefix = SimpleNamespace(features=features, results=results, feature_step=steps.get)
    target = reviewed_owned_body_index(prefix, record, names, stock, label='Split Body by Planes')
    recipe = args[MULTI_PLANE_SPLIT]
    for tool in recipe['tools']:
        identity = tool['plane'].get('feature_id')
        if identity is not None and not owned_component_split_plane(steps.get(identity), record):
            raise ValueError('Every construction plane must belong to the same component.')
    partition = rebuild_plane_partition(stock, feature.input_id, names, {'target': record['body'], MULTI_PLANE_SPLIT: recipe},
                                        results, number)
    output_names = list(partition.body_names(names, feature.id))
    output_names[target] = record['body']
    old, new = tuple(stock.solids()), tuple(partition.shape.solids())
    added = len(partition.signatures) - 1
    if (len(output_names) != len(set(output_names)) or partition.target_index != target
            or any(not body.is_same(new[i if i < target else i+added]) for i, body in enumerate(old) if i != target)):
        raise ValueError('Component multi-plane split did not preserve the reviewed body list.')
    return partition.shape, tuple(output_names), (record['body'],)


def install_component_split_planes(graph, feature, record):
    names = [f'body:{feature.id}:cell:{side}' for side in feature.parameters[MULTI_PLANE_SPLIT]['cells'][1:]]
    return install_component_split(graph, feature, record, additional_names=names)
