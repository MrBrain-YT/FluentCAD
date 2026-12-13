"""Font-native glyph groups for advanced sketch text placement.

The legacy text builder remains the source of old documents without advanced
layout. Extra spacing moves complete CAD glyphs, including counters and dots;
it never tessellates, stretches, or recreates their curves.
"""
from dataclasses import dataclass
import math
import unicodedata

import build123d as cad
from OCP.Font import Font_FA_Bold, Font_FA_BoldItalic, Font_FA_Italic, Font_FA_Regular
from OCP.NCollection import NCollection_Utf8String
from OCP.StdPrs import StdPrs_BRepFont


_FONT_STYLES = {
    'regular': Font_FA_Regular,
    'bold': Font_FA_Bold,
    'italic': Font_FA_Italic,
    'bold_italic': Font_FA_BoldItalic,
}
_MAX_GLYPHS = 256
_MAX_ROWS = 16
_TOLERANCE = 1.e-7


@dataclass(frozen=True)
class Ink:
    x: float
    shape: cad.Compound
    left: float
    right: float
    bottom: float
    top: float


@dataclass(frozen=True)
class GlyphRow:
    glyphs: tuple

    @property
    def left(self):
        return min(glyph.left + glyph.x for glyph in self.glyphs)

    @property
    def right(self):
        return max(glyph.right + glyph.x for glyph in self.glyphs)

    @property
    def width(self):
        return self.right - self.left

    @property
    def bottom(self):
        return min(glyph.bottom for glyph in self.glyphs)

    @property
    def top(self):
        return max(glyph.top for glyph in self.glyphs)


class GlyphLayout:
    def __init__(self, family, height, style='regular'):
        if (not isinstance(style, str) or style not in _FONT_STYLES or not isinstance(family, str) or not family.strip()
                or len(family) > 128 or not math.isfinite(height) or not .001 <= height <= 100_000.):
            raise ValueError('Choose a system font, a supported style, and a positive text height.')
        self.font = StdPrs_BRepFont(NCollection_Utf8String(family), _FONT_STYLES[style], float(height))
        self.line_spacing = self.font.LineSpacing()
        if not math.isfinite(self.line_spacing) or self.line_spacing <= _TOLERANCE:
            raise ValueError('The selected font cannot provide valid text spacing.')
        self.glyphs = {}

    def _outline(self, char):
        if char in self.glyphs:
            return self.glyphs[char]
        topological = self.font.RenderGlyph(char)
        if topological.IsNull():
            if char.isspace():
                self.glyphs[char] = None
                return None
            raise ValueError(f'The selected font has no closed outline for “{char}”.')
        glyph = cad.Compound(topological)
        if not glyph.faces() or not glyph.is_valid:
            raise ValueError(f'The selected font has an invalid outline for “{char}”.')
        bounds = glyph.bounding_box()
        record = glyph, bounds.min.X, bounds.max.X, bounds.min.Y, bounds.max.Y
        self.glyphs[char] = record
        return record

    @staticmethod
    def normalize(content):
        if not isinstance(content, str):
            raise ValueError('Enter sketch text.')
        content = unicodedata.normalize('NFC', content.replace('\r\n', '\n').replace('\r', '\n'))
        if not content.strip() or len(content) > _MAX_GLYPHS or content.count('\n') + 1 > _MAX_ROWS:
            raise ValueError('Enter up to 256 characters on at most 16 lines.')
        # RenderGlyph follows exact individual font contours, not a shaping
        # engine for contextual forms or combining runs. Refuse those layouts
        # instead of presenting the wrong manufactured geometry.
        if any((unicodedata.category(char).startswith(('C', 'M'))
                or unicodedata.bidirectional(char) in ('AL', 'R', 'RLE', 'RLO', 'RLI', 'AN'))
               for char in content if char != '\n'):
            raise ValueError('Advanced layout requires left-to-right text with individually shaped glyphs.')
        return content

    def rows(self, content, spacing=0.):
        if not math.isfinite(spacing) or not 0. <= spacing <= 400.:
            raise ValueError('Character spacing must be between 0 and 400 percent.')
        return tuple(self.row(line, spacing) for line in self.normalize(content).split('\n'))

    def row(self, line, spacing=0.):
        x = extra = 0.
        previous_right = None
        ink = []
        for i, char in enumerate(line):
            data = self._outline(char)
            if data is not None:
                geometry, left, right, bottom, top = data
                if previous_right is not None:
                    # Scale the font's inter-ink gap, not the advance occupied
                    # by the glyph body. Preserve intentional negative kerning.
                    extra += max(0., x + left - previous_right) * spacing / 100.
                ink.append(Ink(x + extra, geometry, left, right, bottom, top))
                previous_right = x + right
            following = line[i + 1] if i + 1 < len(line) else '\0'
            advance = self.font.AdvanceX(char, following)
            if not math.isfinite(advance) or advance < 0:
                raise ValueError('The selected font has an invalid character advance.')
            x += advance
        return GlyphRow(tuple(ink))


def planar_glyph_rows(layout, content, *, spacing=0., line_height=100., horizontal='center'):
    """Build rows with per-line ink alignment and a shared baseline interval."""
    if horizontal not in ('left', 'center', 'right'):
        raise ValueError('Choose Left, Center, or Right for horizontal text alignment.')
    if not math.isfinite(line_height) or not 50. <= line_height <= 400.:
        raise ValueError('Line spacing must be between 50 and 400 percent.')
    rows = layout.rows(content, spacing)
    width = max(row.width for row in rows if row.glyphs)
    interval = layout.line_spacing * line_height / 100.
    shapes = []
    for i, row in enumerate(rows):
        if not row.glyphs:
            continue
        left = {'left': 0., 'center': (width - row.width) / 2., 'right': width - row.width}[horizontal]
        shapes.extend(glyph.shape.translate((glyph.x + left - row.left, -i * interval, 0.))
                      for glyph in row.glyphs)
    return cad.Compound(shapes)


def _path_starts(row, length, alignment, fraction, fit, closed, flipped):
    if row.width > length + _TOLERANCE:
        raise ValueError('Text is longer than the selected curve at its current height.')
    remaining = max(0., length - row.width)
    glyphs = row.glyphs[::-1] if flipped else row.glyphs
    if fit and len(glyphs) > 1:
        gap = remaining / (len(glyphs) if closed else len(glyphs) - 1)
        offset = (fraction * length + gap / 2.) if closed else 0.
    else:
        gap = 0.
        if fit:  # an isolated glyph keeps its natural shape and centers
            offset = remaining / 2. + (fraction * length if closed else 0.)
        else:
            offset = {'left': fraction * (length if closed else remaining),
                      'center': remaining / 2. + (fraction * length if closed else 0.),
                      'right': remaining + (fraction * length if closed else 0.)}[alignment]
    for i, glyph in enumerate(glyphs):
        middle = glyph.x + (glyph.left + glyph.right) / 2.
        distance = row.right - middle if flipped else middle - row.left
        yield glyph, offset + distance + i * gap


def _validate_glyph_separation(shapes):
    ordered = sorted(((shape.bounding_box(), shape) for shape in shapes), key=lambda item: item[0].min.X)
    for i, (bounds, shape) in enumerate(ordered):
        for other, next_shape in ordered[i + 1:]:
            if other.min.X >= bounds.max.X - _TOLERANCE:
                break
            if (other.min.Y >= bounds.max.Y - _TOLERANCE or other.max.Y <= bounds.min.Y + _TOLERANCE):
                continue
            overlap = shape.intersect(next_shape)
            faces = overlap if isinstance(overlap, list) else overlap.faces() if overlap else ()
            if sum(item.area for item in faces if isinstance(item, cad.Face)) > 1.e-8:
                raise ValueError('Glyph outlines overlap along this curve. Use a longer path or smaller text.')


def path_glyph_row(layout, content, path, *, spacing=0., alignment='left', fraction=0.,
                   fit=False, side='above', reverse=False, flip_horizontal=False, flip_vertical=False,
                   angle_offset=0.):
    """Place intact glyphs at arc-length stations using the curve's local tangent."""
    if (alignment not in ('left', 'center', 'right') or side not in ('above', 'below')
            or not math.isfinite(fraction) or not 0. <= fraction <= 1.
            or not math.isfinite(angle_offset) or abs(angle_offset) > 360.
            or any(type(flag) is not bool for flag in (fit, reverse, flip_horizontal, flip_vertical))):
        raise ValueError('Choose valid placement, orientation, and position options for the text path.')
    rows = layout.rows(content, spacing)
    if len(rows) != 1:
        raise ValueError('Text on Path supports one line.')
    row = rows[0]
    length = path.length
    if not math.isfinite(length) or length <= _TOLERANCE:
        raise ValueError('Choose a nonzero sketch curve for the text path.')
    path = path.reversed() if reverse else path
    low, high = (-row.top, -row.bottom) if flip_vertical else (row.bottom, row.top)
    shift_y = -low if side == 'above' else -high
    shapes = []
    for glyph, station in _path_starts(row, length, alignment, fraction, fit, path.is_closed, flip_horizontal):
        parameter = (station % length) / length if path.is_closed else min(1., max(0., station / length))
        anchor = path.position_at(parameter)
        tangent = path.tangent_at(parameter)
        if abs(tangent.Z) > 1.e-6:
            raise ValueError('Text on Path requires a curve in the sketch plane.')
        angle = math.degrees(math.atan2(tangent.Y, tangent.X)) + angle_offset
        shape = glyph.shape.translate((-(glyph.left + glyph.right) / 2., 0., 0.))
        if flip_horizontal:
            shape = shape.mirror(cad.Plane.YZ)
        if flip_vertical:
            shape = shape.mirror(cad.Plane.XZ)
        shapes.append(shape.translate((0., shift_y, 0.)).rotate(cad.Axis.Z, angle).translate(anchor))
    _validate_glyph_separation(shapes)
    return cad.Compound(shapes)



COMMON_TEXT_LAYOUT = {'style', 'character_spacing', 'flip_horizontal', 'flip_vertical', 'substitute_parameters'}
PLANAR_TEXT_LAYOUT = {'line_height'}
PATH_TEXT_LAYOUT = {'fit', 'side', 'reverse', 'alignment'}


def build_advanced_sketch_text(entity, number, path=None, *, content=None):
    raw = entity.get('text_layout')
    fields = COMMON_TEXT_LAYOUT | (PATH_TEXT_LAYOUT if path is not None else PLANAR_TEXT_LAYOUT)
    if not isinstance(raw, dict) or raw.keys() - fields:
        raise ValueError('Invalid advanced text layout settings.')
    layout = GlyphLayout(entity.get('font', 'Arial'), number(entity.get('size', 5.)), raw.get('style', 'regular'))
    if content is None:
        from UI.model.sketch_text_parameters import resolve_sketch_text
        content = resolve_sketch_text(entity['text'], raw, number)
    text, angle = content, number(entity.get('rotation', 0.))
    spacing = number(raw.get('character_spacing', 0.))
    horizontal, vertical = (raw.get(key, False) for key in ('flip_horizontal', 'flip_vertical'))
    if type(horizontal) is not bool or type(vertical) is not bool:
        raise ValueError('Text flip options must be true or false.')
    if path is not None:
        return path_glyph_row(layout, text, path, spacing=spacing, alignment=raw.get('alignment', 'left'),
                              fraction=number(entity.get('path_position', 0.)), fit=raw.get('fit', False),
                              side=raw.get('side', 'above'), reverse=raw.get('reverse', False),
                              flip_horizontal=horizontal, flip_vertical=vertical, angle_offset=angle)
    from UI.model.sketch_text_frame import text_frame_alignment

    row_alignment, _ = text_frame_alignment(entity.get('frame_alignment', {}))
    shape = planar_glyph_rows(layout, text, spacing=spacing, line_height=number(raw.get('line_height', 100.)),
                              horizontal=row_alignment)
    bounds = shape.bounding_box()
    center = (bounds.min + bounds.max) / 2.
    shape = shape.translate(-center)
    if horizontal:
        shape = shape.mirror(cad.Plane.YZ)
    if vertical:
        shape = shape.mirror(cad.Plane.XZ)
    return shape.rotate(cad.Axis.Z, angle) if angle else shape


def has_advanced_sketch_text_manifest(manifest):
    from UI.model.snapshot import _snapshot_graph_records

    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for feature in graph['features']:
            if not isinstance(feature, dict) or feature.get('kind') != 'planar_sketch':
                continue
            params = feature.get('parameters')
            entities = params.get('entities') if isinstance(params, dict) else None
            if isinstance(entities, list) and any(isinstance(entity, dict)
                    and entity.get('type') == 'text' and 'text_layout' in entity for entity in entities):
                return True
    return False
