"""Atomic shared-tool and mixed-group Combine within one editable occurrence."""
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common

from UI.model.combine_body_batch import (
    COMBINE_BODY_BATCH, MAX_TARGETS, MAX_TOOLS, _ABS_VOLUME, _boolean, rebuild_combine_batch,
)
from UI.model.combine_body_groups import (
    COMBINE_BODY_GROUPS, MAX_GROUPS, MAX_GROUP_TOOL_USES, resolve_combine_groups, review_combine_groups,
)
from UI.model.component_combine_scope import _prefix, combine_owner_members
from UI.model.component_graph import valid_component_identity

COMPONENT_COMBINE_MULTI = 'component_combine_multi_scope'
COMPONENT_COMBINE_MULTI_ARCHIVE = 408


def _is_name(value):
    return isinstance(value, str) and 1 <= len(value) <= 4096 and value.isprintable()


def _tool_list(values):
    return (isinstance(values, list) and 1 <= len(values) <= MAX_TOOLS
            and all(_is_name(ref) for ref in values) and len(set(values)) == len(values))


def _validate_recipe(recipe, draft=False):
    if COMBINE_BODY_GROUPS in recipe:
        rows = recipe[COMBINE_BODY_GROUPS]
        if (set(recipe) != {COMBINE_BODY_GROUPS} or not isinstance(rows, list)
                or not (1 if draft else 2) <= len(rows) <= MAX_GROUPS):
            raise ValueError('Component Combine needs two or more reviewed groups.')
        targets, tools = [], []
        for row in rows:
            if (not isinstance(row, dict) or set(row) != {'target', 'tools', 'operation', 'keep_tools'}
                    or not _is_name(row['target']) or not _tool_list(row['tools'])
                    or row['operation'] not in ('join', 'cut', 'intersect') or type(row['keep_tools']) is not bool):
                raise ValueError('Invalid reviewed component Combine group.')
            targets.append(row['target'])
            tools.extend(row['tools'])
        if len(set(targets)) != len(targets) or set(targets).intersection(tools) or len(tools) > MAX_GROUP_TOOL_USES:
            raise ValueError('The reviewed groups must have distinct targets and separate tool bodies.')
    else:
        targets, tools = recipe.get(COMBINE_BODY_BATCH), recipe.get('tools')
        if (set(recipe) != {COMBINE_BODY_BATCH, 'tools', 'operation', 'keep_tools'}
                or not isinstance(targets, list) or not 2 <= len(targets) <= MAX_TARGETS
                or not all(_is_name(ref) for ref in targets) or len(set(targets)) != len(targets)
                or not _tool_list(tools) or set(targets).intersection(tools)
                or recipe['operation'] not in ('cut', 'intersect') or type(recipe['keep_tools']) is not bool):
            raise ValueError('Component Combine batch needs separate owned targets and shared tools.')
    return set(targets).union(tools)


def read_component_combine_multi(arguments, *, draft=False):
    scope = arguments.get(COMPONENT_COMBINE_MULTI)
    if (not isinstance(scope, dict) or set(scope) != {'component', 'occurrence'}
            or not _is_name(scope['component']) or not valid_component_identity(scope['occurrence'])):
        raise ValueError('Invalid reviewed component Combine batch scope.')
    recipe = {key: value for key, value in arguments.items() if key != COMPONENT_COMBINE_MULTI}
    return scope, recipe, _validate_recipe(recipe, draft)


def component_combine_multi_archive_used(manifest):
    from UI.model.snapshot import _feature_records

    found = False
    for args in _feature_records(manifest, 'combine'):
        if COMPONENT_COMBINE_MULTI in args:
            read_component_combine_multi(args)
            found = True
    return found


def pack_component_combine_multi(owner, occurrence, recipe, *, draft=False):
    arguments = {**recipe, COMPONENT_COMBINE_MULTI: {'component': owner, 'occurrence': occurrence}}
    read_component_combine_multi(arguments, draft=draft)
    return arguments


def _check_join_neighbors(source, names, records, *, draft):
    jobs, bodies = resolve_combine_groups(source, names, records, draft=draft)
    for job in jobs:
        if job.operation != 'join':
            continue
        selected = {job.target, *job.tools}
        for index, neighbor in enumerate(bodies):
            if index in selected:
                continue
            for tool in job.tools:
                shared = sum(piece.volume for piece in _boolean(BRepAlgoAPI_Common, bodies[tool], neighbor))
                if shared > _ABS_VOLUME:
                    raise ValueError('A grouped component Join tool overlaps another unreviewed body.')


def review_component_combine_multi(prefix, source, names, args, *, draft=False):
    scope, recipe, referenced = read_component_combine_multi(args, draft=draft)
    owner, members = combine_owner_members(prefix, scope['occurrence'], names, source)
    if owner != scope['component'] or not referenced <= {name for _, name in members}:
        raise ValueError('Every reviewed Combine body must still belong to the same component.')
    if COMBINE_BODY_GROUPS in recipe:
        records = recipe[COMBINE_BODY_GROUPS]
        _check_join_neighbors(source, names, records, draft=draft)
        result = review_combine_groups(source, names, records, draft=draft)
    else:
        result = rebuild_combine_batch(source, recipe, names)
    changed = set(result.touched)
    old = dict(zip(names, source.solids(), strict=True))
    native = tuple(result.shape.solids())
    unchanged = set(names) - changed
    if (not changed <= referenced or not unchanged <= set(result.body_names)
            or any(not old[name].is_same(body) for name, body in zip(result.body_names, native, strict=True)
                   if name in unchanged)):
        raise ValueError('Component Combine batch did not preserve each unrelated native body.')
    return result


def rebuild_component_combine_multi(features, results, source, names, args):
    return review_component_combine_multi(_prefix(features, results), source, names, args)
