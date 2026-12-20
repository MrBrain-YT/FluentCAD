"""Saved visual-style and hybrid-projection choices for each CAD viewport."""

from copy import deepcopy

from UI.model.display_styles import DISPLAY_MODES
from UI.model.viewport_layout import validate_pane_grids, viewport_panes


_PANES = tuple(pane.key for pane in viewport_panes('quad'))


def validate_pane_display(styles, hybrid):
    if (not isinstance(styles, dict) or set(styles) - set(_PANES)
            or any(not isinstance(value, str) or value not in DISPLAY_MODES for value in styles.values())):
        raise ValueError('Invalid visual styles for multiple views.')
    if (not isinstance(hybrid, list) or len(hybrid) > len(_PANES)
            or any(not isinstance(key, str) or key not in _PANES for key in hybrid)
            or len(set(hybrid)) != len(hybrid)):
        raise ValueError('Invalid camera modes for multiple views.')
    return ({key: styles[key] for key in _PANES if key in styles},
            [key for key in _PANES if key in hybrid])


class ViewportDisplayState:
    """Old projects inherit their shared style/projection at the first split."""

    def __init__(self):
        self.styles = {}
        self.hybrid = set()
        self.grids = {}

    def initialize(self, fallback_style, use_hybrid):
        if not self.styles:
            self.styles = dict.fromkeys(_PANES, fallback_style)
            self.hybrid = set(_PANES) if use_hybrid else set()

    def set(self, slot, style, use_hybrid):
        if slot not in _PANES or style not in DISPLAY_MODES:
            raise ValueError('Invalid active pane display.')
        self.styles[slot] = style
        if use_hybrid:
            self.hybrid.add(slot)
        else:
            self.hybrid.discard(slot)

    def style(self, slot, fallback_style):
        return self.styles.get(slot, fallback_style)

    def uses_hybrid(self, slot):
        return slot in self.hybrid

    def grid(self, slot):
        return deepcopy(self.grids.get(slot))

    def set_grid(self, slot, visible, settings):
        self.grids.update(validate_pane_grids({slot: {'visible': visible, 'settings': settings}}))

    def clear_grid(self, slot):
        return self.grids.pop(slot, None) is not None

    def snapshot(self):
        value = {'styles': {key: self.styles[key] for key in _PANES if key in self.styles},
                 'hybrid': [key for key in _PANES if key in self.hybrid]}
        if self.grids:
            value['pane_grids'] = deepcopy(self.grids)
        return value

    def restore(self, settings, fallback_style, use_hybrid):
        self.styles = {}
        self.hybrid = set()
        self.grids = {}
        self.initialize(fallback_style, use_hybrid)
        if 'styles' in settings:
            self.styles.update(settings['styles'])
        if 'hybrid' in settings:
            self.hybrid = set(settings['hybrid'])
        self.grids = validate_pane_grids(settings.get('pane_grids', {}))

    def clear(self):
        self.styles.clear()
        self.hybrid.clear()
        self.grids.clear()
