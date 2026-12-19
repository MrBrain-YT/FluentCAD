"""Model coordinates are stored in millimeters, independent of display units."""

import re


LENGTH_UNITS = {'mm': 1., 'cm': 10., 'm': 1000., 'in': 25.4, 'ft': 304.8}


_SKETCH_UNIT_LABELS = {
    'мм': 'mm', 'см': 'cm', 'м': 'm', 'дюйм': 'in', 'фут': 'ft',
    'град': 'deg', 'рад': 'rad',
}
_SKETCH_DECIMAL_COMMA = re.compile(
    r'(?<![\w.,])(?:[0-9]+,[0-9]*|,[0-9]+)(?:[eE][+-]?[0-9]+)?(?![0-9.,])')
_SKETCH_LOCAL_UNIT = re.compile(
    r'(?<![\w.,])(?P<number>(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)'
    r'[ \t]*(?P<unit>дюйм|град|фут|рад|мм|см|м)(?!\w)', re.IGNORECASE)


def canonical_sketch_input(text):
    """Normalize typed dimension literals, not saved expressions or parameter names."""
    text = text.replace('\u00a0', ' ').replace('\u202f', ' ')
    text = _SKETCH_DECIMAL_COMMA.sub(lambda token: token[0].replace(',', '.'), text)
    return _SKETCH_LOCAL_UNIT.sub(
        lambda token: token['number'] + ' ' + _SKETCH_UNIT_LABELS[token['unit'].lower()], text)


def validate_units(value):
    if not isinstance(value, str) or value not in LENGTH_UNITS:
        raise ValueError('Unsupported document length unit.')
    return value


def length_expression(text, unit):
    """Keep model parameter expressions in model units and convert literal measurements."""
    scale = LENGTH_UNITS[unit]
    if scale == 1 or not text.strip():
        return text
    from UI.model.expressions import model_expression
    try:
        if model_expression(text):
            return text
    except ValueError:
        return text
    try:
        return str(float(text) * scale)
    except ValueError:
        return f'({text.strip()}) * {scale:g}'
