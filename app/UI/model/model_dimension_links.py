"""Explicit, Timeline-local links to authored numeric model dimensions."""
from dataclasses import replace
import re

from UI.model.expressions import Quantity, evaluate_expression, expression_dependencies
from UI.model.model_parameter_fields import model_parameter_fields


ALIASES = 'model_dimension_aliases'
BINDINGS = 'model_dimension_bindings'
_ALIAS = re.compile(r'd(?:0|[1-9][0-9]{0,8})\Z')
_DIMENSIONS = {'length': (1, 0), 'angle': (0, 1), 'scalar': (0, 0)}


def slot_for(field):
    return field.key if field.index is None else f'{field.key}:{field.index}'


def link_fields(step):
    """Only fields whose saved expression drives the reviewed replay path."""
    if step.kind in ('primitive', 'placed_primitive'):
        return tuple(model_parameter_fields(step))
    if step.kind == 'extrude' and step.parameters.get('extent', 'distance') == 'distance':
        if not any(step.parameters.get(key) for key in
                   ('second_distance', 'second_target', 'curves', 'thickness', 'surface', 'target')):
            return tuple(field for field in model_parameter_fields(step) if field.key == 'distance')
    return ()


def sketch_reference_names(features):
    return {row['parameter_name'] for step in features if step.kind == 'planar_sketch'
            for row in step.parameters.get('constraints', ())
            if isinstance(row, dict) and isinstance(row.get('parameter_name'), str)}


def alias_sources(features, parameters):
    """Return alias -> (owner ID, source signature, field), including suppressed owners."""
    catalog = {}
    reserved = set(parameters) | sketch_reference_names(features)
    for step in features:
        if ALIASES not in step.parameters:
            continue
        aliases = step.parameters[ALIASES]
        fields = {slot_for(field): field for field in link_fields(step)}
        if not isinstance(aliases, dict) or not aliases or aliases.keys() - fields.keys():
            raise ValueError(f'{step.name}: a linked model dimension no longer exists.')
        for slot, alias in aliases.items():
            if not isinstance(alias, str) or not _ALIAS.fullmatch(alias):
                raise ValueError(f'{step.name}: invalid model dimension name.')
            if alias in catalog or alias in reserved:
                raise ValueError(f'{step.name}: the parameter name {alias} is already in use.')
            signature = (f'{step.kind}/{step.parameters["type"]}/{slot}'
                         if step.kind in ('primitive', 'placed_primitive') else f'extrude/{slot}')
            catalog[alias] = (step.id, signature, fields[slot])
    return catalog


def dependency_ids(step):
    metadata = step.parameters.get(BINDINGS)
    return {target[0] for target in metadata.values() if isinstance(target, list)
            and len(target) == 2 and isinstance(target[0], str)} if isinstance(metadata, dict) else set()


def expression_aliases(step, catalog):
    result = set()
    if catalog:
        supported = set(link_fields(step))
        for field in model_parameter_fields(step):
            if not isinstance(field.value, str):
                continue
            if set(re.findall(r'\bd[0-9]+\b', field.value)) & catalog.keys():
                names = expression_dependencies(field.value) & catalog.keys()
                if names and field not in supported:
                    raise ValueError(f'{field.label} does not support linked model dimensions.')
                result.update(names)
    return result


def checked_bindings(step, catalog, earlier):
    """Persisted identity must agree with the expression and the earlier source."""
    if BINDINGS not in step.parameters and not catalog:
        return {}
    saved = step.parameters.get(BINDINGS, {})
    names = expression_aliases(step, catalog)
    if not isinstance(saved, dict) or set(saved) != names or (BINDINGS in step.parameters and not saved):
        raise ValueError('A model dimension reference is missing or does not match its saved expression.')
    for alias, target in saved.items():
        owner, signature, _ = catalog[alias]
        if target != [owner, signature] or owner not in earlier:
            raise ValueError(f'Model dimension {alias} must belong to its saved earlier operation and field.')
    return {alias: target[0] for alias, target in saved.items()}


def bind_edited_fields(features, parameters, edited_ids):
    """Resolve names only for intentionally edited fields, never during replay."""
    catalog = alias_sources(features, parameters)
    earlier = set()
    result = []
    for step in features:
        if step.id in edited_ids:
            bindings = {alias: list(catalog[alias][:2]) for alias in sorted(expression_aliases(step, catalog))}
            if any(target[0] not in earlier for target in bindings.values()):
                raise ValueError(f'{step.name}: a model dimension must belong to an earlier operation.')
            arguments = dict(step.parameters)
            arguments.pop(BINDINGS, None)
            if bindings:
                arguments[BINDINGS] = bindings
            step = replace(step, parameters=arguments)
        earlier.add(step.id)
        result.append(step)
    return tuple(result)


def add_aliases(features, parameters, selections):
    """Allocate a new name to each selected (step ID, slot), without moving old names."""
    catalog = alias_sources(features, parameters)
    used = set(catalog) | set(parameters) | sketch_reference_names(features)
    next_index = max((int(name[1:]) for name in catalog), default=-1) + 1
    remaining = set(selections)
    result = []
    for step in features:
        aliases = dict(step.parameters.get(ALIASES, {}))
        for field in link_fields(step):
            slot = slot_for(field)
            if (step.id, slot) not in remaining:
                continue
            remaining.remove((step.id, slot))
            if step.suppressed:
                raise ValueError('Unsuppress the operation before naming its model dimension.')
            if slot not in aliases:
                while f'd{next_index}' in used:
                    next_index += 1
                if next_index > 999999999:
                    raise ValueError('No more model dimension names are available.')
                aliases[slot] = f'd{next_index}'
                used.add(aliases[slot])
        if aliases != step.parameters.get(ALIASES, {}):
            step = replace(step, parameters={**step.parameters, ALIASES: aliases})
        result.append(step)
    if remaining:
        raise ValueError('Choose a supported model dimension.')
    return tuple(result)


def dimension_quantity(field, scope):
    value = (evaluate_expression(field.value, scope, expected=field.dimension)
             if isinstance(field.value, str) else float(field.value))
    return Quantity(value, _DIMENSIONS[field.dimension], False)
