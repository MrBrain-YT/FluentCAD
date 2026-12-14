"""Opt-in substitution of existing sketch parameters, without eval or recursive expansion."""
import math
import re


_FORMAT = re.compile(r'\.([0-8])f')


def _enabled(options):
    enabled = options.get('substitute_parameters', False) if isinstance(options, dict) else False
    if type(enabled) is not bool:
        raise ValueError('Text parameter substitution must be true or false.')
    return enabled


def _tokens(text):
    if not isinstance(text, str) or len(text) > 256:
        raise ValueError('Enter sketch text of at most 256 characters.')
    index = 0
    while index < len(text):
        char = text[index]
        if char not in '{}':
            yield char, None
            index += 1
        elif text[index:index + 2] == char * 2:
            yield char, None
            index += 2
        else:
            if char == '}':
                raise ValueError('Use {{ and }} for literal braces in parameter text.')
            end = text.find('}', index + 1)
            if end < 0:
                raise ValueError('Close each text parameter name with a brace.')
            name, marker, fmt = text[index + 1:end].partition(':')
            if not name.isidentifier():
                raise ValueError('Put one existing parameter name inside each pair of braces.')
            precision = _FORMAT.fullmatch(fmt) if marker else None
            if marker and precision is None:
                raise ValueError('Use a decimal format such as {width:.2f} with zero to eight places.')
            yield None, (name, precision.group(1) if precision else None)
            index = end + 1


def sketch_text_dependencies(text, options):
    if not _enabled(options):
        return set()
    return {substitution[0] for _, substitution in _tokens(text) if substitution is not None}


def sketch_text_consumers(features, names):
    """Find stored links even in suppressed steps, ignoring ordinary literal text."""
    names = set(names)
    for feature in features:
        if feature.kind != 'planar_sketch':
            continue
        for entity in feature.parameters.get('entities', ()):
            if not isinstance(entity, dict) or entity.get('type') != 'text':
                continue
            try:
                used = sketch_text_dependencies(entity.get('text'), entity.get('text_layout'))
            except ValueError:
                continue  # An invalid stored template is diagnosed when it is edited or rebuilt.
            if matches := used & names:
                yield feature.name, matches


def resolve_sketch_text(text, options, number, *, text_parameters=None):
    if not _enabled(options):
        return text
    text_parameters = text_parameters or {}
    output = []
    size = 0
    for literal, substitution in _tokens(text):
        if substitution is None:
            value = literal
        else:
            name, precision = substitution
            if name in text_parameters:
                if precision is not None:
                    raise ValueError(f'Text parameter “{name}” does not accept a numeric format.')
                value = text_parameters[name]
            else:
                try:
                    number_value = number(name)
                except ValueError as exc:
                    raise ValueError(f'Text parameter “{name}” is unavailable.') from exc
                if not math.isfinite(number_value):
                    raise ValueError(f'Text parameter “{name}” is not finite.')
                value = format(number_value, f'.{precision}f' if precision is not None else '.9g')
        size += len(value)
        if size > 256:
            raise ValueError('The expanded text must have at most 256 characters and cannot be empty.')
        output.append(value)
    result = ''.join(output)
    if not result.strip():
        raise ValueError('The expanded text must have at most 256 characters and cannot be empty.')
    return result
