"""Serialized identity for a saved appearance, independent of its color."""
import re

_SWATCH_ID = re.compile(r'[0-9a-f]{32}', re.ASCII)


def validate_swatch_id(value):
    if not isinstance(value, str) or not _SWATCH_ID.fullmatch(value):
        raise ValueError('Invalid appearance swatch identity.')
    return value


def merge_visual_style(target, entry):
    """Color and its source are atomic; opacity is an independent property."""
    if 'color' in entry:
        target['color'] = entry['color']
        if 'swatch' in entry:
            target['swatch'] = entry['swatch']
        else:
            target.pop('swatch', None)
        if 'finish' in entry:
            target['finish'] = entry['finish'].copy()
        else:
            target.pop('finish', None)
    if 'opacity' in entry:
        target['opacity'] = entry['opacity']
