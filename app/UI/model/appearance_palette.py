"""Named project colors. Deleting a swatch never removes an applied color."""
import unicodedata

from UI.model.body_appearance import validate_appearance_color, validate_body_appearances


MAX_PROJECT_SWATCHES = 100
MAX_SWATCH_NAME = 48


def validate_swatch_name(value):
    if not isinstance(value, str):
        raise ValueError('Enter a color name.')
    name = value.strip()
    if not name or len(name) > MAX_SWATCH_NAME or any(
            unicodedata.category(char).startswith('C') for char in name):
        raise ValueError(f'Color names must contain 1–{MAX_SWATCH_NAME} visible characters.')
    return name


def swatch_name_key(value):
    return unicodedata.normalize('NFKC', value).casefold()


def validate_appearance_palette(value):
    if not isinstance(value, list) or len(value) > MAX_PROJECT_SWATCHES:
        raise ValueError(f'A project can contain at most {MAX_PROJECT_SWATCHES} saved colors.')
    result = []
    names, colors = set(), set()
    for entry in value:
        if not isinstance(entry, dict) or set(entry) != {'name', 'color'}:
            raise ValueError('Invalid project color.')
        name = validate_swatch_name(entry['name'])
        color = validate_appearance_color(entry['color'])
        key = swatch_name_key(name)
        if key in names:
            raise ValueError('A saved color already has that name.')
        if color in colors:
            raise ValueError('That color is already saved in this design.')
        result.append({'name': name, 'color': color})
        names.add(key)
        colors.add(color)
    return result


def edit_appearance_palette(entries, name, color, *, replaces=None):
    """Return a validated project palette, keeping edited swatches in place."""
    result = [entry.copy() for entry in entries]
    if replaces is not None:
        index = next((i for i, entry in enumerate(result) if entry['color'] == replaces), None)
        if index is None:
            raise ValueError('That saved color no longer exists.')
        result[index] = {'name': name, 'color': color}
    else:
        result.append({'name': name, 'color': color})
    return validate_appearance_palette(result)


def remove_appearance_swatch(entries, color):
    return validate_appearance_palette([entry for entry in entries if entry['color'] != color])


def replace_applied_color(entries, previous, color):
    """An explicit bulk recolor, including overrides on suppressed bodies."""
    previous = validate_appearance_color(previous)
    color = validate_appearance_color(color)
    return validate_body_appearances([
        {**entry, 'color': color} if entry.get('color') == previous else entry
        for entry in entries
    ])
