"""Vector constraint symbols, rendered in the CAD viewport with screen-space hit targets."""

import math

from PySide6 import QtCore
import vtk


def _ring(x, y, radius):
    return tuple((x + radius * math.cos(i * math.pi / 10),
                  y + radius * math.sin(i * math.pi / 10)) for i in range(21))


# Glyph geometry fits an 18-pixel tile. Symbols, not localized words or
# font-dependent Unicode, remain legible on a compact sketch canvas.
SYMBOLS = {
    'polygon': (((5, 6), (4, 10), (7, 14), (11, 14), (14, 10), (13, 6), (9, 4), (5, 6)),),
    'horizontal': (((4, 9), (14, 9)),),
    'vertical': (((9, 4), (9, 14)),),
    'coincident': (_ring(9, 9, 4), ((8, 9), (10, 9))),
    'parallel': (((4, 7), (11, 14)), ((7, 4), (14, 11))),
    'perpendicular': (((4, 4), (4, 14), (14, 14)), ((4, 10), (8, 10), (8, 14))),
    'equal': (((4, 7), (14, 7)), ((4, 11), (14, 11))),
    'fixed': (((5, 9), (5, 4), (13, 4), (13, 9), (5, 9)),
              ((7, 9), (7, 12), (9, 14), (11, 12), (11, 9))),
    'midpoint': (((4, 7), (14, 7)), ((6, 12), (9, 8), (12, 12), (6, 12))),
    'concentric': (_ring(9, 9, 5), _ring(9, 9, 2)),
    'collinear': (((4, 9), (7, 9)), ((10, 9), (14, 9))),
    'symmetric': (((9, 4), (9, 14)), ((6, 6), (4, 9), (6, 12)), ((12, 6), (14, 9), (12, 12))),
    'tangent': (_ring(9, 11, 3.5), ((4, 7), (14, 7))),
    'curvature': (((4, 13), (6, 13), (8, 11), (10, 7), (12, 5), (14, 5)),),
    'point_on': (((4, 9), (14, 9)), _ring(9, 9, 2)),
    'generic': (((4, 9), (9, 14), (14, 9), (9, 4), (4, 9)),),
}


def _glyph(kind):
    kind = kind.lower()
    if kind == 'fixed_curve':
        return 'fixed'
    if kind in SYMBOLS:
        return kind
    return next((family for family in ('tangent', 'curvature', 'concentric', 'equal', 'point_on', 'symmetric', 'perpendicular', 'coincident')
                 if kind.startswith(family + '_')), 'generic')


def _actor(paths, scale, anchor, offset, *, fill=False):
    points = vtk.vtkPoints()
    cells = vtk.vtkCellArray()
    for path in paths:
        cells.InsertNextCell(len(path))
        for x, y in path:
            cells.InsertCellPoint(points.InsertNextPoint(x * scale, y * scale, 0.))
    poly = vtk.vtkPolyData()
    poly.SetPoints(points)
    (poly.SetPolys if fill else poly.SetLines)(cells)
    mapper = vtk.vtkPolyDataMapper2D()
    mapper.SetInputData(poly)
    actor = vtk.vtkActor2D()
    actor.SetMapper(mapper)
    actor.PickableOff()
    actor.UseBoundsOff()
    coord = actor.GetPositionCoordinate()
    coord.SetCoordinateSystemToDisplay()
    coord.SetReferenceCoordinate(anchor)
    actor.SetPosition(*offset)
    actor.GetProperty().SetDisplayLocationToForeground()
    return actor


class ConstraintBadges:
    def __init__(self, plotter):
        self.plotter = plotter
        self.labels = {}
        self.backgrounds = {}

    def add(self, index, world, kind, slot, selected):
        if not isinstance(getattr(self.plotter, 'renderer', None), vtk.vtkRenderer):
            return
        scale = self.scale()
        anchor = vtk.vtkCoordinate()
        anchor.SetCoordinateSystemToWorld()
        anchor.SetValue(*world)
        offset = round(10 * scale), round((6 + slot * 21) * scale)
        tile = _actor((((0, 0), (18, 0), (18, 18), (0, 18)),), scale, anchor, offset, fill=True)
        tile.GetProperty().SetOpacity(.95)
        glyph = _actor(SYMBOLS[_glyph(kind)], scale, anchor, offset)
        glyph.GetProperty().SetColor(.94, .97, .99)
        glyph.GetProperty().SetLineWidth(max(1., 1.4 * scale))
        self.labels[index] = glyph, anchor, slot
        self.backgrounds[index] = tile, scale
        self.style(index, selected=selected)
        renderer = self.plotter.renderer
        renderer.AddViewProp(tile)
        renderer.AddViewProp(glyph)

    def scale(self):
        return max(1., self.plotter.ren_win.GetDPI() / 72.)

    def style(self, index, *, selected=False, hover=False):
        if index not in self.backgrounds:
            return
        color = (.12, .43, .76) if selected else (.18, .34, .50) if hover else (.16, .21, .27)
        self.backgrounds[index][0].GetProperty().SetColor(*color)

    def bounds(self, index):
        renderer = self.plotter.renderer
        actor, anchor, _ = self.labels[index]
        renderer.SetWorldPoint(*anchor.GetValue(), 1.)
        renderer.WorldToDisplay()
        if not 0 <= renderer.GetDisplayPoint()[2] <= 1:
            return None
        px, py = actor.GetPositionCoordinate().GetComputedDoubleDisplayValue(renderer)
        side = 18 * self.backgrounds[index][1]
        return QtCore.QRectF(px, py, side, side)

    def hit(self, cursor):
        point = QtCore.QPointF(*cursor)
        radius = 2 * self.scale() if self.labels else 0
        for index in reversed(self.labels):
            rectangle = self.bounds(index)
            if rectangle is not None and rectangle.adjusted(-radius, -radius, radius, radius).contains(point):
                return index
        return None

    def close(self):
        for props in (self.labels, self.backgrounds):
            for entry in props.values():
                self.plotter.renderer.RemoveViewProp(entry[0])
            props.clear()
