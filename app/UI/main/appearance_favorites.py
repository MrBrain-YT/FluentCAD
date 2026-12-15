"""Local color favorites. Project assignments never point to preferences."""
import json

from PySide6 import QtCore

from UI.model.appearance_palette import swatch_name_key, validate_swatch_name
from UI.model.body_appearance import validate_appearance_color

FAVORITES_KEY = 'appearance/favoriteColorsV1'
MAX_FAVORITES = 64
_MAX_PAYLOAD = 32768


def validate_favorites(entries):
    if not isinstance(entries, list) or len(entries) > MAX_FAVORITES:
        raise ValueError('The appearance favorites list is invalid or full.')
    result, seen = [], set()
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {'name', 'color'}:
            raise ValueError('Invalid favorite appearance.')
        name = validate_swatch_name(entry['name'])
        color = validate_appearance_color(entry['color'])
        key = favorite_key(name, color)
        if key in seen:
            raise ValueError('That color is already in Favorites.')
        seen.add(key)
        result.append({'name': name, 'color': color})
    return result


def favorite_key(name, color):
    return swatch_name_key(name), color


class AppearanceFavorites:
    def __init__(self, settings):
        self.settings = settings

    @property
    def available(self):
        return self.settings is not None

    def load(self):
        if not self.available:
            return []
        payload = self.settings.value(FAVORITES_KEY, '')
        if not isinstance(payload, str) or not 0 < len(payload) <= _MAX_PAYLOAD:
            return []
        try:
            return validate_favorites(json.loads(payload))
        except (ValueError, RecursionError):
            return []

    def update(self, name, color, *, remove=False):
        if not self.available:
            raise ValueError('Appearance favorites are not available.')
        name = validate_swatch_name(name)
        color = validate_appearance_color(color)
        current = self.load()
        key = favorite_key(name, color)
        if remove:
            updated = [entry for entry in current if favorite_key(entry['name'], entry['color']) != key]
        elif any(favorite_key(entry['name'], entry['color']) == key for entry in current):
            return current
        else:
            updated = validate_favorites([*current, {'name': name, 'color': color}])
        self.settings.setValue(FAVORITES_KEY, json.dumps(updated, ensure_ascii=False))
        self.settings.sync()
        if self.settings.status() != QtCore.QSettings.Status.NoError:
            raise ValueError('Could not save appearance favorites.')
        return updated
