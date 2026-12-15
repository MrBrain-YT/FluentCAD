"""Visual-only body overrides, independent of geometry and physical material."""
from copy import deepcopy
import re

from UI.model.appearance_finish import validate_appearance_finish
from UI.model.appearance_identity import merge_visual_style, validate_swatch_id
from UI.model.body_visibility import (
    describe_body, resolve_solid_body_reference, solid_body_reference, validate_body_reference,
)


DEFAULT_BODY_COLOR = '#d1d8e2'
DEFAULT_BODY_OPACITY = 100
MIN_BODY_OPACITY = 10
MAX_BODY_OVERRIDES = 1_000
COLOR_FORMAT = re.compile(r'#[0-9a-fA-F]{6}', re.ASCII)
_OMITTED = object()


def validate_appearance_color(value):
    if not isinstance(value, str) or COLOR_FORMAT.fullmatch(value) is None:
        raise ValueError('Enter an RGB color in #RRGGBB format.')
    return value.lower()


def validate_body_opacity(value):
    if type(value) is not int or not MIN_BODY_OPACITY <= value <= DEFAULT_BODY_OPACITY:
        raise ValueError(f'Body opacity must be a whole percentage from {MIN_BODY_OPACITY} to {DEFAULT_BODY_OPACITY}.')
    return value


def validate_body_appearances(value):
    if not isinstance(value, list) or len(value) > MAX_BODY_OVERRIDES:
        raise ValueError('Invalid body appearances.')
    result = []
    seen = set()
    for entry in value:
        if (not isinstance(entry, dict) or set(entry) - {'body', 'color', 'opacity', 'swatch', 'finish'}
                or 'body' not in entry or not ({'color', 'opacity'} & entry.keys())
                or (({'swatch', 'finish'} & entry.keys()) and 'color' not in entry)):
            raise ValueError('Invalid body appearance.')
        reference = entry['body']
        if isinstance(reference, str):
            if not reference or not reference.strip() or len(reference) > 180:
                raise ValueError('Invalid body appearance identity.')
            key = reference
        else:
            reference = validate_body_reference(reference)
            key = (tuple(reference['center']), tuple(reference['size']), reference['volume'],
                   reference['faces'], reference['edges'])
        if key in seen:
            raise ValueError('Duplicate body appearance identity.')
        seen.add(key)
        appearance = {'body': deepcopy(reference)}
        if 'color' in entry:
            appearance['color'] = validate_appearance_color(entry['color'])
        if 'finish' in entry:
            appearance['finish'] = validate_appearance_finish(entry['finish'])
        if 'swatch' in entry:
            appearance['swatch'] = validate_swatch_id(entry['swatch'])
        if 'opacity' in entry and validate_body_opacity(entry['opacity']) != DEFAULT_BODY_OPACITY:
            appearance['opacity'] = entry['opacity']
        if len(appearance) > 1:
            result.append(appearance)
    return result


def _resolved_entries(entries, bodies, names, *, descriptions=None):
    # Fast path for graph-backed bodies, including duplicates and missing bodies.
    current_names = {}
    for index, name in enumerate(names):
        if name is not None:
            current_names[name] = index if name not in current_names else None
    for entry in entries:
        reference = entry['body']
        if isinstance(reference, str):
            index = current_names.get(reference)
            if index is not None:
                yield index, entry
        else:
            if descriptions is None:
                # The same immutable solids are searched for each legacy
                # override. Measure them once, only when such an override exists.
                descriptions = tuple(map(describe_body, bodies))
            try:
                yield resolve_solid_body_reference(reference, bodies, names, descriptions=descriptions), entry
            except ValueError:
                # Missing or ambiguous references must not recolor a different
                # solid. Keep them so suppression/Undo can bring the body back.
                continue


def resolve_body_styles(entries, bodies, names, *, descriptions=None):
    styles = {}
    # A stable graph identity wins per property over an older geometric
    # fallback. Keep unrelated properties on legacy documents.
    for index, entry in sorted(_resolved_entries(entries, bodies, names, descriptions=descriptions),
                               key=lambda match: isinstance(match[1]['body'], str)):
        merge_visual_style(styles.setdefault(index, {}), entry)
    return styles


def resolve_body_appearances(entries, bodies, names, *, descriptions=None):
    return {index: style['color'] for index, style in resolve_body_styles(
        entries, bodies, names, descriptions=descriptions).items()
            if 'color' in style}


def bind_legacy_body_appearances(entries, bodies, names, *, descriptions=None):
    """Bind resolved legacy colors before a parametric edit changes their witness."""
    unique = {}
    for index, name in enumerate(names):
        if name is not None:
            unique[name] = index if name not in unique else None
    if not any(index is not None for index in unique.values()):
        return entries

    legacy = (entry for entry in entries if isinstance(entry['body'], dict))
    promoted = {}
    bodies_with_legacy = {}
    for index, entry in _resolved_entries(legacy, bodies, names, descriptions=descriptions):
        name = names[index] if index < len(names) else None
        if name is None or unique.get(name) != index:
            continue
        promoted[id(entry)] = name
        merge_visual_style(bodies_with_legacy.setdefault(name, {}), entry)
    if not promoted:
        return entries

    result = []
    for entry in entries:
        if id(entry) in promoted:
            continue
        ref = entry['body']
        if isinstance(ref, str) and ref in bodies_with_legacy:
            # Just like resolve_body_styles: an explicit name wins per property.
            merge_visual_style(bodies_with_legacy[ref], entry)
        else:
            result.append(entry)
    result.extend({'body': name, **appearance} for name, appearance in bodies_with_legacy.items())
    return validate_body_appearances(result)


def edit_body_appearances(entries, bodies, names, targets, color=_OMITTED, *, opacity=_OMITTED, swatch=None, finish=None):
    """Edit only specified properties; None clears an override."""
    indices = set(targets)
    if not indices:
        raise ValueError('Select at least one body.')
    if any(type(index) is not int or not 0 <= index < len(bodies) for index in indices):
        raise ValueError('A selected body no longer exists.')
    if color is not _OMITTED and color is not None:
        color = validate_appearance_color(color)
    if swatch is not None:
        if color is _OMITTED or color is None:
            raise ValueError('A linked appearance requires its current color.')
        swatch = validate_swatch_id(swatch)
    if finish is not None:
        if color is _OMITTED or color is None:
            raise ValueError('An appearance finish requires a color.')
        finish = validate_appearance_finish(finish)
    if opacity is not _OMITTED and opacity is not None:
        opacity = validate_body_opacity(opacity)
    if opacity == DEFAULT_BODY_OPACITY:
        opacity = None
    styles = resolve_body_styles(entries, bodies, names)
    replacements = []
    for index in sorted(indices):
        ref = solid_body_reference(bodies, names, index)
        if resolve_solid_body_reference(ref, bodies, names) != index:
            raise ValueError('The selected body does not have a unique identity.')
        previous = styles.get(index, {})
        for key, value in (('color', color), ('opacity', opacity)):
            if value is None:
                previous.pop(key, None)
            elif value is not _OMITTED:
                previous[key] = value
        if color is not _OMITTED:
            if finish is None:
                previous.pop('finish', None)
            else:
                previous['finish'] = finish
            if swatch is None:
                previous.pop('swatch', None)
            else:
                previous['swatch'] = swatch
        if previous:
            replacements.append({'body': ref, **previous})
    matched = {id(entry) for index, entry in _resolved_entries(entries, bodies, names) if index in indices}
    result = [entry for entry in entries if id(entry) not in matched] + replacements
    normalized = validate_body_appearances(result)
    # A no-op shouldn't mark the document dirty merely by reordering entries.
    if len(normalized) == len(entries) and all(entry in normalized for entry in entries):
        return deepcopy(entries)
    return normalized
