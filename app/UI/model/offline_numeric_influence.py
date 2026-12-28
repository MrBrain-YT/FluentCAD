"""Read-only numeric parameter evidence for a bounded set of Timeline recipes."""
from collections import defaultdict, deque
from dataclasses import dataclass

from UI.model.expressions import evaluate_quantity, expression_dependencies
from UI.model.feature_graph import feature_dependencies, resolve_parameters
from UI.model.text_user_parameters import split_user_parameters


@dataclass(frozen=True, slots=True)
class NumericInfluence:
    identity: str
    parameters: tuple[str, ...]
    unresolved: tuple[str, ...] = ()


def _scalars(record, names):
    for name in names:
        value = record.get(name)
        if isinstance(value, (tuple, list)):
            yield from (item for item in value if isinstance(item, str))
        elif isinstance(value, str):
            yield value


def _reviewed_feature_expressions(step):
    """Extract only fields passed into the numeric evaluator by these recipes."""
    args = step.parameters
    if step.kind == 'datum_plane' and not set(args) - {'origin', 'normal', 'x_dir', 'display_extent'}:
        yield from _scalars(args, ('origin', 'normal', 'x_dir'))
    elif step.kind == 'rectangle_sketch':
        yield from _scalars(args, ('width', 'height'))
    elif step.kind == 'primitive':
        yield from _scalars(args, ('dimensions', 'position'))
    elif step.kind == 'move' and not set(args) - {'translation', 'rotation', 'pivot', 'copy', 'body_targets'}:
        yield from _scalars(args, ('translation', 'rotation', 'pivot'))
    elif step.kind == 'planar_sketch':
        points = args.get('points', {})
        if isinstance(points, dict):
            yield from _scalars(points, points)
        for entity in args.get('entities', ()):
            if isinstance(entity, dict):
                fields = {
                    'circle': ('radius',), 'ellipse': ('radius_x', 'radius_y', 'rotation', 'start_angle', 'end_angle'),
                    'nurbs': ('knots', 'weights'), 'periodic_nurbs': ('weights', 'spans'),
                }.get(entity.get('type'), ())
                yield from _scalars(entity, fields)


def _names_that_change_expression(expression, values, updates):
    try:
        dependencies = expression_dependencies(expression)
        selected = dependencies & updates.keys()
        if not selected or not dependencies <= values.keys():
            return (), ()
        before = {name: values[name] for name in dependencies}
        original = evaluate_quantity(expression, before)
    except (ValueError, ArithmeticError):
        return (), ()
    after = {name: updates.get(name, before[name]) for name in before}
    if any(value is None for value in after.values()):
        return selected, {name for name in selected if after[name] is None}
    try:
        return ((), ()) if evaluate_quantity(expression, after) == original else (selected, ())
    except (ValueError, ArithmeticError):
        return selected, selected


_ABSENT = object()


def _incoming_formulas(base, local, remote):
    """Adopt just incoming nonconflicting authored formulas in a temporary mapping."""
    preview = dict(local)
    for name in base.keys() | remote.keys():
        old = base.get(name, _ABSENT)
        incoming = remote.get(name, _ABSENT)
        if old == incoming or local.get(name, _ABSENT) != old:
            continue
        if incoming is _ABSENT:
            preview.pop(name, None)
        else:
            preview[name] = incoming
    return split_user_parameters(preview)[0]


def _resolve_formula_preview(formulas):
    """Evaluate independent components; retain unresolved symbols rather than dropping the report."""
    dependents = defaultdict(list)
    pending = {}
    parsed = {}
    values = {name: None for name in formulas}
    for name, formula in formulas.items():
        try:
            dependencies = expression_dependencies(str(formula))
        except ValueError:
            continue
        if not dependencies <= formulas.keys():
            continue
        parsed[name] = dependencies
        pending[name] = len(dependencies)
        for source in dependencies:
            dependents[source].append(name)

    # Missing, invalid and cyclic definitions remain unresolved. An
    # iterative walk avoids increasing the graph evaluator's recursion
    # depth when independent histories create a new combined chain.
    ready = deque(name for name, count in pending.items() if not count)
    for blocked in formulas.keys() - parsed.keys():
        for consumer in dependents[blocked]:
            pending[consumer] -= 1
            if not pending[consumer]:
                ready.append(consumer)
    while ready:
        name = ready.popleft()
        available = {key: values[key] for key in parsed[name]}
        if all(value is not None for value in available.values()):
            try:
                values[name] = evaluate_quantity(str(formulas[name]), available)
            except (ValueError, ArithmeticError):
                pass
        for consumer in dependents[name]:
            pending[consumer] -= 1
            if not pending[consumer]:
                ready.append(consumer)
    return values


def _effective_external_changes(baseline, ours, theirs, *, shadowed):
    base, local, remote = (graph.parameters for graph in (baseline, ours, theirs))
    formulas = _incoming_formulas(base, local, remote)
    local_formulas, _ = split_user_parameters(local)
    if formulas == local_formulas:
        return {}, {}
    values = resolve_parameters(local, quantities=True)
    proposed = _resolve_formula_preview(formulas)
    return values, {name: proposed.get(name) for name in values.keys() - shadowed
                    if values[name] != proposed.get(name)}


def _shadowed_numeric_symbols(*graphs):
    result = set()
    for graph in graphs:
        for table in (graph.measurements, graph.model_dimension_values):
            result.update(name for exports in table.values() for name in exports)
    return result


def numeric_influences(baseline, ours, theirs, revised_ids):
    """Describe potential changes to authored edits if other values were adopted.

    No graph is rebuilt with mixed inputs. The reviewed numerical forecast
    keeps locally authored formulas, evaluates safe incoming definitions
    and flags unresolved fields without attributing them to geometric results.
    """
    if not revised_ids:
        return ()
    shadowed = _shadowed_numeric_symbols(baseline, ours, theirs)
    values, updates = _effective_external_changes(baseline, ours, theirs, shadowed=shadowed)
    if not updates:
        return ()
    available = {key: value for key, value in values.items() if key not in shadowed}
    inherited = {}
    findings = []
    for step in ours.features:
        if step.suppressed or step.id in ours.blocked or step.id not in ours.results:
            continue
        references, unresolved = set(), set()
        for source in feature_dependencies(step):
            if source in inherited:
                previous, problems = inherited[source]
                references.update(previous)
                unresolved.update(problems)
        for expression in _reviewed_feature_expressions(step):
            names, problems = _names_that_change_expression(expression, available, updates)
            references.update(names)
            unresolved.update(problems)
        if references:
            inherited[step.id] = references, unresolved
        if step.id in revised_ids and references:
            findings.append(NumericInfluence(step.id, tuple(sorted(references)), tuple(sorted(unresolved))))
    return tuple(findings)
