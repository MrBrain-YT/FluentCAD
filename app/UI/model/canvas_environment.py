"""Portable environment presets for the modeling canvas, not UI themes."""
from dataclasses import dataclass


@dataclass(frozen=True)
class CanvasEnvironment:
    title: str
    bottom: str
    top: str
    key: float
    warmth: float
    fill_ratio: float
    elevation: float
    azimuth: float


ENVIRONMENTS = {
    # "theme" restores the application's existing background and light rig.
    'theme': None,
    'photo_booth': CanvasEnvironment('Photo Booth', '#e4e6e9', '#fbfcfc', .95, .53, 2.7, 42., -32.),
    'river_rubicon': CanvasEnvironment('River Rubicon', '#434950', '#8a8b88', .83, .55, 3.8, 36., -38.),
    'dark_sky': CanvasEnvironment('Dark Sky', '#182231', '#37506c', .86, .38, 4.1, 49., -29.),
    'infinity_pool': CanvasEnvironment('Infinity Pool', '#739bac', '#b5d9de', .92, .42, 3.2, 39., -31.),
    'grey_room': CanvasEnvironment('Grey Room', '#a8a9ab', '#dcdddf', .9, .50, 3.0, 40., -34.),
    'tranquility_blue': CanvasEnvironment('Tranquility Blue', '#8ba3bb', '#d2e0eb', .87, .43, 3.3, 37., -30.),
}


def validate_canvas_environment(key):
    if not isinstance(key, str) or key not in ENVIRONMENTS:
        raise ValueError('Invalid canvas environment.')
    return key


def environment_label(key):
    preset = ENVIRONMENTS[validate_canvas_environment(key)]
    return 'Theme' if preset is None else preset.title
