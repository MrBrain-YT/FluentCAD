"""Stable project IDs and graphics preference labels for viewport styles."""
from dataclasses import dataclass


@dataclass(frozen=True)
class DisplayStyle:
    label: str
    faces: bool
    visible_edges: bool = False
    hidden_edges: bool = False
    depth_mask: bool = False
    translucent: bool = False


DISPLAY_STYLES = {
    'shaded': DisplayStyle('Shaded', faces=True),
    'edges': DisplayStyle('Shaded with Visible Edges Only', faces=True, visible_edges=True),
    'shaded_hidden': DisplayStyle('Shaded with Hidden Edges', faces=True, visible_edges=True, hidden_edges=True),
    'wireframe': DisplayStyle('Wireframe', faces=False, visible_edges=True),
    'hidden': DisplayStyle('Wireframe with Visible Edges Only', faces=False, visible_edges=True, depth_mask=True),
    'wireframe_hidden': DisplayStyle('Wireframe with Hidden Edges', faces=False, visible_edges=True, hidden_edges=True,
                                    depth_mask=True),
    'xray': DisplayStyle('Transparent', faces=True, translucent=True),
}
DISPLAY_MODES = tuple(DISPLAY_STYLES)
DISPLAY_LABELS = {key: style.label for key, style in DISPLAY_STYLES.items()}
DEFAULT_EDGE_STRENGTH = 50
LEGACY_LABELS = {
    'Shaded with edges': DISPLAY_LABELS['edges'],
    'Hidden line removal': DISPLAY_LABELS['hidden'],
}


def display_label(value):
    """Normalize old application settings without altering document style IDs."""
    normalized = LEGACY_LABELS.get(value, value) if isinstance(value, str) else None
    return normalized if normalized in DISPLAY_LABELS.values() else DISPLAY_LABELS['shaded']


def style_key(label):
    label = display_label(label)
    return next(key for key, text in DISPLAY_LABELS.items() if text == label)


def validate_hidden_edges(value):
    if type(value) is not int or not 0 <= value <= 100:
        raise ValueError('Hidden edge dimming must be a whole percentage from 0 to 100.')
    return value
