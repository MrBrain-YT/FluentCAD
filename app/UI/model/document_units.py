"""Model coordinates are stored in millimeters, independent of display units."""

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
