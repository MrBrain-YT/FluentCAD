"""Prepare global document parameter definitions without changing a live model.

The caller owns a single candidate that publishes the resulting parameters and
operation together. Reference-sketch measurements remain local to Timeline.
"""
from dataclasses import dataclass
import keyword
import math
import re

from UI.model.document_units import LENGTH_UNITS
from UI.model.expressions import evaluate_expression, model_expression
from UI.model.feature_graph import resolve_parameters
from UI.model.parameter_annotations import ParameterExpressions


_PARAMETER_NAME = re.compile(r'[A-Za-z][A-Za-z_0-9]{0,63}\Z')
_RESERVED = frozenset(('sin', 'cos', 'tan', 'mm', 'cm', 'm', 'in', 'ft', 'deg', 'rad'))


@dataclass(frozen=True)
class InlineField:
    text: str
    dimension: str
    unit: str | None = None
    minimum: float = -math.inf
    maximum: float = math.inf


@dataclass(frozen=True)
class InlineParameters:
    parameters: ParameterExpressions
    arguments: tuple
    values: tuple
    created: tuple


def inline_definition(text):
    """Split the opt-in assignment syntax, never accepting comparison or chained assignments."""
    if not isinstance(text, str) or len(text) > 324:
        raise ValueError('Enter an expression of at most 256 characters, optionally with a parameter name.')
    if '=' not in text:
        return None
    name, expression = (item.strip() for item in text.split('=', 1))
    if not _PARAMETER_NAME.fullmatch(name) or keyword.iskeyword(name) or name in _RESERVED:
        raise ValueError('Enter a parameter name such as box_width.')
    if not expression or '=' in expression or len(expression) > 256:
        raise ValueError('Use one assignment, such as box_width = 1 in.')
    return name, expression


def reserved_reference_names(graph):
    """Include suppressed sketches so an inline definition cannot shadow them later."""
    return {constraint['parameter_name'] for step in graph.features
            if step.kind == 'planar_sketch'
            for constraint in step.parameters.get('constraints', ())
            if isinstance(constraint, dict) and isinstance(constraint.get('parameter_name'), str)}


def prepare_inline_parameters(parameters, fields, *, scoped_values=None, reserved_names=()):
    """Validate all drafts at once and return the exact authored operation values.

    A definition can refer to existing or other draft document parameters.
    Ordinary field expressions can additionally refer to upstream measurements.
    Definitions never capture a Timeline-local value and cannot shadow one.
    """
    fields = tuple(fields)
    if not fields:
        return InlineParameters(ParameterExpressions(parameters), (), (), ())
    scoped_values = dict(scoped_values or {})
    reserved = set(parameters) | set(scoped_values) | set(reserved_names)
    original = ParameterExpressions(parameters)
    expressions = dict(original)
    annotations = original.annotations
    parsed = []
    created = []
    for field in fields:
        text = field.text.strip()
        definition = inline_definition(text)
        if definition is not None:
            name, expression = definition
            if name in reserved:
                raise ValueError(f'The parameter name {name} is already in use.')
            reserved.add(name)
            unit = field.unit or {'length': 'mm', 'angle': 'deg'}.get(field.dimension)
            if unit is not None and not model_expression(expression):
                # Bare arithmetic in the active field uses that field's units.
                # Persist the dimensional intent, not just a numeric scale.
                expression = f'({expression}) * 1 {unit}'
            expressions[name] = expression
            annotations[name] = {'favorite': True}
            created.append(name)
            text = name
        parsed.append(text)
    updated = ParameterExpressions(expressions, annotations)
    typed = resolve_parameters(updated, quantities=True)
    scope = dict(scoped_values)
    scope.update(typed)
    arguments, values = [], []
    for field, expression in zip(fields, parsed, strict=True):
        value = evaluate_expression(expression, scope, expected=field.dimension)
        preserve = model_expression(expression)
        if field.unit is not None and not preserve:
            value *= LENGTH_UNITS[field.unit]
        if not math.isfinite(value) or not field.minimum <= value <= field.maximum:
            raise ValueError('A parameter is outside the allowed range.')
        arguments.append(expression if preserve else value)
        values.append(value)
    return InlineParameters(updated, tuple(arguments), tuple(values), tuple(created))
