"""Named project colors. Deleting a swatch never removes an applied color."""
import unicodedata
from uuid import uuid4

from UI.model.appearance_finish import validate_appearance_finish
from UI.model.appearance_identity import validate_swatch_id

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
    names, colors, identities = set(), set(), set()
    for entry in value:
        if (not isinstance(entry, dict) or not {'name', 'color'} <= entry.keys()
                or set(entry) - {'name', 'color', 'id', 'finish'}
                or ('finish' in entry and 'id' not in entry)):
            raise ValueError('Invalid project color.')
        name = validate_swatch_name(entry['name'])
        color = validate_appearance_color(entry['color'])
        key = swatch_name_key(name)
        if key in names:
            raise ValueError('A saved color already has that name.')
        style = {'name': name, 'color': color}
        if 'id' in entry:
            identity = validate_swatch_id(entry['id'])
            if identity in identities:
                raise ValueError('Duplicate appearance swatch identity.')
            identities.add(identity)
            style['id'] = identity
            if 'finish' in entry:
                style['finish'] = validate_appearance_finish(entry['finish'])
        else:
            if color in colors:
                raise ValueError('That legacy color is already saved in this design.')
            colors.add(color)
        result.append(style)
        names.add(key)
    return result


def edit_appearance_palette(entries, name, color, *, replaces=None):
    """Return a validated project palette, keeping edited swatches in place."""
    result = [entry.copy() for entry in entries]
    if replaces is not None:
        index = next((i for i, entry in enumerate(result) if 'id' not in entry and entry['color'] == replaces), None)
        if index is None:
            raise ValueError('That saved color no longer exists.')
        result[index] = {'name': name, 'color': color}
    else:
        result.append({'name': name, 'color': color})
    return validate_appearance_palette(result)


def remove_appearance_swatch(entries, color):
    return validate_appearance_palette([entry for entry in entries if 'id' in entry or entry['color'] != color])


def replace_applied_color(entries, previous, color):
    """An explicit bulk recolor, including overrides on suppressed bodies."""
    previous = validate_appearance_color(previous)
    color = validate_appearance_color(color)
    return validate_body_appearances([
        {**entry, 'color': color} if entry.get('color') == previous and 'swatch' not in entry else entry
        for entry in entries
    ])


def swatch_index(entries, identity):
    return next((index for index, item in enumerate(entries) if item.get('id') == identity), None)


def unique_swatch_name(entries, base, *, suffix=''):
    names = {swatch_name_key(entry['name']) for entry in entries}
    for counter in range(len(names) + 1):
        ending = suffix + (f' {counter + 1}' if counter else '')
        head = base[:MAX_SWATCH_NAME - len(ending)].rstrip()
        candidate = head + ending
        if swatch_name_key(candidate) not in names:
            return candidate
    raise ValueError('Could not choose a unique swatch name.')


def new_swatch_id():
    return uuid4().hex


def edit_appearance_asset(entries, identity, name, color, *, create=False, finish=None):
    identity = validate_swatch_id(identity)
    result = [entry.copy() for entry in entries]
    item = {'id': identity, 'name': name, 'color': color}
    if finish is not None:
        item['finish'] = finish
    index = swatch_index(result, identity)
    if (index is None) != create:
        raise ValueError('The appearance swatch changed or no longer exists.')
    if create:
        result.append(item)
    else:
        result[index] = item
    return validate_appearance_palette(result)


def remove_appearance_asset(entries, identity):
    identity = validate_swatch_id(identity)
    if swatch_index(entries, identity) is None:
        raise ValueError('That appearance swatch no longer exists.')
    return validate_appearance_palette([entry for entry in entries if entry.get('id') != identity])


def update_appearance_asset_links(entries, identity, color, *, finish=None):
    """Update only linked occurrences, or freeze their current style on deletion."""
    validate_swatch_id(identity)
    if color is not None:
        color = validate_appearance_color(color)
        finish = None if finish is None else validate_appearance_finish(finish)
    elif finish is not None:
        raise ValueError('Do not supply a finish when detaching an appearance.')
    result = []
    for entry in entries:
        entry = dict(entry)
        if entry.get('swatch') == identity:
            if color is None:
                del entry['swatch']
            else:
                entry['color'] = color
                if finish is None:
                    entry.pop('finish', None)
                else:
                    entry['finish'] = finish.copy()
        result.append(entry)
    return result


def validate_appearance_links(palette, *assignments):
    styles = {item['id']: (item['color'], item.get('finish')) for item in palette if 'id' in item}
    for group in assignments:
        for item in group:
            if 'swatch' in item and styles.get(item['swatch']) != (item.get('color'), item.get('finish')):
                raise ValueError('An appearance link has a missing swatch or inconsistent style.')


def has_appearance_asset_manifest(manifest):
    view = manifest.get('view')
    if not isinstance(view, dict):
        return False
    for field, key in (('appearance_palette', 'id'), ('body_appearances', 'swatch'),
                       ('face_appearances', 'swatch')):
        entries = view.get(field)
        if isinstance(entries, list) and any(isinstance(item, dict) and key in item for item in entries):
            return True
    return False


def has_appearance_finish_manifest(manifest):
    view = manifest.get('view')
    if not isinstance(view, dict):
        return False
    for name in ('appearance_palette', 'body_appearances', 'face_appearances'):
        entries = view.get(name)
        if isinstance(entries, list) and any(isinstance(item, dict) and 'finish' in item for item in entries):
            return True
    return False
