"""Model coordinates are stored in millimeters, independent of display units."""
import ast

LENGTH_UNITS = {'mm': 1., 'cm': 10., 'm': 1000., 'in': 25.4, 'ft': 304.8}


def validate_units(value):
    if not isinstance(value, str) or value not in LENGTH_UNITS:
        raise ValueError('Unsupported document length unit.')
    return value


def length_expression(text, unit):
    """Keep model parameter expressions in model units and convert literal measurements."""
    scale = LENGTH_UNITS[unit]
    if scale == 1 or not text.strip():
        return text
    try:
        tree = ast.parse(text.strip(), mode='eval')
    except SyntaxError:
        return text
    if any(isinstance(node, ast.Name) for node in ast.walk(tree)):
        return text
    try:
        return str(float(text) * scale)
    except ValueError:
        return f'({text.strip()}) * {scale:g}'
