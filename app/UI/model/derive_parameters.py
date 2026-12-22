"""Reviewed pinned user parameters shared with native body/sketch Derive.

The receiver stores resolved constants, never executable source formulas or
implicit paths. An alias belongs to exactly one Derive operation; the ordinary
document expression table remains the authoritative numeric/text namespace.
"""
from copy import deepcopy
from dataclasses import dataclass
import keyword
import re

from UI.model.expressions import evaluate_quantity, expression_dependencies
from UI.model.parameter_annotations import ParameterExpressions
from UI.model.text_user_parameters import text_parameter_value

PARAMETER_LINKS = 'parameter_links'
DERIVE_PARAMETER_ARCHIVE = 332
PARAMETER_PIN_KIND = 'derive_parameter_pin'
DERIVE_LINK_KINDS = ('derive_solid', 'derive_planar_sketch', PARAMETER_PIN_KIND)
MAX_LINKS = 32
_NAME = re.compile(r'[A-Za-z][A-Za-z0-9_]{0,63}\Z')
_RESERVED = frozenset(('sin', 'cos', 'tan', 'mm', 'cm', 'm', 'in', 'ft', 'deg', 'rad'))


def checked_name(name):
    if (not isinstance(name, str) or not _NAME.fullmatch(name)
            or keyword.iskeyword(name) or name in _RESERVED):
        raise ValueError('Enter an available parameter identifier of at most 64 characters.')
    return name


def constant_expression(quantity):
    """Preserve value, explicit dimensional signature and implicit scalar status."""
    expression = repr(quantity.value)
    if not quantity.implicit:
        factors = []
        for exponent, unit in zip(quantity.dimension, ('mm', 'deg'), strict=True):
            if exponent:
                factors.append(f'(1 {unit}) ** {exponent}')
        if not factors:
            factors.append('(1 mm / 1 mm)')
        expression = ' * '.join((expression, *factors))
    result = evaluate_quantity(expression)
    if result != quantity:
        raise ValueError('The source quantity cannot be represented losslessly.')
    return expression


def value_signature(value):
    if isinstance(value, dict):
        if set(value) != {'text'} or text_parameter_value(value['text']) != value:
            raise ValueError('Invalid linked text parameter.')
        return ('text',)
    if (not isinstance(value, str) or expression_dependencies(value)):
        raise ValueError('A derived parameter must be a self-contained constant.')
    quantity = evaluate_quantity(value)
    if constant_expression(quantity) != value:
        raise ValueError('Invalid canonical derived parameter constant.')
    return ('numeric', quantity.dimension, quantity.implicit)


@dataclass(frozen=True)
class SourceParameter:
    name: str
    expression: object
    value: object
    comment: str = ''

    @property
    def signature(self):
        return value_signature(self.value)

    def row(self, alias):
        return {'source': checked_name(self.name), 'alias': checked_name(alias),
                'value': deepcopy(self.value)}


def source_parameters(graph):
    from UI.model.feature_graph import resolve_parameters

    expressions = graph.parameters
    quantities = resolve_parameters(expressions, quantities=True)
    records = []
    annotations = expressions.annotations
    for name, expression in expressions.items():
        try:
            checked_name(name)
            value = (text_parameter_value(expression['text']) if isinstance(expression, dict)
                     else constant_expression(quantities[name]))
        except ValueError:
            # The geometry remains eligible even if a legacy parameter cannot
            # be expressed in the receiving project's checked namespace.
            continue
        records.append(SourceParameter(name, deepcopy(expression), value,
                                       annotations.get(name, {}).get('comment', '')))
    return tuple(records)


def parameter_rows(args):
    if PARAMETER_LINKS not in args:
        return ()
    records = args[PARAMETER_LINKS]
    if not isinstance(records, list) or not 1 <= len(records) <= MAX_LINKS:
        raise ValueError('Select one to 32 linked user parameters.')
    sources, aliases = set(), set()
    for row in records:
        if not isinstance(row, dict) or set(row) != {'source', 'alias', 'value'}:
            raise ValueError('Invalid derived parameter record.')
        source, alias = checked_name(row['source']), checked_name(row['alias'])
        if source in sources or alias in aliases:
            raise ValueError('Each linked source and destination parameter must be unique.')
        value_signature(row['value'])
        sources.add(source)
        aliases.add(alias)
    return tuple(records)


def linked_parameter_owners(features):
    """Includes suppressed features: suppression hides geometry, not global parameters."""
    result = {}
    for step in features:
        if PARAMETER_LINKS not in step.parameters:
            continue
        if step.kind not in DERIVE_LINK_KINDS:
            raise ValueError('Only linked Derive steps may own derived parameters.')
        for row in parameter_rows(step.parameters):
            alias = row['alias']
            if alias in result:
                raise ValueError(f'The linked parameter {alias} has multiple owners.')
            result[alias] = (step, row)
    return result


def validate_linked_parameters(features, parameters):
    if not any(PARAMETER_LINKS in step.parameters for step in features):
        return
    from UI.model.model_dimension_links import ALIASES, sketch_reference_names

    owners = linked_parameter_owners(features)
    reserved = sketch_reference_names(features) | {
        name for step in features for name in step.parameters.get(ALIASES, {}).values()
    }
    for alias, (_, row) in owners.items():
        if alias in reserved:
            raise ValueError(f'The derived parameter {alias} conflicts with a model dimension.')
        if alias not in parameters or parameters[alias] != row['value']:
            raise ValueError(f'The derived parameter {alias} is read-only. Update or break its Derive link.')


def insert_parameter_links(graph, source, selections):
    """Build new global constants and link rows without modifying the graph."""
    from UI.model.inline_parameters import reserved_reference_names

    selections = tuple(selections)
    if not selections:
        return {}, graph.parameters
    if len(selections) > MAX_LINKS:
        raise ValueError('Select at most 32 linked user parameters.')
    current = graph.parameters
    values, annotations = dict(current), current.annotations
    reserved = set(current) | reserved_reference_names(graph)
    lookup = {parameter.name: parameter for parameter in source.user_parameters}
    rows = []
    for choice in selections:
        if not isinstance(choice, (tuple, list)) or len(choice) != 2:
            raise ValueError('Choose a source parameter and its destination name.')
        name, alias = map(checked_name, choice)
        if name not in lookup:
            raise ValueError(f'The reviewed source is missing parameter {name}.')
        if alias in reserved:
            raise ValueError(f'The parameter name {alias} is already in use.')
        parameter = lookup[name]
        rows.append(parameter.row(alias))
        values[alias] = deepcopy(parameter.value)
        if parameter.comment:
            annotations[alias] = {'comment': parameter.comment}
        reserved.add(alias)
    metadata = {PARAMETER_LINKS: rows}
    parameter_rows(metadata)
    if len(values) > 1000:
        raise ValueError('The document cannot contain more than 1000 user parameters.')
    return metadata, ParameterExpressions(values, annotations)


def update_parameter_links(graph, args, source):
    rows = parameter_rows(args)
    if not rows:
        return {}, graph.parameters
    lookup = {parameter.name: parameter for parameter in source.user_parameters}
    values = graph.parameters
    updated = []
    for previous in rows:
        name, alias = previous['source'], previous['alias']
        if name not in lookup:
            raise ValueError(f'The reviewed revision is missing linked parameter {name}.')
        parameter = lookup[name]
        if parameter.signature != value_signature(previous['value']):
            raise ValueError(f'The linked parameter {name} changed its type or units.')
        updated.append(parameter.row(alias))
        values[alias] = deepcopy(parameter.value)
    return {PARAMETER_LINKS: updated}, values


def parameter_review_rows(before, after):
    """A stable old/new table for explicit revision review, including unchanged rows."""
    old, new = parameter_rows(before), parameter_rows(after)
    if len(old) != len(new):
        raise ValueError('A revision cannot silently change the linked parameter selection.')
    result = []
    for a, b in zip(old, new, strict=True):
        if (a['source'], a['alias']) != (b['source'], b['alias']):
            raise ValueError('A revision cannot silently rename a linked parameter.')
        result.append((a['source'], a['alias'], deepcopy(a['value']), deepcopy(b['value'])))
    return tuple(result)


def display_constant(value):
    if isinstance(value, dict):
        return value['text']
    quantity = evaluate_quantity(value)
    if quantity.implicit:
        return f'{quantity.value:.12g}'
    unit = {(1, 0): 'mm', (0, 1): 'deg', (0, 0): '1'}.get(quantity.dimension)
    if unit is None:
        unit = ' · '.join(f'{name}^{power}' if power != 1 else name
                          for name, power in zip(('mm', 'deg'), quantity.dimension, strict=True) if power)
    return f'{quantity.value:.12g} {unit}'


def validate_revision_dependencies(previous, candidate):
    """Reject loss of downstream geometry, lineage or previously resolved links."""
    if (set(candidate.blocked) - set(previous.blocked)
            or candidate.body_names.get(candidate.latest_solid_id, ()) !=
            previous.body_names.get(previous.latest_solid_id, ())):
        raise ValueError('The revised parameters would invalidate a dependent Timeline operation.')
    for feature_id, issues in candidate.link_issues.items():
        if set(issues) - set(previous.link_issues.get(feature_id, ())):
            raise ValueError('The revised parameters would invalidate linked sketch geometry.')
