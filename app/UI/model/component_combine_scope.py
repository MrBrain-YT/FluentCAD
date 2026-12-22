"""Reviewed native Combine between bodies of one editable occurrence."""
from dataclasses import dataclass
from types import SimpleNamespace

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common

from UI.model.combine_body_batch import MAX_TOOLS, _boolean, _tool_union
from UI.model.component_extrude_scope import (
    _members, component_extrude_boolean, validate_component_extrude_target,
)

COMPONENT_COMBINE_SCOPE = 'component_combine_scope'
COMPONENT_COMBINE_ARCHIVE = 407


@dataclass(frozen=True, slots=True)
class ScopedCombine:
    shape: cad.Part
    body_names: tuple[str, ...]
    touched: tuple[str, ...]


def validate_component_combine(args):
    record = args.get(COMPONENT_COMBINE_SCOPE)
    try:
        validate_component_extrude_target(record)
    except ValueError as error:
        raise ValueError('Invalid reviewed component Combine scope.') from error
    tools = args.get('tools')
    if (set(args) != {COMPONENT_COMBINE_SCOPE, 'target', 'tools', 'operation', 'keep_tools'}
            or args['target'] != record['body']
            or not isinstance(tools, list) or not 1 <= len(tools) <= MAX_TOOLS
            or any(not isinstance(tool, str) or not tool or len(tool) > 4096 for tool in tools)
            or len(set(tools)) != len(tools) or record['body'] in tools
            or args['operation'] not in ('join', 'cut', 'intersect')
            or type(args['keep_tools']) is not bool):
        raise ValueError('Component Combine needs distinct owned target and tool body identities.')
    return record


def component_combine_archive_used(manifest):
    from UI.model.snapshot import _feature_records

    found = False
    for args in _feature_records(manifest, 'combine'):
        if COMPONENT_COMBINE_SCOPE in args:
            validate_component_combine(args)
            found = True
    return found


def combine_owner_members(graph, occurrence, names, source):
    try:
        return _members(graph, occurrence, names, source)
    except ValueError as error:
        raise ValueError('Component Combine needs an editable occurrence with uniquely identified bodies.') from error


def combine_prefix(graph, feature_id):
    index = next(i for i, step in enumerate(graph.features) if step.id == feature_id)
    features = graph.features[:index]
    keys = {step.id for step in features}
    results = {key: value for key, value in graph.results.items() if key in keys}
    return _prefix(features, results)


def _prefix(features, results):
    steps = {step.id: step for step in features}
    return SimpleNamespace(features=features, results=results, feature_step=steps.get)


def pack_component_combine(owner, occurrence, target, tools, operation, keep_tools):
    args = {
        COMPONENT_COMBINE_SCOPE: {'component': owner, 'occurrence': occurrence, 'body': target},
        'target': target, 'tools': list(tools), 'operation': operation, 'keep_tools': keep_tools,
    }
    validate_component_combine(args)
    return args


def rebuild_component_combine(features, results, source, names, args):
    record = validate_component_combine(args)
    owner, members = combine_owner_members(_prefix(features, results), record['occurrence'], names, source)
    if owner != record['component']:
        raise ValueError('The reviewed component Combine owner changed.')
    owned = {name: index for index, name in members}
    selected = [record['body'], *args['tools']]
    if any(name not in owned for name in selected):
        raise ValueError('Every reviewed Combine body must still belong to the same component.')
    target, *tool_indices = (owned[name] for name in selected)
    bodies = tuple(source.solids())
    if args['operation'] != 'join':
        for index in tool_indices:
            overlap = _boolean(BRepAlgoAPI_Common, bodies[target], bodies[index])
            if sum(body.volume for body in overlap) <= 1.e-8:
                raise ValueError('Every reviewed Combine tool must intersect the target.')
    tool = _tool_union([bodies[i] for i in tool_indices])
    # Exclude selected tools from the unreviewed-neighbor check. They remain
    # native input shapes, and are put back only when Keep tools was reviewed.
    unreviewed = [body for i, body in enumerate(bodies) if i not in (target, *tool_indices)]
    stock = cad.Part([bodies[target], *unreviewed])
    scoped = component_extrude_boolean(stock, tool, 0, args['operation'], label='Combine')
    result_body = scoped.shape.solids()[0]
    included = tuple(i for i in range(len(bodies)) if args['keep_tools'] or i not in tool_indices)
    part = cad.Part([result_body if i == target else bodies[i] for i in included])
    native = tuple(part.solids())
    if (not part.is_valid or len(native) != len(included)
            or any(not bodies[i].is_same(body) for i, body in zip(included, native, strict=True) if i != target)):
        raise ValueError('Component Combine could not preserve every unchanged native body.')
    touched = set([target] if args['keep_tools'] else [target, *tool_indices])
    return ScopedCombine(part, tuple(names[i] for i in included), tuple(names[i] for i in sorted(touched)))


def consumed_component_combine_tools(feature):
    """Report intentionally retired IDs only for a successfully evaluated scoped Combine."""
    if feature.kind != 'combine':
        return ()
    from UI.model.combine_body_groups import COMBINE_BODY_GROUPS
    from UI.model.component_combine_multi import COMPONENT_COMBINE_MULTI

    args = feature.parameters
    if COMPONENT_COMBINE_SCOPE not in args and COMPONENT_COMBINE_MULTI not in args:
        return ()
    groups = args.get(COMBINE_BODY_GROUPS)
    if groups is None:
        return () if args['keep_tools'] else tuple(args['tools'])
    return tuple(tool for row in groups if not row['keep_tools'] for tool in row['tools'])
