"""Strict, renderer-independent finish values used by appearance swatches."""
from numbers import Integral


DEFAULT_FINISH = (48, 15)  # Percent roughness and metalness, respectively.
FINISH_KEYS = ('roughness', 'metalness')


def validate_appearance_finish(value):
    """Canonical settings contain both integer percentages, or are absent."""
    if not isinstance(value, dict) or set(value) != set(FINISH_KEYS):
        raise ValueError('An appearance finish requires roughness and metalness.')
    result = {}
    for key in FINISH_KEYS:
        percent = value[key]
        if (isinstance(percent, bool) or not isinstance(percent, Integral)
                or not 0 <= percent <= 100):
            raise ValueError('Appearance finish values must be whole percentages from 0 to 100.')
        result[key] = int(percent)
    return result


def finish_key(finish):
    return DEFAULT_FINISH if finish is None else tuple(finish[key] for key in FINISH_KEYS)
