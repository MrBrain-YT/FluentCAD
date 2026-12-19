"""A revision-pinned drawing of a saved sheet development.

Archived drawing results are self-contained. Rebuilding an archive never reads
a source filename from it; a new revision is read only after an explicit pick.
"""
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import math
import re
from xml.etree import ElementTree as ET

import build123d as cad

from UI.model.derive_solid import derive_graph_digest
from UI.model.drawing_base_view import PAPER_HEIGHT, PAPER_MARGIN, PAPER_WIDTH, SCALES
from UI.model.drawing_svg import NS, _num, _point
from UI.model.external_component import read_source_bytes, validated_selection
from UI.model.sheet_flat_pattern import SHEET_FLAT_PATTERN_KIND, rectangle_corners, slot_profile


FLAT_DRAWING_KIND = 'drawing_flat_pattern'
MAX_OUTLINE_POINTS = 128
MAX_CUTOUTS = 64
MAX_GUIDES = 8
_MAX_COORDINATE = 1.e6
_TOLERANCE = 1.e-7


@dataclass(frozen=True)
class FlatDrawing:
    basename: str
    revision: str
    pattern_id: str
    scale: str
    outline: tuple
    outline_arcs: tuple
    circles: tuple
    rectangles: tuple
    slots: tuple
    guides: tuple
    centerline: bool
    extents: bool
    bounds: tuple

    @property
    def paper_factor(self):
        return SCALES[self.scale]

    def paper_point(self, point):
        left, right, bottom, top = self.bounds
        return ((point[0] - (left + right) / 2.) * self.paper_factor,
                (point[1] - (bottom + top) / 2.) * self.paper_factor)


@dataclass(frozen=True)
class FlatDrawingSource:
    basename: str
    revision: str
    graph_digest: str
    patterns: dict


def _scalar(value):
    if (type(value) not in (float, int) or not math.isfinite(value)
            or abs(value) > _MAX_COORDINATE):
        raise ValueError('Invalid flat drawing coordinate.')
    return float(value)


def _values(row, count):
    if not isinstance(row, (tuple, list)) or len(row) != count:
        raise ValueError('Invalid flat drawing coordinate record.')
    return tuple(_scalar(value) for value in row)


def _rows(rows, limit, parse):
    if not isinstance(rows, (tuple, list)) or len(rows) > limit:
        raise ValueError('The flat drawing has too many geometry records.')
    return tuple(parse(row) for row in rows)


def _point2(row):
    return _values(row, 2)


def _positive(row, count, indexes):
    values = _values(row, count)
    if any(values[i] <= _TOLERANCE for i in indexes):
        raise ValueError('A flat drawing cutout must have positive dimensions.')
    return values


def _guide(row):
    if (not isinstance(row, (tuple, list)) or len(row) != 4
            or row[0] not in ('positive', 'negative')):
        raise ValueError('Invalid flat drawing bend guide.')
    segments = tuple(_rows(points, 2, _point2) for points in row[1:])
    if any(len(segment) != 2 or math.dist(*segment) < _TOLERANCE for segment in segments):
        raise ValueError('A flat drawing bend guide must have two distinct endpoints.')
    return (row[0], *segments)


def _arcs(rows, outline):
    def one(row):
        if (not isinstance(row, (tuple, list)) or len(row) != 2 or type(row[0]) is not int
                or not 0 <= row[0] < len(outline)):
            raise ValueError('Invalid flat drawing arc index.')
        i, middle = row
        return i, _point2(middle)

    arcs = _rows(rows, len(outline), one)
    if len(dict(arcs)) != len(arcs):
        raise ValueError('A flat drawing segment cannot have multiple arcs.')
    return arcs


def _path_edges(points, arcs):
    for i, start in enumerate(points):
        end = points[(i + 1) % len(points)]
        if math.dist(start, end) <= _TOLERANCE:
            raise ValueError('The flat drawing contains a zero-length contour segment.')
        if i not in arcs:
            yield cad.Edge.make_line((*start, 0.), (*end, 0.))
        else:
            middle = arcs[i]
            area = ((middle[0] - start[0]) * (end[1] - start[1])
                    - (middle[1] - start[1]) * (end[0] - start[0]))
            if abs(area) <= _TOLERANCE ** 2:
                raise ValueError('The flat drawing contains a degenerate arc.')
            yield cad.Edge.make_three_point_arc((*start, 0.), (*middle, 0.), (*end, 0.))


def rebuild_flat_drawing(args):
    # The geometry is authored by the sheet feature, not by guessing topology
    # from a tessellated unfolded mesh. Reject invalid archive structures early.
    if set(args) != {'basename', 'revision', 'pattern_id', 'scale', 'geometry', 'centerline', 'extents'}:
        raise ValueError('Invalid saved flat drawing settings.')
    basename, revision, pattern_id, scale = (args[key] for key in ('basename', 'revision', 'pattern_id', 'scale'))
    if (not isinstance(basename, str) or not 6 <= len(basename) <= 255
            or not basename.casefold().endswith('.fcad')
            or any(ord(char) < 32 or char in '/\\:' for char in basename)
            or not isinstance(revision, str) or re.fullmatch('[a-f0-9]{64}', revision) is None
            or not isinstance(pattern_id, str) or not 1 <= len(pattern_id) <= 128
            or not isinstance(scale, str) or scale not in SCALES
            or type(args['centerline']) is not bool or type(args['extents']) is not bool):
        raise ValueError('Invalid flat drawing source or display settings.')
    data = args['geometry']
    if not isinstance(data, dict) or set(data) != {'outline', 'arcs', 'circles', 'rectangles', 'slots', 'guides'}:
        raise ValueError('Invalid flat drawing contour data.')
    outline = _rows(data['outline'], MAX_OUTLINE_POINTS, _point2)
    if len(outline) < 3 or len(set(outline)) != len(outline):
        raise ValueError('The flat drawing needs a closed outline without repeated vertices.')
    arcs = _arcs(data['arcs'], outline)
    circles = _rows(data['circles'], MAX_CUTOUTS, lambda row: _positive(row, 3, (2,)))
    rectangles = _rows(data['rectangles'], MAX_CUTOUTS, lambda row: _positive(row, 5, (2, 3)))
    slots = _rows(data['slots'], MAX_CUTOUTS, lambda row: _positive(row, 5, (2, 3)))
    guides = _rows(data['guides'], MAX_GUIDES, _guide)
    if (len(circles) + len(rectangles) + len(slots) > MAX_CUTOUTS
            or not guides or any(length <= width + _TOLERANCE for _, _, length, width, _ in slots)):
        raise ValueError('Invalid number of flat drawing cutouts or bend guides.')

    outline_edges = tuple(_path_edges(outline, dict(arcs)))
    bbox = cad.Compound(children=outline_edges).bounding_box()
    left, right, bottom, top = bbox.min.X, bbox.max.X, bbox.min.Y, bbox.max.Y
    available = PAPER_WIDTH - 2 * PAPER_MARGIN, PAPER_HEIGHT - 2 * PAPER_MARGIN
    for span, limit in zip((right-left, top-bottom), available, strict=True):
        if span <= _TOLERANCE or span * SCALES[scale] > limit + _TOLERANCE:
            raise ValueError('The flat pattern does not fit the usable A4 sheet at this scale.')

    def on_paper(points):
        for x, y in points:
            if (abs(x - (left + right) / 2.) * SCALES[scale] > available[0] / 2. + _TOLERANCE
                    or abs(y - (bottom + top) / 2.) * SCALES[scale] > available[1] / 2. + _TOLERANCE):
                raise ValueError('Flat drawing guides or cutouts fall outside the usable A4 sheet.')

    for x, y, radius in circles:
        on_paper(((x-radius, y-radius), (x+radius, y+radius)))
    for rectangle in rectangles:
        on_paper(rectangle_corners(*rectangle))
    for slot in slots:
        points, curved = slot_profile(*slot)
        box = cad.Compound(children=tuple(_path_edges(points, curved))).bounding_box()
        on_paper(((box.min.X, box.min.Y), (box.max.X, box.max.Y)))
    for _, *segments in guides:
        on_paper(point for segment in segments for point in segment)
    return FlatDrawing(basename, revision, pattern_id, scale, outline, arcs, circles, rectangles, slots, guides,
                       args['centerline'], args['extents'], (left, right, bottom, top))


def flat_drawing_arguments(source, identity, scale, *, guides=None):
    if identity not in source.patterns:
        raise ValueError('The selected saved Flat Pattern is missing from this revision.')
    step, pattern = source.patterns[identity]
    if guides is None:
        guides = step.parameters['centerline'], step.parameters['extents']
    return {
        'basename': source.basename, 'revision': source.revision, 'pattern_id': identity, 'scale': scale,
        'centerline': guides[0], 'extents': guides[1],
        'geometry': {
            'outline': [list(point) for point in pattern.outline],
            'arcs': [[i, list(point)] for i, point in pattern.outline_arcs],
            'circles': [list(row) for row in pattern.holes],
            'rectangles': [list(row) for row in pattern.rectangles],
            'slots': [list(row) for row in pattern.slots],
            'guides': [[g.direction, *[[list(point) for point in seg]
                                       for seg in (g.start, g.center, g.end)]] for g in pattern.bend_guides],
        },
    }


def read_flat_drawing_source(filename, destination=None):
    """Read the selected file once, retaining the exact revision and pattern IDs."""
    from UI.model.feature_graph import FeatureGraph
    from UI.model.snapshot import _snapshot_archive

    selected = validated_selection(filename, destination)
    data = read_source_bytes(selected)
    with _snapshot_archive(BytesIO(data)) as (manifest, _, archive):
        graph_data = manifest.get('feature_graph')
        if (not isinstance(graph_data, dict) or manifest.get('has_current', True) is not True
                or 'current.brep' not in archive.namelist() or manifest.get('sketch_draft')):
            raise ValueError('Choose a saved parametric sheet design, not another drawing.')
        graph = FeatureGraph.from_data(graph_data)
    if graph.latest_solid is None or any(step.kind == FLAT_DRAWING_KIND for step in graph.features):
        raise ValueError('Choose a saved parametric sheet design, not another drawing.')
    patterns = {
        step.id: (step, graph.results[step.id])
        for step in graph.features
        if step.kind == SHEET_FLAT_PATTERN_KIND and not step.suppressed and step.id in graph.results
    }
    if not patterns or len(patterns) > 16:
        raise ValueError('The design must contain one to 16 active saved Flat Patterns.')
    return FlatDrawingSource(selected.name, sha256(data).hexdigest(), derive_graph_digest(graph), patterns)


def flat_drawing_svg(sheet):
    """Render a reversible flat-pattern view without reinterpreting manufacturing DXF."""
    if not isinstance(sheet, FlatDrawing):
        raise ValueError('Choose an active flat drawing.')
    root = ET.Element('svg', xmlns=NS['s'], width='297mm', height='210mm', viewBox='0 0 297 210')
    view = ET.SubElement(root, 'g', id='flat-pattern-view', transform='translate(148.5 105) scale(1 -1)',
                         fill='none', stroke='#20252d', **{'stroke-width': '.35', 'data-scale': sheet.scale})
    outline = ET.SubElement(view, 'g', id='flat-outline')
    cutouts = ET.SubElement(view, 'g', id='flat-cutouts')
    center = ET.SubElement(view, 'g', id='flat-bend-centers', stroke='#315b85',
                           **{'stroke-width': '.25', 'stroke-dasharray': '3 1'})
    extents = ET.SubElement(view, 'g', id='flat-bend-extents', stroke='#315b85',
                            **{'stroke-width': '.22', 'stroke-dasharray': '1 1'})

    def line(group, a, b):
        ET.SubElement(group, 'path', d=f'M {_point(sheet.paper_point(a))} L {_point(sheet.paper_point(b))}')

    def path(group, points, arcs):
        segments = [f'M {_point(sheet.paper_point(points[0]))}']
        for i, edge in enumerate(_path_edges(points, arcs)):
            a = points[i]
            b = points[(i + 1) % len(points)]
            dest = _point(sheet.paper_point(b))
            if i in arcs:
                middle = arcs[i]
                radius = edge.radius
                large = int(edge.length > math.pi * radius + _TOLERANCE)
                signed = ((middle[0] - a[0]) * (b[1] - a[1])
                          - (middle[1] - a[1]) * (b[0] - a[0]))
                r = _num(radius * sheet.paper_factor)
                segments.append(f'A {r} {r} 0 {large} {int(signed > 0)} {dest}')
            else:
                segments.append(f'L {dest}')
        ET.SubElement(group, 'path', d=' '.join((*segments, 'Z')))

    path(outline, sheet.outline, dict(sheet.outline_arcs))
    for x, y, r in sheet.circles:
        cx, cy = sheet.paper_point((x, y))
        ET.SubElement(cutouts, 'circle', cx=_num(cx), cy=_num(cy), r=_num(r * sheet.paper_factor))
    for rectangle in sheet.rectangles:
        path(cutouts, rectangle_corners(*rectangle), {})
    for slot in sheet.slots:
        path(cutouts, *slot_profile(*slot))
    for direction, start, middle, end in sheet.guides:
        if sheet.centerline:
            group = ET.SubElement(center, 'g', **{'data-direction': direction})
            line(group, *middle)
        if sheet.extents:
            line(extents, *start)
            line(extents, *end)
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)
