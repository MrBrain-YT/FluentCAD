"""A4 vector output from exact line and circle/arc drawing edges."""
import math
from pathlib import Path
from tempfile import NamedTemporaryFile
from xml.etree import ElementTree as ET

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.drawing_base_view import DrawingBaseView, PAPER_HEIGHT, PAPER_MARGIN, PAPER_WIDTH, SCALES, view_bounds
from UI.model.drawing_detail_view import DetailDrawingView
from UI.model.drawing_dimensions import (DrawingOverallDimensions, FONT_HEIGHT, check_overall_dimension_clearance)
from UI.model.drawing_projected_view import DrawingProjectedView
from UI.model.drawing_section_view import AssociatedSectionView

NS = {'s': 'http://www.w3.org/2000/svg'}


def _num(value):
    if not math.isfinite(value):
        raise ValueError('The drawing contains a nonfinite SVG coordinate.')
    return format(value, '.12g')


def _point(value):
    return ' '.join(_num(item) for item in value)


def _edge(layer, edge, view):
    a, b, c, d = view.bounds
    scale = SCALES[view.scale]

    def convert(point):
        return ((point.X - (a + b) / 2) * scale, (point.Y - (c + d) / 2) * scale)

    p = convert(edge.position_at(0.))
    q = convert(edge.position_at(1.))
    if edge.geom_type == cad.GeomType.LINE:
        if math.dist(p, q) > 1.e-8:
            ET.SubElement(layer, 'path', d=f'M {_point(p)} L {_point(q)}')
        return
    curve = BRepAdaptor_Curve(edge.wrapped)
    if edge.geom_type == cad.GeomType.CIRCLE:
        shape = curve.Circle()
        rx = ry = shape.Radius() * scale
        angle = 0.
    elif edge.geom_type == cad.GeomType.ELLIPSE:
        shape = curve.Ellipse()
        rx, ry = shape.MajorRadius() * scale, shape.MinorRadius() * scale
        axis = shape.XAxis().Direction()
        angle = math.degrees(math.atan2(axis.Y(), axis.X()))
    else:
        raise ValueError('This vector export supports straight, circular and elliptical drawing edges.')
    center = convert(cad.Vector(shape.Location().Coord()))
    if edge.is_closed:
        if edge.geom_type == cad.GeomType.CIRCLE:
            ET.SubElement(layer, 'circle', cx=_num(center[0]), cy=_num(center[1]), r=_num(rx))
        else:
            ET.SubElement(layer, 'ellipse', cx=_num(center[0]), cy=_num(center[1]), rx=_num(rx), ry=_num(ry),
                          transform=f'rotate({_num(angle)} {_point(center)})')
        return
    middle = convert(edge.position_at(.5))
    orientation = (p[0] - center[0]) * (middle[1] - center[1]) - (p[1] - center[1]) * (middle[0] - center[0])
    if abs(orientation) <= 1.e-12:
        raise ValueError('Could not verify the SVG arc direction.')
    large = int(abs(curve.LastParameter() - curve.FirstParameter()) > math.pi + 1.e-8)
    ET.SubElement(layer, 'path',
                  d=f'M {_point(p)} A {_num(rx)} {_num(ry)} {_num(angle)} {large} {int(orientation > 0)} {_point(q)}')


def drawing_sheet_rows(base, children, *, dimensions=None):
    if not isinstance(base, DrawingBaseView):
        raise ValueError('Choose a base drawing view.')
    children = tuple(children)
    if len(children) > 6:
        raise ValueError('The sheet has too many dependent views.')
    rows = [('base', base, (0., 0.), None)]
    keys = {'base'}
    for child in children:
        if not isinstance(child, (DrawingProjectedView, DetailDrawingView, AssociatedSectionView)) or child.parent is not base:
            raise ValueError('Choose only current children linked to this base view.')
        key = ('projected-' + child.placement if isinstance(child, DrawingProjectedView)
               else 'detail' if isinstance(child, DetailDrawingView) else 'section')
        if key in keys:
            raise ValueError('Choose distinct projection directions and child views.')
        keys.add(key)
        rows.append((key, child.child, child.offset, child))
    boxes = []
    for _, view, (x, y), _ in rows:
        a, b, c, d = view_bounds(view)
        bounds = (x+a, x+b, y+c, y+d)
        if (bounds[0] < -PAPER_WIDTH/2 + PAPER_MARGIN - 1.e-7
                or bounds[1] > PAPER_WIDTH/2 - PAPER_MARGIN + 1.e-7
                or bounds[2] < -PAPER_HEIGHT/2 + PAPER_MARGIN - 1.e-7
                or bounds[3] > PAPER_HEIGHT/2 - PAPER_MARGIN + 1.e-7):
            raise ValueError('A view falls outside the usable paper area.')
        if any(min(bounds[1], right) - max(bounds[0], left) > 1.e-7
               and min(bounds[3], top) - max(bounds[2], low) > 1.e-7 for left, right, low, top in boxes):
            raise ValueError('Drawing views overlap on the sheet.')
        boxes.append(bounds)
    if dimensions is not None:
        if not isinstance(dimensions, DrawingOverallDimensions) or dimensions.parent is not base:
            raise ValueError('Choose current overall dimensions linked to this base view.')
        check_overall_dimension_clearance(dimensions, children)
    return rows


def drawing_svg(base, children, *, dimensions=None):
    rows = drawing_sheet_rows(base, children, dimensions=dimensions)
    root = ET.Element('svg', xmlns=NS['s'], width='297mm', height='210mm', viewBox='0 0 297 210')
    sheet = ET.SubElement(root, 'g', transform='translate(148.5 105) scale(1 -1)', fill='none',
                          stroke='#20252d', **{'stroke-width': '.35', 'stroke-linecap': 'round'})
    for key, view, offset, child in rows:
        group = ET.SubElement(sheet, 'g', id=key, transform=f'translate({_point(offset)})',
                              **{'data-scale': view.scale})
        if isinstance(child, DrawingProjectedView):
            group.set('data-placement', child.placement)
        if view.hidden:
            hidden = ET.SubElement(group, 'g', **{'stroke-dasharray': '1.5 1'})
            for edge in view.hidden:
                _edge(hidden, edge, view)
        for edge in view.visible:
            _edge(group, edge, view)
        if isinstance(child, AssociatedSectionView):
            hatch = ET.SubElement(group, 'g', id='section-hatch', **{'stroke-width': '.18'})
            for p, q in child.hatch:
                ET.SubElement(hatch, 'path', d=f'M {_point(p)} L {_point(q)}')
            p, q = child.cut_line
            ET.SubElement(sheet, 'path', id='section-line', d=f'M {_point(p)} L {_point(q)}',
                          **{'stroke-dasharray': '3 1'})
        if isinstance(child, DetailDrawingView):
            for mark, (x, y, r) in (('detail-source', child.parent_circle), ('detail-rim', child.child_circle)):
                ET.SubElement(sheet, 'circle', id=mark, cx=_num(x), cy=_num(y), r=_num(r),
                              **{'stroke-dasharray': '2 1'})
    if dimensions is not None:
        group = ET.SubElement(sheet, 'g', id='overall-dimensions', **{'stroke-width': '.25'})
        for dimension in dimensions.items:
            layer = ET.SubElement(group, 'g', id='overall-' + dimension.side,
                                  **{'data-model-mm': _num(dimension.value_mm)})
            for p, q in dimension.lines:
                ET.SubElement(layer, 'path', d=f'M {_point(p)} L {_point(q)}')
            x, y = dimension.label_at
            label = ET.SubElement(layer, 'text', x='0', y='0', transform=f'translate({_point((x, y))}) scale(1 -1)',
                                  **{'text-anchor': 'middle', 'dominant-baseline': 'central',
                                     'font-family': 'sans-serif', 'font-size': _num(FONT_HEIGHT),
                                     'fill': '#20252d', 'stroke': 'none'})
            label.text = dimension.caption
        if dimensions.center_marks:
            center_group = ET.SubElement(group, 'g', id='drawing-center-marks', **{'stroke-width': '.18'})
            for index, mark in enumerate(dimensions.center_marks, 1):
                layer = ET.SubElement(center_group, 'g', id=f'center-mark-{index}')
                for p, q in mark.lines:
                    ET.SubElement(layer, 'path', d=f'M {_point(p)} L {_point(q)}')
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)


def write_drawing_svg(path, data, before_replace):
    path = Path(path)
    if path.suffix.casefold() != '.svg':
        raise ValueError('Choose a .svg drawing filename.')
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix='.drawing-', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
        before_replace()
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return path
