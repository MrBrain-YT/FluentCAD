"""Literal user parameter type, kept out of the numeric formula namespace."""
import keyword
import unicodedata


MAX_TEXT_PARAMETER = 256


def text_parameter_value(value):
    if not isinstance(value, str) or len(value) > MAX_TEXT_PARAMETER:
        raise ValueError(f'Enter text of at most {MAX_TEXT_PARAMETER} characters.')
    if any(unicodedata.category(char) in ('Cc', 'Cs') and char not in '\n\t' for char in value):
        raise ValueError('A text parameter contains an unsupported control character.')
    return {'text': value}


def split_user_parameters(parameters):
    """Return numeric formulas and checked literal strings; never coerce one into the other."""
    numeric, strings = {}, {}
    for name, value in parameters.items():
        if isinstance(value, dict):
            if (not isinstance(name, str) or not name.isidentifier() or name.startswith('_')
                    or keyword.iskeyword(name) or len(name) > 64):
                raise ValueError('Enter a valid text parameter name of at most 64 characters.')
            if set(value) != {'text'}:
                raise ValueError(f'Invalid literal text parameter: {name}.')
            try:
                strings[name] = text_parameter_value(value['text'])['text']
            except ValueError as exc:
                raise ValueError(f'Invalid text parameter {name}: {exc}') from exc
        else:
            numeric[name] = value
    return numeric, strings
