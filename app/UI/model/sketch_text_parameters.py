"""Small opt-in substitution of existing numeric sketch parameters, without eval formats."""
import math
import re


_FORMAT = re.compile(r'\.([0-8])f')


def resolve_sketch_text(text, options, number):
    enabled = options.get('substitute_parameters', False) if isinstance(options, dict) else False
    if type(enabled) is not bool:
        raise ValueError('Text parameter substitution must be true or false.')
    if not enabled:
        return text
    if not isinstance(text, str) or len(text) > 256:
        raise ValueError('Enter sketch text of at most 256 characters.')
    output, index = [], 0
    while index < len(text):
        char = text[index]
        if char in '{}':
            if text[index:index + 2] == char * 2:
                output.append(char)
                index += 2
                continue
            if char == '}':
                raise ValueError('Use {{ and }} for literal braces in parameter text.')
            end = text.find('}', index + 1)
            if end < 0:
                raise ValueError('Close each text parameter name with a brace.')
            substitution = text[index + 1:end]
            name, marker, fmt = substitution.partition(':')
            if not name.isidentifier():
                raise ValueError('Put one existing parameter name inside each pair of braces.')
            precision = _FORMAT.fullmatch(fmt) if marker else None
            if marker and precision is None:
                raise ValueError('Use a decimal format such as {width:.2f} with zero to eight places.')
            try:
                value = number(name)
            except ValueError as exc:
                raise ValueError(f'Text parameter “{name}” is unavailable.') from exc
            if not math.isfinite(value):
                raise ValueError(f'Text parameter “{name}” is not finite.')
            output.append(format(value, f'.{precision.group(1)}f') if precision else format(value, '.9g'))
            index = end + 1
        else:
            output.append(char)
            index += 1
    result = ''.join(output)
    if not result.strip() or len(result) > 256:
        raise ValueError('The expanded text must have at most 256 characters and cannot be empty.')
    return result
