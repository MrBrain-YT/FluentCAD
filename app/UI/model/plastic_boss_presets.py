"""Small machine-local Screw Boss presets. Native feature data stays independent."""
import json
import math
import unicodedata

KEY = 'plastic/screw_boss_presets'
MAX_PRESETS = 40
KEYS = ('outer_diameter', 'height', 'bore_diameter', 'bore_depth')
FIELDS = {
    'none': KEYS[:2],
    'through': KEYS[:3],
    'blind': KEYS,
}


def normalize_presets(rows):
    if not isinstance(rows, (list, tuple)) or len(rows) > MAX_PRESETS:
        raise ValueError('Save at most 40 Screw Boss presets.')
    names, result = set(), []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('Invalid Screw Boss preset.')
        raw_name = row.get('name')
        mode = row.get('bore_mode')
        if not isinstance(raw_name, str) or not isinstance(mode, str) or mode not in FIELDS:
            raise ValueError('Invalid Screw Boss preset.')
        name = unicodedata.normalize('NFC', raw_name.strip())
        fields = FIELDS[mode]
        if (not 1 <= len(name) <= 64
                or any(unicodedata.category(char).startswith('C') for char in name)):
            raise ValueError('Enter a preset name of 1 to 64 characters.')
        if name.casefold() in names:
            raise ValueError('Screw Boss preset names must be distinct.')
        if set(row) != {'name', 'bore_mode', *fields}:
            raise ValueError('Invalid Screw Boss preset.')
        values = {key: row[key] for key in fields}
        if any(type(value) not in (int, float) or not .001 <= value <= 1e6
               or not math.isfinite(value) for value in values.values()):
            raise ValueError('Preset dimensions must be between 0.001 and 1,000,000 mm.')
        if mode != 'none' and values['outer_diameter'] - values['bore_diameter'] <= 2e-6:
            raise ValueError('The bore diameter must be smaller than the outer diameter.')
        names.add(name.casefold())
        result.append({'name': name, 'bore_mode': mode, **values})
    return tuple(result)


def decode_presets(raw):
    if not isinstance(raw, str) or len(raw) > 24_000:
        raise ValueError('Invalid Screw Boss preset preferences.')
    try:
        return normalize_presets(json.loads(raw))
    except (ValueError, RecursionError) as exc:
        raise ValueError('Invalid Screw Boss preset preferences.') from exc


def encode_presets(rows):
    return json.dumps(normalize_presets(rows), ensure_ascii=False, separators=(',', ':'), allow_nan=False)
