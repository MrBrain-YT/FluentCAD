"""Bitmap artwork for commands, independent of the current working directory."""

from functools import lru_cache
from pathlib import Path

from PySide6 import QtCore, QtGui

from UI.main.interface_glyphs import ALIASES, CHROME_ALIASES


_DIRECTORY = Path(__file__).resolve().parents[1] / 'images' / 'tools'
# Timeline feature kinds can come from external documents. Only look up known
# resource names, never interpret a feature kind as a path.
_IMAGES = {path.stem: path for path in _DIRECTORY.glob('*.png')}


def _key(kind):
    if not isinstance(kind, str):
        return 'base_feature'
    name = ALIASES.get(kind, kind)
    if name in _IMAGES:
        return name
    if 'ui_' + name in _IMAGES:
        return 'ui_' + name
    return 'base_feature'


@lru_cache(maxsize=640)
def _load(name, ink, light_strokes=False):
    image = QtGui.QImage(str(_IMAGES[name])).convertToFormat(QtGui.QImage.Format_ARGB32_Premultiplied)
    if image.isNull():
        raise ValueError(f'Cannot decode tool image {name}.png')
    if light_strokes:
        space = QtGui.QColorSpace
        image.setColorSpace(space(space.NamedColorSpace.SRgbLinear))
        image.convertToColorSpace(space(space.NamedColorSpace.SRgb))
    if ink is not None:
        mask = image.convertToFormat(QtGui.QImage.Format_Alpha8)
        image.fill(QtGui.QColor(ink, ink, ink))
        image.setAlphaChannel(mask)

    # Pad the cropped artwork to a square, keeping the geometry undistorted
    # when Qt switches between a menu, a large toolbar and a HiDPI monitor.
    side = max(image.width(), image.height())
    image = image.copy((image.width() - side) // 2, (image.height() - side) // 2, side, side)
    icon = QtGui.QIcon()
    for size in (16, 19, 24, 28, 32, 40, 48, 64, 96):
        scaled = image.scaled(size, size, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
        icon.addPixmap(QtGui.QPixmap.fromImage(scaled))
    return icon


# Fine strokes need a lighter tone curve on dark toolbars. Opaque shaded faces
# are left alone so their contrast with cut edges is preserved.
_LINE_ART = frozenset("""
    line curve ellipse_arc center_arc tangent_arc spline fit_spline control_point_spline
    midpoint_line nurbs point trim extend break construction blend point_extended_edges
    point_extended_arc point_two_edges point_edge_plane axis_two_points user_coordinate_system
    joint_origin axis_normal_through_point circular_pattern
    move_between_points move_absolute_position move_linear inspect select clear_selection
    check_model_geometry compute_all undo redo repeat finish
""".split())


class _LineIcon(QtGui.QIconEngine):
    """Select a cached PNG variant at display time, also for existing actions."""

    def __init__(self, name):
        super().__init__()
        self.name = name

    def clone(self):
        return _LineIcon(self.name)

    def _variant(self):
        palette = QtGui.QGuiApplication.palette()
        dark = palette.window().color().lightness() < 128
        if self.name.startswith('ui_'):
            return _load(self.name, 191 if dark else 77)
        return _load(self.name, None, dark)

    def paint(self, painter, rect, mode, state):
        self._variant().paint(painter, rect, QtCore.Qt.AlignCenter, mode, state)

    def pixmap(self, size, mode, state):
        return self._variant().pixmap(size, mode, state)

    def scaledPixmap(self, size, mode, state, scale):
        return self._variant().pixmap(size, scale, mode, state)

    def availableSizes(self, mode, state):
        return self._variant().availableSizes(mode, state)


@lru_cache(maxsize=256)
def _line_icon(name):
    return QtGui.QIcon(_LineIcon(name))


def tool_icon(kind):
    """Use the same artwork for a command on every toolbar and in lists."""
    name = _key(kind)
    if name in _LINE_ART or name.startswith(('constraint_', 'dimension', 'ui_')):
        return QtGui.QIcon(_line_icon(name))
    return QtGui.QIcon(_load(name, None))


def chrome_icon(kind, palette):
    """Tint the PNG silhouette to follow the current window palette."""
    name = 'ui_' + CHROME_ALIASES.get(kind, kind)
    if name not in _IMAGES:
        name = _key(kind)
    ink = QtGui.qGray(palette.color(QtGui.QPalette.ColorRole.WindowText).rgb())
    return QtGui.QIcon(_load(name, ink))
